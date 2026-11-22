"""比赛口径回归。600秒与50点断言来自手算/常数场，不创建仿真监测数据集。"""
from pathlib import Path
import copy
import numpy as np
import pytest
from fastapi.testclient import TestClient

from emr.api import create_app
from emr.pipeline import execute
from emr.calculation.competition import task_parameters,validate_competition_field
from emr.calculation.source_occupancy import source_assignment_statistics
from emr.calculation.scoring import field_score
from emr.calculation.competition_result import field_submission

SECOND=10**9
RAW_ROOT=Path('G:/随州电磁态势实验数据')


def fixed_options():
    return {'analysis_profile':'competition','start_ns':'0','end_ns':str(600*SECOND),
        'origin_lon_lat_alt':[113.5,31.8,0],'bounds_m':[0,0,1000,1000],
        'height_m':1.5,'height_datum':'AGL','polarization':'vertical','detector':'RMS',
        'bandwidth_hz':25000,'field_frequency_hz':800e6,
        'evaluation_cells':[[index,0] for index in range(5)]}


def test_competition_requires_exact_six_hundred_seconds_and_fixed_five_cells():
    options=task_parameters([],{'analysis_profile':'competition','start_ns':'0'}, {})
    assert options['end_ns']==str(600*SECOND)
    with pytest.raises(ValueError,match='600'):
        task_parameters([],{'analysis_profile':'competition','start_ns':'0','end_ns':str(601*SECOND)}, {})
    valid=fixed_options();validate_competition_field(valid)
    shifted={**fixed_options(),'start_ns':str(SECOND),'end_ns':str(601*SECOND)}
    validate_competition_field(shifted)
    assert valid['field_time_mode']=='competition' and valid['field_calibration_mode']=='strict'
    for change in ({'bounds_m':[0,0,100,100]}, {'evaluation_cells':[[0,0]]*5},
                   {'start_ns':str(SECOND)}, {'field_calibration_mode':'engineering'}):
        with pytest.raises(ValueError):validate_competition_field({**fixed_options(),**change})


def assignment(source='known'):
    return {'observation_id':'assignment-'+source,'source_id':source,'station_id':'algebra',
            'frequency_low_hz':100.,'frequency_high_hz':200.,'start_ns':'0','end_ns':str(600*SECOND),
            'identity_basis':'trusted_external','identity_evidence':'numerical identity contract only'}


def test_source_occupancy_uses_full_window_and_preserves_missing_and_identity_conflicts(monkeypatch):
    from emr.calculation import source_occupancy
    decisions=[{'station_id':'algebra','frequency_low_hz':100.,'frequency_high_hz':200.,
                'start_ns':'0','end_ns':str(180*SECOND),'state':'OCCUPIED'},
               {'station_id':'algebra','frequency_low_hz':100.,'frequency_high_hz':200.,
                'start_ns':str(180*SECOND),'end_ns':str(600*SECOND),'state':'IDLE'}]
    captured=[]
    monkeypatch.setattr(source_occupancy,'record_rows',lambda *args,**kwargs:iter(decisions))
    monkeypatch.setattr(source_occupancy,'save_records',lambda store,identifier,rows:captured.extend(rows))
    result=source_assignment_statistics(None,{'id':'algebra'},[assignment()],0,600*SECOND)[0]
    assert result['full_window_occupancy_ratio']==.3
    decisions[-1]['end_ns']=str(360*SECOND)
    partial=source_assignment_statistics(None,{'id':'algebra'},[assignment()],0,600*SECOND)[0]
    assert partial['channel_occupancy_ratio']==.5 and partial['observation_coverage_ratio']==.6
    assert partial['full_window_occupancy_ratio'] is None
    conflict=source_assignment_statistics(None,{'id':'algebra'},[assignment(),assignment('other')],0,600*SECOND)
    assert all(row['channel_occupancy_ratio'] is None for row in conflict)
    assert captured and captured[-1]['record_kind']=='SourceAssociationConflict'


