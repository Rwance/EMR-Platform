"""场强单位与受限IDW的解析不变量；代数输入不是仿真观测数据集。"""
import numpy as np
import pytest
from emr.calculation.field import field_strength_dbv_per_m, restricted_idw
from emr.calculation.scoring import field_score
from emr.calculation.field import normalize_field_observations,reconstruct_slice


def test_one_volt_per_meter_is_zero_dbv_per_meter():
    assert field_strength_dbv_per_m(1,'V/m',None)==0
    assert field_strength_dbv_per_m(.001,'V/m',None)==-60


def test_receiver_level_requires_full_calibration_chain():
    with pytest.raises(ValueError,match='校准链'):field_strength_dbv_per_m(50,'dBuV',None)
    assert field_strength_dbv_per_m(50,'dBuV',{'antenna_factor_db_per_m':20,'cable_loss_db':2,'receiver_gain_db':0,'impedance_ohm':50,'source_file_id':'cal'})==-48


def test_coincident_measurement_valid_without_three_neighbors():
    result=restricted_idw(np.array([[0.,0.]]),np.array([7.]),np.array([[0.,0.],[1.,1.]]),10)
    assert result['values'][0]==7 and result['valid_mask'][0]
    assert not result['valid_mask'][1]


def test_constant_field_preserved_inside_hull_outside_is_not_filled():
    result=restricted_idw(np.array([[0.,0.],[10.,0.],[0.,10.]]),np.full(3,-40.),np.array([[2.,2.],[20.,20.]]),100)
    assert result['values'][0]==pytest.approx(-40)
    assert np.isnan(result['values'][1]) and not result['valid_mask'][1]


def test_collinear_support_rejected_and_radius_fixed():
    result=restricted_idw(np.array([[0.,0.],[1.,0.],[2.,0.]]),np.ones(3),np.array([[1.,1.]]),1)
    assert not result['valid_mask'][0]


def test_missing_field_prediction_scores_zero_and_is_not_removed():
    result=field_score([],{'records':[{'time_ns':'0','frequency_hz':1,'grid_i':0,'grid_j':0,'reference_value_dbv_per_m':-50}]},None)
    assert result['reference_count']==1 and result['missing_count']==1 and result['credit_sum']==0


def test_normalization_grid_and_score_preserve_analytic_constant_field():
    # 常数函数的解析不变量，不写成监测文件，不用于真实精度宣称
    records=[{'record_kind':'FieldObservation','observation_id':str(index),'source_file_id':'algebra','station_id':'analytic-station-'+str(index),
              'time_ns':'0','frequency_hz':800e6,'bandwidth_hz':25000,'height_m':0,'height_datum':'local',
              'detector':'RMS','polarization':'vertical','value':1,'unit':'V/m','x_m':east,'y_m':north,'calibration_id':'declared'}
             for index,(east,north) in enumerate(((0,0),(20,0),(0,20),(20,20)))]
    accepted,excluded=normalize_field_observations(records,{'declared':{'source_file_id':'algebra'}},[0,0,0])
    metadata,arrays=reconstruct_slice(accepted,0,800e6,{'bounds_m':[0,0,20,20],'height_m':0,'height_datum':'local','detector':'RMS','polarization':'vertical','bandwidth_hz':25000})
    assert not excluded and arrays['values'].shape==(2,2)
    assert np.array_equal(arrays['values'],np.zeros((2,2))) and arrays['valid_mask'].all()
    reference={'records':[{'time_ns':'0','frequency_hz':800e6,'grid_i':0,'grid_j':0,'reference_value_dbv_per_m':0}]}
    assert field_score([metadata],reference,lambda item:arrays['values'])['credit_sum']==.2


def test_field_scoring_rejects_fifty_duplicate_or_off_minute_entries_as_complete_reference():
    from emr.calculation.scoring import complete_field_reference
    rows = [{'grid_i':east,'grid_j':0,'time_ns':str(minute*60*10**9),'frequency_hz':800e6}
            for east in range(5) for minute in range(10)]
    assert complete_field_reference(rows)
    repeated = [dict(row) for row in rows]
    repeated[-1] = dict(repeated[0])
    assert not complete_field_reference(repeated)
    shifted = [{**row,'time_ns':str(int(row['time_ns'])+10**9)} for row in rows]
    assert complete_field_reference(shifted)
    shifted[0]['time_ns'] = str(int(shifted[0]['time_ns']) + 10**9)
    assert not complete_field_reference(shifted)


def test_grid_north_and_east_indices_match_distinct_corner_measurements():
    points = np.array([[5.,5.], [15.,5.], [5.,15.], [15.,15.]])
    values = np.array([1.,2.,3.,4.])
    reconstructed = restricted_idw(points,values,points,100)['values'].reshape(2,2)
    assert reconstructed.tolist() == [[1.,2.],[3.,4.]]


