"""占用规则的手算与不变量；不生成IQ或仿真数据集。依据方案5章。"""
import numpy as np
import pytest
from emr.calculation.occupancy import integrate_channel, interval_summary, activity_events, channel_definitions
from emr.calculation.scoring import occupancy_score


def test_channel_uses_integrated_power_instead_of_any_bin_hit():
    result=integrate_channel(np.array([3.,1.]),np.ones(2),np.array([0.,1.,2.]),np.ones(2,bool),0.,2.)
    assert result['state']=='OCCUPIED'
    result=integrate_channel(np.array([2.1,1.]),np.ones(2),np.array([0.,1.,2.]),np.ones(2,bool),0.,2.)
    assert result['state']=='IDLE'


def test_exact_three_db_threshold_is_idle():
    assert integrate_channel(np.array([10**.3]),np.ones(1),np.array([0.,1.]),np.ones(1,bool),0.,1.)['state']=='IDLE'


def test_channel_partial_frequency_support_is_invalid():
    result=integrate_channel(np.array([20.,20.]),np.ones(2),np.array([0.,1.,2.]),np.array([True,False]),0.,2.)
    assert result['state']=='INVALID' and result['covered_hz']==1


def test_linear_overlap_integral_matches_manual_power():
    result=integrate_channel(np.array([2.,8.]),np.ones(2),np.array([0.,2.,4.]),np.ones(2,bool),1.,3.)
    assert result['signal_power_linear']==10 and result['noise_power_linear']==2


def test_hand_calculated_600_seconds_180_occupied_360_valid():
    summary,cells=interval_summary([{'start_ns':'0','end_ns':str(180*10**9),'state':'OCCUPIED'},
                                  {'start_ns':str(180*10**9),'end_ns':str(360*10**9),'state':'IDLE'}],0,600*10**9)
    assert summary['channel_occupancy_ratio']==.5 and summary['observation_coverage_ratio']==.6
    assert summary['full_window_occupancy_ratio'] is None
    assert cells[-1]['state']=='UNOBSERVED'


def test_overlap_does_not_double_count_and_gap_does_not_bridge_events():
    records=[{'start_ns':'0','end_ns':'10','state':'OCCUPIED'},{'start_ns':'0','end_ns':'10','state':'OCCUPIED'},
             {'start_ns':'20','end_ns':'30','state':'OCCUPIED'}]
    summary,cells=interval_summary(records,0,30)
    assert summary['valid_s']==20/10**9
    assert len(activity_events(cells,'station',{'channel_id':'channel'}))==2


def test_empty_denominator_returns_null():
    summary,_=interval_summary([],0,10)
    assert summary['channel_occupancy_ratio'] is None


def test_channel_mapping_boundaries_follow_half_open_rules():
    assert channel_definitions(30e6,30e6+25e3)[0]['frequency_high_hz']==30e6+25e3
    assert channel_definitions(3e9,3e9+1e6)[0]['frequency_high_hz']==3e9+1e6
    assert channel_definitions(1.5e6,3e6)==[]


def test_missing_occupancy_prediction_remains_in_score_denominator():
    result=occupancy_score([],{'records':[{'station_id':'s','frequency_low_hz':1,'frequency_high_hz':2,'channel_occupancy_ratio':.5}]})
    assert result['reference_count']==1 and result['credit_sum']==0 and result['official_score'] is None


def test_scoring_strict_decimal_error_boundaries():
    for predicted,credit in ((.53,.5),(.55,.3),(.6,0)):
        summary={'station_id':'s','frequency_low_hz':1,'frequency_high_hz':2,'channel_occupancy_ratio':predicted}
        reference={'records':[{'station_id':'s','frequency_low_hz':1,'frequency_high_hz':2,'channel_occupancy_ratio':.5}]}
        assert occupancy_score([summary],reference)['credit_sum']==credit


def test_tiny_frequency_support_gap_is_not_treated_as_complete():
    result=integrate_channel(np.array([1.]),np.array([1.]),np.array([0.,24999.99]),np.ones(1,bool),0.,25000.)
    assert result['state']=='INVALID'


def test_four_frequency_point_counts_match_manual_half_quarter_three_quarters_zero():
    from emr.calculation.occupancy import decide_frame
    counts = []
    for index, occupied in enumerate(((1,0,1,0), (1,1,1,0), (0,0,1,0), (0,0,0,0))):
        observation = {'source_file_id':'algebra', 'station_id':'s', 'time_ns':str(index*10**9),
                       'end_ns':str((index+1)*10**9), 'frequency_hz':3006000, 'quality':0,
                       'frequency_edges_hz':[3000000,3003000,3006000,3009000,3012000],
                       'psd_linear_per_hz':[2.5 if bit else 1 for bit in occupied],
                       'noise_linear_per_hz':[1,1,1,1], 'psd_unit':'W/Hz'}
        decisions, contribution = decide_frame(observation, {'default_bandwidth_hz':12000})
        assert len(decisions) == 4
        counts.append(contribution['occupied_counts'])
    assert np.array_equal(np.sum(counts,axis=0)/4, [.5,.25,.75,0])


def test_negative_linear_psd_is_excluded_from_point_count_denominator():
    from emr.calculation.occupancy import frame_arrays
    observation = {'frequency_edges_hz':[0,1,2], 'psd_linear_per_hz':[-1,1],
                   'noise_linear_per_hz':[1,1], 'psd_unit':'W/Hz'}
    assert frame_arrays(observation)[3].tolist() == [False, True]