def constant_field_case():
    options=fixed_options()
    definition={key:options[key] for key in ('origin_lon_lat_alt','bounds_m','height_m','height_datum','polarization','detector','bandwidth_hz')}
    definition['grid_size_m']=10
    slices=[{'time_ns':str(minute*60*SECOND),'frequency_hz':800e6,'x_min_m':0,'y_min_m':0,
             'shape':[100,100],'grid_size_m':10,'calibration_basis':'provided_calibration',
             **{key:definition[key] for key in ('height_m','height_datum','polarization','detector','bandwidth_hz')}}
            for minute in range(10)]
    reference={'origin_lon_lat_alt':options['origin_lon_lat_alt'],'grid_definition':definition,
               'records':[{'time_ns':str(minute*60*SECOND),'frequency_hz':800e6,'grid_i':east,'grid_j':0,
                           'reference_value_dbv_per_m':-40.} for minute in range(10) for east in range(5)]}
    return slices,reference


def test_fifty_point_constant_field_scores_ten_and_missing_minute_stays_in_denominator():
    slices,reference=constant_field_case()
    load=lambda item:np.full((100,100),-40.)
    score=field_score(slices,reference,load)
    assert score['credit_sum']==pytest.approx(10)
    assert score['official_score'] is None and score['score_status']=='legacy_height_reference_unverified'
    missing=field_score(slices[:-1],reference,load)
    assert missing['reference_count']==50 and missing['missing_count']==5
    assert missing['credit_sum']==pytest.approx(9)
    assert missing['valid_reference_coverage']==.9


def test_field_scoring_rejects_wrong_grid_and_ambiguous_measurement_definition():
    slices,reference=constant_field_case()
    load=lambda item:np.full((100,100),-40.)
    duplicate=[{**row,'height_m':20} for row in slices]
    assert field_score(slices+duplicate,reference,load)['credit_sum']==pytest.approx(10)
    unknown=copy.deepcopy(reference);unknown.pop('grid_definition')
    ambiguous=field_score(slices+duplicate,unknown,load)
    assert ambiguous['missing_count']==50 and ambiguous['official_score'] is None
    moved=[{**row,'x_min_m':10} for row in slices]
    assert field_score(moved,reference,load)['missing_count']==50
    assumed=[{**row,'calibration_basis':'engineering_assumed'} for row in slices]
    assert field_score(assumed,reference,load)['official_score'] is None


def test_empty_field_submission_keeps_fifty_predeclared_grid_times():
    result=field_submission({'slices':[],'origin_lon_lat_alt':fixed_options()['origin_lon_lat_alt']},fixed_options(),Path('.'))
    assert len(result['records'])==result['missing_count']==50
    assert len({row['time_ns'] for row in result['records']})==10
    assert max(int(row['time_ns']) for row in result['records'])==540*SECOND


def test_source_idle_requires_every_assigned_frequency_cell_to_be_observed(monkeypatch):
    from emr.calculation import source_occupancy
    decisions=[{'station_id':'algebra','frequency_low_hz':100.,'frequency_high_hz':150.,
                'start_ns':'0','end_ns':str(600*SECOND),'state':'IDLE'}]
    monkeypatch.setattr(source_occupancy,'record_rows',lambda *args,**kwargs:iter(decisions))
    monkeypatch.setattr(source_occupancy,'save_records',lambda *args:None)
    incomplete=source_assignment_statistics(None,{'id':'numeric'},[assignment()],0,600*SECOND)[0]
    assert incomplete['valid_s']==0 and incomplete['full_window_occupancy_ratio'] is None
    decisions.append({**decisions[0],'frequency_low_hz':150.,'frequency_high_hz':200.})
    complete=source_assignment_statistics(None,{'id':'numeric'},[assignment()],0,600*SECOND)[0]
    assert complete['valid_s']==600 and complete['full_window_occupancy_ratio']==0


