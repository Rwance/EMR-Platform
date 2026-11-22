"""轨迹的解析几何、指派、断段与评分边界；不生成轨迹数据集文件。"""
import numpy as np
import pytest
from emr.calculation.trajectory import solve_bearings, track_fixes
from emr.calculation.scoring import trajectory_credit, point_at_time, trajectory_score


def test_two_bearing_lines_intersect_at_analytic_center():
    result=solve_bearings([{'station_id':'s1','position_m':[0.,0.],'azimuth_deg':45},
                           {'station_id':'s2','position_m':[1000.,0.],'azimuth_deg':315}],{'bounds_m':[0,0,1000,1000]})
    assert result['position_m']==pytest.approx([500.,500.]) and result['position_covariance_m2'] is None


def test_parallel_bearings_rejected_instead_of_clipped():
    result=solve_bearings([{'station_id':'s1','position_m':[0.,0.],'azimuth_deg':0},
                           {'station_id':'s2','position_m':[1000.,0.],'azimuth_deg':0}],{'bounds_m':[0,0,1000,1000]})
    assert not result['valid'] and result['reason']=='near_parallel'


def test_single_station_returns_direction_only():
    assert not solve_bearings([{'station_id':'s1','position_m':[0.,0.],'azimuth_deg':45}],{'bounds_m':[0,0,1000,1000]})['valid']


def test_long_gap_ends_segment_and_does_not_invent_filtered_precision():
    fixes=[{'observation_id':'first','time_ns':'0','frequency_hz':800e6,'position_m':[0,0],'association_scope':'same','evidence_ids':['first']},
           {'observation_id':'later','time_ns':str(100*10**9),'frequency_hz':800e6,'position_m':[1,1],'association_scope':'same','evidence_ids':['later']}]
    result=track_fixes(fixes,{})
    assert len(result['segments'])==2 and result['segments'][0]['end_reason']=='long_gap'
    assert all(point['filter_state']=='disabled_no_validated_covariance' for point in result['points'])


def test_scoring_100_150_200_meters_and_missing():
    assert [trajectory_credit(value) for value in [100,150,200,None]]==[1,.5,0,0]


def test_interpolation_never_crosses_segment_or_unconfirmed_gap():
    points=[{'time_ns':'0','position_m':[0,0],'segment_id':'a'},{'time_ns':str(10**9),'position_m':[10,0],'segment_id':'b'}]
    assert point_at_time(points,500000000,10) is None
    points[1]['segment_id']='a'
    assert point_at_time(points,500000000,None) is None
    assert point_at_time(points,500000000,1).tolist()==[5,0]


def test_one_predicted_track_cannot_match_two_true_tracks():
    point={'time_ns':'0','position_m':[0,0],'segment_id':'a','track_id':'p'}
    result=trajectory_score([point],{'records':[{'source_id':'a','time_ns':'0','x_m':0,'y_m':0},{'source_id':'b','time_ns':'0','x_m':0,'y_m':0}]},{})
    assert sum(row['matched_track_id'] is not None for row in result['rows'])==1
    assert result['credit_sum']==1


def test_three_station_bearing_candidate_retains_all_three_evidence_lines():
    from emr.calculation.trajectory import bearing_fixes
    records = [{'station_id':station,'position_m':position,'azimuth_deg':angle,
                'observation_id':station,'time_ns':'0','frequency_hz':800e6,'angle_frame':'north_clockwise'}
               for station,position,angle in [('west',[0.,0.],45),('east',[1000.,0.],315),('north',[500.,1000.],180)]]
    fixes, issues = bearing_fixes(records,{'bounds_m':[0,0,1000,1000]})
    assert len(fixes) == 1 and len(fixes[0]['evidence_ids']) == 3
    assert fixes[0]['position_m'] == pytest.approx([500.,500.])


def test_filter_transition_and_process_noise_follow_actual_elapsed_seconds():
    from emr.calculation.trajectory import update_filter
    from emr.calculation.configuration import parameters
    track = {'position_m':[0.,0.],'velocity_m_per_s':[10.,0.]}
    fix = {'position_m':[20.,0.],'position_covariance_m2':[[1,0],[0,1]],'uncertainty_basis':'analytical_test'}
    position, state = update_filter(track,fix,2,parameters()['trajectory'])
    assert position == pytest.approx([20,0])
    assert state == 'filtered_with_provided_covariance'
    assert track['kalman'].F[0,2] == 2
    assert track['kalman'].Q[0,0] == pytest.approx(1)


def test_enu_geographic_roundtrip_preserves_coordinate_axis_order():
    from emr.coordinates import lla_to_enu, enu_to_lla
    origin = (113.,31.,0.)
    local = lla_to_enu(113.001,31.002,10.,origin)
    assert local[0] > 0 and local[1] > local[0]
    longitude,latitude,altitude = enu_to_lla(*local,origin=origin)
    assert longitude == pytest.approx(113.001,abs=1e-8)
    assert latitude == pytest.approx(31.002,abs=1e-8)
    assert altitude == pytest.approx(10.,abs=1e-5)


def test_known_source_reappearing_after_long_gap_keeps_track_but_starts_new_segment():
    fixes = [{'observation_id':str(index),'time_ns':str(seconds*10**9),'frequency_hz':800e6,
              'position_m':[1,1],'association_scope':'same','external_source_id':'declared', 'evidence_ids':[str(index)]}
             for index,seconds in enumerate((0,100))]
    result = track_fixes(fixes,{})
    assert len(result['tracks']) == 1 and len(result['segments']) == 2
    assert result['segments'][0]['end_reason'] == 'long_gap'
    assert result['segments'][0]['segment_id'] != result['segments'][1]['segment_id']


def test_nonfinite_or_nonsymmetric_covariance_cannot_enable_filter():
    from emr.calculation.trajectory import validate_covariance
    for matrix in ([[1,float('nan')],[0,1]], [[1,4],[0,1]], [[0,0],[0,0]]):
        with pytest.raises(ValueError):validate_covariance(matrix)