def test_asynchronous_stations_use_visibility_union_instead_of_sum():
    decisions = [{'station_id':'west','start_ns':'0','end_ns':str(2*10**9),'state':'OCCUPIED'},
                 {'station_id':'east','start_ns':str(10**9),'end_ns':str(3*10**9),'state':'IDLE'}]
    summary, cells = interval_summary(decisions,0,4*10**9)
    assert summary['valid_s'] == 3 and summary['occupied_s'] == 2
    assert summary['observation_coverage_ratio'] == .75
    assert cells[1]['conflicting_observations'] and cells[1]['station_ids'] == ['east','west']


def test_plan_db_spectrum_alias_converts_to_linear_before_channel_integral():
    from emr.calculation.inputs import normalize_record
    from emr.calculation.occupancy import decide_frame
    record = {'frame_id':'plan','station_id':'s','start':'2026-10-27T00:00:00.123456789Z',
              'end':'2026-10-27T00:00:01.123456789Z','freq_edges_hz':[100000000,100012500,100025000],
              'psd':[-100,-100],'noise_psd':[-105,-105],'unit':'dBm/Hz','valid_mask':[True,True]}
    normalized = normalize_record(record,'SpectrumFrame',{'id':'algebra'},0)
    decisions, counts = decide_frame(normalized,{'default_bandwidth_hz':1000000})
    assert decisions[0]['state'] == 'OCCUPIED'
    assert decisions[0]['signal_power_linear'] == pytest.approx(2.5e-6)
    from emr.common import iso
    assert iso(normalized['time_ns']) == record['start']


def test_source_scoring_does_not_treat_five_observed_seconds_as_complete_ten_minutes():
    summary = {'source_id':'confirmed','channel_occupancy_ratio':1,'full_window_occupancy_ratio':1,
               'window_s':5,'valid_s':5,'occupied_s':5}
    reference = {'records':[{'source_id':'confirmed','channel_occupancy_ratio':1}]}
    score = occupancy_score([summary],reference)
    assert score['rows'][0]['predicted'] is None and score['credit_sum'] == 0


def test_explicit_source_event_union_excludes_conflicting_identity_mappings(monkeypatch):
    from emr.calculation import engine
    records = {
      'EventSourceAssociation':[{'event_id':'a','source_id':'known','identity_basis':'explicit_user_mapping'},
                                {'event_id':'b','source_id':'known','identity_basis':'explicit_user_mapping'},
                                {'event_id':'b','source_id':'other','identity_basis':'explicit_user_mapping'}],
      'SignalEvent':[{'record_id':'a','channel_id':'c','start_ns':'0','end_ns':str(180*10**9)},
                     {'record_id':'b','channel_id':'c','start_ns':str(120*10**9),'end_ns':str(240*10**9)}],
      'OccupancyDecision':[{'channel_id':'c','start_ns':'0','end_ns':str(600*10**9),'state':'IDLE'}]}
    captured = []
    monkeypatch.setattr(engine,'record_rows',lambda store,identifier,kind,**filters:iter(records.get(kind,[])))
    monkeypatch.setattr(engine,'save_records',lambda store,identifier,rows:captured.extend(rows))
    summaries = engine.source_statistics(None,{'id':'symbolic'},0,600*10**9)
    assert summaries[0]['source_id'] == 'known' and summaries[0]['occupied_s'] == 180
    assert summaries[0]['full_window_occupancy_ratio'] == .3
    assert captured[0]['record_kind'] == 'SourceAssociationConflict'


def test_frequency_reference_empty_denominator_and_strict_three_percent(monkeypatch):
    from emr.calculation import jobs
    result = {'window_start_ns':'0','window_end_ns':str(600*10**9),'regional':[{'observation_coverage_ratio':1}],'point_statistics':[]}
    empty = jobs.frequency_reference_score(result,{},None)
    assert empty['denominator'] == 0 and empty['frequency_band_credit'] is None
    arrays = {'edges':np.array([0.,2.]),'ratios':np.array([.53])}
    result['point_statistics'] = [{'station_id':'s','array_references':{'frequency_edges_hz':'edges','frequency_occupancy_ratio':'ratios'}}]
    monkeypatch.setattr(jobs,'load_array',lambda key,root:arrays[key])
    class StorePath:
        data = None
    scored = jobs.frequency_reference_score(result,{'frequency_points':[{'station_id':'s','frequency_hz':1,'occupancy_ratio':.5}]},StorePath())
    assert scored['denominator'] == 1 and scored['valid_count'] == 0


def test_default_megahertz_band_aligns_to_complete_channel_above_three_ghz():
    from emr.calculation.occupancy import decide_frame
    observation = {'source_file_id':'algebra','station_id':'s','time_ns':'0','end_ns':'1','frequency_hz':3300000000,
                   'frequency_edges_hz':[3299000000,3299500000,3300000000,3300500000,3301000000],
                   'psd_linear_per_hz':[1,1,1,1],'noise_linear_per_hz':[1,1,1,1],'psd_unit':'W/Hz'}
    decisions, counts = decide_frame(observation,{'default_bandwidth_hz':1000000})
    assert len(decisions) == 1 and decisions[0]['frequency_low_hz'] == 3300000000
    assert decisions[0]['frequency_high_hz'] == 3301000000 and decisions[0]['state'] == 'IDLE'
    decisions, counts = decide_frame(observation,{'default_bandwidth_hz':1000000,'frequency_low_hz':3299500000,'frequency_high_hz':3300500000})
    assert decisions == [] and counts['valid_counts'].sum() == 2