def test_frequency_reference_keeps_all_points_and_does_not_use_another_stations_coverage():
    from emr.calculation.frequency_scoring import score_frequency_points
    result={'window_start_ns':'0','window_end_ns':str(600*SECOND),
            'summaries':[{'station_id':'other','frequency_low_hz':100.,'frequency_high_hz':200.,
                          'window_s':600,'observation_coverage_ratio':1}],
            'point_statistics':[{'station_id':'algebra','grid_id':'grid',
                'array_references':{'frequency_edges_hz':'edges','frequency_occupancy_ratio':'ratios'}}]}
    arrays={'edges':np.array([100.,150.,200.]),'ratios':np.array([.5,.25])}
    reference={'frequency_points':[{'station_id':'algebra','frequency_hz':125.,'occupancy_ratio':.47},
                                   {'station_id':'algebra','frequency_hz':175.,'occupancy_ratio':.25},
                                   {'station_id':'algebra','frequency_hz':225.,'occupancy_ratio':0.}]}
    scored=score_frequency_points(result,reference,arrays.__getitem__)
    assert scored['valid_count']==1 and scored['denominator']==3
    assert scored['frequency_band_credit_2dp']=='0.33'
    assert not scored['official_window_supported']
    assert scored['rows'][0]['absolute_error']==.03 and not scored['rows'][0]['valid']
    assert scored['rows'][-1]['predicted'] is None


def test_competition_occupancy_reference_rejects_wrong_window_station_basis_and_duplicate_points():
    from emr.calculation.competition_reference import validate_occupancy_reference
    reference={'task_kind':'occupancy','start_ns':'0','end_ns':str(600*SECOND),
        'reference_source_description':'hand calculated reference contract',
        'records':[{'source_id':'numeric','channel_occupancy_ratio':.3}],
        'frequency_points':[{'station_id':'numeric','frequency_hz':100.,'occupancy_ratio':.5}]}
    validate_occupancy_reference(fixed_options(),reference)
    for change in ({'end_ns':str(599*SECOND)},{'records':[{'station_id':'numeric'}]},
                   {'frequency_points':reference['frequency_points']*2},{'metric_basis':'observed_support'}):
        with pytest.raises(ValueError):
            validate_occupancy_reference(fixed_options(),{**reference,**change})


def test_fixed_field_reference_cannot_shift_minutes_or_repeat_a_selected_cell():
    from emr.calculation.competition_reference import validate_field_reference
    slices,reference=constant_field_case()
    reference['reference_source_description']='numerical contract only'
    submission=field_submission({'slices':[],'origin_lon_lat_alt':fixed_options()['origin_lon_lat_alt']},fixed_options(),Path('.'))
    validate_field_reference(submission,reference)
    changed=copy.deepcopy(reference)
    changed['records'][0]['time_ns']=str(600*SECOND)
    with pytest.raises(ValueError,match='50'):
        validate_field_reference(submission,changed)
    changed=copy.deepcopy(reference)
    changed['records'][-1]=changed['records'][0]
    with pytest.raises(ValueError,match='50'):
        validate_field_reference(submission,changed)


def test_competition_calibration_cannot_use_an_id_without_scope_sync_and_provenance():
    from emr.calculation.field_receiver import validate_competition_calibration
    observation={'calibration_id':'contract','station_id':'station','height_m':1.5,
                 'height_datum':'AGL','polarization':'vertical','detector':'RMS'}
    calibration={'status':'valid','station_id':'station','frequency_low_hz':1.,'frequency_high_hz':2.,
                 'valid_start_ns':'0','valid_end_ns':str(600*SECOND),'evidence_description':'unit contract only',
                 'measurement_definition':{'height_m':1.5,'height_datum':'AGL','polarization':'vertical',
                     'detector':'RMS','clock_offset_ns':0,'time_uncertainty_s':.1,'time_sync_evidence':'unit contract only'}}
    accepted=validate_competition_calibration(observation,{'contract':calibration})
    assert accepted['calibration_basis']=='provided_calibration'
    for key in ('evidence_description','station_id','valid_end_ns'):
        incomplete={name:value for name,value in calibration.items() if name!=key}
        with pytest.raises(ValueError):
            validate_competition_calibration(observation,{'contract':incomplete})
    wrong={**calibration,'measurement_definition':{**calibration['measurement_definition'],'height_m':20}}
    with pytest.raises(ValueError,match='高度'):
        validate_competition_calibration(observation,{'contract':wrong})