def test_idw_inverse_squared_distance_matches_independent_hand_sum():
    estimate = restricted_idw(np.array([[0.,0.],[4.,0.],[0.,4.]]),np.array([10.,20.,40.]),np.array([[1.,1.]]),100)
    assert estimate['values'][0] == pytest.approx(110/7)
    assert estimate['support_count'][0] == 3


def test_field_score_includes_three_and_six_db_boundaries_and_all_missing_denominators():
    reference = {'records':[{'time_ns':'0','frequency_hz':1,'grid_i':index,'grid_j':0,
                            'reference_value_dbv_per_m':value} for index,value in enumerate((3,6,6.01,0))]}
    scored = field_score([{'time_ns':'0','frequency_hz':1}],reference,lambda item:np.array([[0,0,0,np.nan]]))
    assert [row['credit'] for row in scored['rows']] == [.2,.1,0,0]
    assert scored['reference_count'] == 4 and scored['missing_count'] == 1


def test_declared_calibration_station_frequency_and_validity_are_enforced():
    from emr.calculation.field import validate_calibration_scope
    observation = {'station_id':'s','frequency_hz':800e6,'time_ns':'100'}
    for calibration in ({'station_id':'other'}, {'frequency_high_hz':800e6}, {'valid_end_ns':'100'}, {'status':'expired'}):
        with pytest.raises(ValueError):validate_calibration_scope(observation,calibration)
    validate_calibration_scope(observation,{'station_id':'s','valid_start_ns':'100','valid_end_ns':'101'})


def test_unrelated_station_pose_cannot_supply_field_or_bearing_position(monkeypatch):
    import copy
    from emr.calculation import engine
    rows = {'StationPose':[{'record_kind':'StationPose','observation_id':'pose','station_id':'other','time_ns':'0','quality':0,'x_m':10,'y_m':20}],
            'BearingObservation':[{'record_kind':'BearingObservation','observation_id':'bearing','station_id':'s','time_ns':'0','quality':0,'pose_id':'pose'}]}
    monkeypatch.setattr(engine,'record_rows',lambda store,identifier,kind:iter(copy.deepcopy(rows.get(kind,[]))))
    result = engine.task_observations(None,{'id':'symbolic'})
    assert result[0]['quality'] & 2 and 'x_m' not in result[0]


def test_platform_relative_bearing_uses_acquisition_pose_heading(monkeypatch):
    import copy
    from emr.calculation import engine
    rows = {'StationPose':[{'record_kind':'StationPose','observation_id':'pose','station_id':'s','time_ns':'0','quality':0,'x_m':10,'y_m':20,'heading_deg':90}],
            'BearingObservation':[{'record_kind':'BearingObservation','observation_id':'bearing','station_id':'s','time_ns':'0','quality':0,'pose_id':'pose','azimuth_deg':30,'angle_frame':'platform_relative'}]}
    monkeypatch.setattr(engine,'record_rows',lambda store,identifier,kind:iter(copy.deepcopy(rows.get(kind,[]))))
    result = engine.task_observations(None,{'id':'symbolic'})
    assert result[0]['azimuth_deg'] == 120 and result[0]['angle_frame'] == 'north_clockwise'
    assert [result[0]['x_m'],result[0]['y_m']] == [10,20]


def test_field_point_uses_nearest_epoch_and_does_not_average_unrelated_coincident_devices():
    from emr.calculation.field_points import select_position_observations
    nearest={'source_file_id':'algebra','station_id':'first','observation_id':'near','time_ns':'0','field_dbv_per_m':-40.}
    farther={**nearest,'observation_id':'far','time_ns':'100','field_dbv_per_m':-20.}
    selected,value,reason=select_position_observations([nearest,farther],0)
    assert value==-40. and [row['observation_id'] for row in selected]==['near'] and reason is None
    other={**nearest,'station_id':'second','observation_id':'other','field_dbv_per_m':-20.}
    _,value,reason=select_position_observations([nearest,other],0)
    assert value is None and '交叉校准' in reason
    rows=[{**row,'calibration_evidence':{'cross_calibration_group':'contract','measurement_standard_uncertainty_db':uncertainty}}
          for row,uncertainty in ((nearest,1.),(other,2.))]
    _,value,reason=select_position_observations(rows,0)
    assert value==pytest.approx(-36.) and reason is None


def test_competition_field_array_keeps_all_ten_meter_cells_and_missing_mask(tmp_path):
    from types import SimpleNamespace
    from emr.calculation.storage import store_array
    from emr.calculation.api import query_array
    grid=np.arange(10000,dtype=float).reshape(100,100)
    grid[0,1]=np.nan
    reference=store_array(tmp_path/'derived/numerical','direction-contract',grid)
    store=SimpleNamespace(data=tmp_path,run=lambda identifier:{'status':'succeeded','config':{'task_kind':'field'}})
    result=query_array('numerical',reference['uri'],reference['sha256'],store)
    assert result['stride']==1 and result['shape']==[100,100]
    assert result['values'][0][1] is None
    assert result['values'][99][99]==9999