@pytest.mark.skipif(not RAW_ROOT.exists(),reason='需要真实G盘文件')
def test_iq_window_seeks_real_bytes_and_resume_preserves_absolute_record_index(tmp_path):
    from emr.calculation.inputs import import_files,source_record_range
    root='数据源1/0828PM-1-2/2400M/IQREC-08-28-26-16h20m11s766'
    app=create_app(tmp_path)
    with TestClient(app) as client:
        imported=client.post('/api/compute/imports',json={'name':'窗口定位','task_kind':'occupancy',
            'mode':'paths','relative_paths':[root+'.iq',root+'.xml']}).json()
        sources=import_files(app.state.store,imported['session_id'])
        source=next(row for row in sources if row['relative_path'].endswith('.iq'))
        epoch=int(client.get('/api/compute/imports/'+imported['session_id']+'/suggested-start').json()['start_ns'])
        configuration={'record_limit':None,'start_record':0,
            'options':{'start_ns':str(epoch+2*SECOND),'end_ns':str(epoch+2*SECOND+SECOND//100)}}
        assert source_record_range(source,sources,configuration)==(200,1)
        response=client.post('/api/compute/runs',json={'task_kind':'occupancy','session_id':imported['session_id'],
                                                     'options':configuration['options']})
        assert response.status_code==202,response.text
        run_id=response.json()['id'];execute(app.state.store,app.state.store.claim())
        records=client.get('/api/compute/runs/'+run_id+'/records',params={'kind':'SpectrumPreview'}).json()['rows']
        assert len(records)==1 and records[0]['time_ns']==str(epoch+2*SECOND)
        assert records[0]['array_references']
        with app.state.store.connect() as connection:
            assert connection.execute('SELECT max(next_record) FROM calculation_chunks WHERE run_id=? AND source_id=?',(run_id,source['id'])).fetchone()[0]==201


@pytest.mark.skipif(not RAW_ROOT.exists(),reason='需要真实G盘文件')
def test_real_loc_competition_keeps_fifty_missing_cells_and_export_roundtrips(tmp_path):
    import csv
    import io
    import json
    import zipfile
    from emr.calculation.jobs import verify_export
    location=next(RAW_ROOT.glob('数据源4/**/10000000026/20260827.LocDetailData')).relative_to(RAW_ROOT).as_posix()
    app=create_app(tmp_path)
    with TestClient(app) as client:
        imported=client.post('/api/compute/imports',json={'name':'真实场强条件','task_kind':'field',
            'mode':'paths','relative_paths':[location]}).json()
        extended=client.post('/api/compute/imports/'+imported['session_id']+'/extend',json={})
        assert extended.status_code==201,extended.text
        session=extended.json()
        assert session['mode']=='upload' and len(session['files'])==1
        assert session['files'][0]['path']==str(RAW_ROOT/location)
        assert session['files'][0]['state']=='registered'
        assert not list(tmp_path.rglob('*.LocDetailData'))
        suggested=client.get('/api/compute/imports/'+session['session_id']+'/suggested-start').json()
        options={**fixed_options(),'start_ns':suggested['start_ns']}
        options.pop('end_ns')
        run=client.post('/api/compute/runs',json={'task_kind':'field','session_id':session['session_id'],
            'options':options}).json()
        execute(app.state.store,app.state.store.claim())
        result=app.state.store.result(run['id'])
        assert app.state.store.run(run['id'])['status']=='partial'
        assert result['competition_submission']['missing_count']==50
        assert result['readiness']['accepted_field_count']==0
        assert not result['competition_validation']['input_conditions_satisfied']
        exported=client.post('/api/compute/exports',json={'run_id':run['id']}).json()
        execute(app.state.store,app.state.store.claim())
        archive_path=Path(app.state.store.run(exported['id'])['result_path'])/'result.zip'
        verify_export(archive_path)
        with zipfile.ZipFile(archive_path) as archive:
            rows=list(csv.DictReader(io.StringIO(archive.read('submission/field_50_points.csv').decode('utf-8-sig'))))
            assert len(rows)==50 and all(row['value_dbv_per_m']=='' for row in rows)
            assert all(row['missing_reason']=='missing_slice' for row in rows)
            submission=json.loads(archive.read('submission/competition_submission.json'))
            assert len(submission['records'])==50


@pytest.mark.skipif(not RAW_ROOT.exists(),reason='需要真实G盘文件')
def test_single_processing_chunk_keeps_a_preview_for_each_frequency_grid(tmp_path):
    from emr.calculation.inputs import import_files, source_observations
    from emr.calculation.engine import compute_chunk
    root='数据源1/0828PM-1-2/2400M/'
    names=['IQREC-08-28-26-16h08m41s641','IQREC-08-28-26-16h20m11s766']
    paths=[root+name+suffix for name in names for suffix in ('.iq','.xml')]
    app=create_app(tmp_path)
    with TestClient(app) as client:
        session=client.post('/api/compute/imports',json={'task_kind':'occupancy','name':'实际双网格片段',
            'mode':'paths','relative_paths':paths}).json()['session_id']
        sources=import_files(app.state.store,session)
        configuration={'task_kind':'occupancy','sources':sources,'options':{'default_bandwidth_hz':1000000}}
        run=app.state.store.queue('raw_compute',config=configuration)
        frames=[next(source_observations(source,sources,configuration,0,1)) for source in sources if source['relative_path'].endswith('.iq')]
        # 合并真实首帧只验证片段内部网格切换，不产生新的监测信号或正式运行结果
        records,_,_=compute_chunk(app.state.store,run,sources[0],frames,tmp_path/'numerical_chunk')
        previews=[row for row in records if row['record_kind']=='SpectrumPreview']
        assert len(previews)==2 and len({row['grid_id'] for row in previews})==2


@pytest.mark.skipif(not RAW_ROOT.exists(),reason='需要真实G盘文件')
def test_real_two_frequency_grids_are_paged_without_sampling_and_window_is_six_hundred_seconds(tmp_path):
    root='数据源1/0828PM-1-2/2400M/'
    names=['IQREC-08-28-26-16h08m41s641','IQREC-08-28-26-16h20m11s766']
    paths=[root+name+suffix for name in names for suffix in ('.iq','.xml')]
    app=create_app(tmp_path)
    with TestClient(app) as client:
        imported=client.post('/api/compute/imports',json={'name':'真实双频段','task_kind':'occupancy','mode':'paths','relative_paths':paths}).json()
        start=client.get('/api/compute/imports/'+imported['session_id']+'/suggested-start')
        assert start.status_code==200,start.text
        response=client.post('/api/compute/runs',json={'task_kind':'occupancy','session_id':imported['session_id'],'record_limit':1})
        assert response.status_code==202,response.text
        run_id=response.json()['id'];execute(app.state.store,app.state.store.claim())
        result=app.state.store.result(run_id)
        assert len(result['point_statistics'])==2
        for statistic in result['point_statistics']:
            endpoint='/api/compute/runs/'+run_id+'/frequency-points'
            default_page=client.get(endpoint,params={'grid_id':statistic['grid_id']}).json()
            assert len(default_page['rows'])==200 and default_page['total']==205
            page=client.get(endpoint,params={'grid_id':statistic['grid_id'],'limit':1}).json()
            following=client.get(endpoint,params={'grid_id':statistic['grid_id'],'limit':1,'offset':1}).json()
            assert page['total']==205 and page['sampling']=='none'
            # 40MHz/8192的间隔为4882.8125Hz，中心±0.5MHz包含k=-102..102，共205点
            assert following['rows'][0]['frequency_hz']-page['rows'][0]['frequency_hz']==4882.8125
            assert page['rows'][0]['valid_count']==1
            preview=client.get('/api/compute/runs/'+run_id+'/records',params={'kind':'SpectrumPreview','grid_id':statistic['grid_id']}).json()
            assert preview['total']>0
            assert preview['rows'][0]['array_references']['frequency_hz']['sha256']==statistic['array_references']['frequency_centers_hz']['sha256']
        competition=client.post('/api/compute/runs',json={'task_kind':'occupancy','session_id':imported['session_id'],'record_limit':1,
            'options':{'analysis_profile':'competition','start_ns':start.json()['start_ns']}})
        assert competition.status_code==202,competition.text
        identifier=competition.json()['id'];execute(app.state.store,app.state.store.claim())
        output=app.state.store.result(identifier)
        assert int(output['window_end_ns'])-int(output['window_start_ns'])==600*SECOND
        assert not output['competition_validation']['input_conditions_satisfied']
        assert output['scoring']['score_status']=='unverified_no_reference'
        assert app.state.store.run(identifier)['status']=='partial'
