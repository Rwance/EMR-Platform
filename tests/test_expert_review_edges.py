"""专家审查F02–F06/S01的独立边界断言；代数输入只在内存中使用，不导入正式平台。"""
import copy
import numpy as np
import pytest
from emr.calculation.configuration import parameters, rules
from emr.calculation.field import normalize_field_observations, validate_calibration_scope
from emr.calculation.field_gp import RadioMapEstimator, FieldState
from emr.calculation.field_points import prepare_measurement_points
from emr.calculation.occupancy_scope import window_occupancy_bounds
from emr.calculation.applicability import field_applicability


def field_configuration():
    configuration = copy.deepcopy(parameters()['field'])
    configuration.update(diagnostic_neighbors=rules()['field']['max_neighbors'], height_m=1.5,
        height_datum='AGL', polarization='H', detector='RMS', bandwidth_hz=25000, time_tolerance_s=2)
    return configuration


def receiver_record(identifier, time_ns, position):
    return dict(observation_id=identifier, source_file_id='analytic', station_id='ONE',
        time_ns=str(time_ns), frequency_hz=800e6, bandwidth_hz=25000, height_m=1.5,
        height_datum='AGL', polarization='H', detector='RMS', position_m=position,
        field_dbv_per_m=-70., calibration_evidence={})


def test_different_enu_origin_is_excluded_from_horizontal_fusion():
    observation = dict(record_kind='FieldObservation', observation_id='analytic', source_file_id='analytic',
        station_id='S', time_ns='1787899000000000000', frequency_hz=800e6, bandwidth_hz=25000,
        detector='RMS', polarization='H', value=-70., unit='dBV/m', calibration_id='C', quality=0,
        x_m=100., y_m=100., z_m=1.5, coordinate_frame='ENU',
        coordinate_origin_lon_lat_alt=[114., 32., 0.], coordinate_evidence='analytic',
        height_m=1.5, height_datum='AGL')
    accepted, excluded = normalize_field_observations([observation], {'C':dict(calibration_id='C',status='valid')}, [113.5,31.85,0.])
    assert accepted == []
    assert '水平ENU原点' in str(excluded)


def test_moving_station_equal_time_tie_selects_only_earlier_position():
    observations = [receiver_record('before',10**9,[0.,0.]), receiver_record('after',3*10**9,[10.,0.])]
    accepted, values, conflicts = prepare_measurement_points(observations,2*10**9,800e6,field_configuration())
    assert list(accepted) == [(0.,0.)]
    assert accepted[(0.,0.)][0]['observation_id'] == 'before'
    assert len(values) == 1 and not conflicts


def test_station_with_conflicting_positions_at_same_epoch_is_rejected():
    observations = [receiver_record('first',10**9,[0.,0.]),receiver_record('second',10**9,[10.,0.])]
    accepted, values, conflicts = prepare_measurement_points(observations,10**9,800e6,field_configuration())
    assert not accepted and len(values)==0
    assert '冲突位置' in conflicts[0]['reason']


def test_gp_rejects_local_support_when_only_one_receiver_within_radius():
    model = RadioMapEstimator.fit(np.array([[0,0],[1000,0],[0,1000]],float), np.full(3,-70.),np.full(3,3.),field_configuration())
    prediction = model.predict(np.array([[10.,10.],[0.,0.]]))
    assert prediction['local_support_count'][0]==1
    assert prediction['state'].tolist()==[FieldState.MODEL_EXTRAPOLATED,FieldState.MEASURED]
    assert prediction['measurement_supported_mask'].tolist()==[False,True]


def test_gp_legacy_frozen_support_policy_is_preserved():
    configuration = field_configuration()
    configuration['gp'].pop('support_policy')
    model = RadioMapEstimator.fit(np.array([[0,0],[1000,0],[0,1000]],float),np.full(3,-70.),np.full(3,3.),configuration)
    assert model.predict(np.array([[10.,10.]]))['state'].tolist()==[FieldState.INTERPOLATED]


def test_gp_local_geometry_accepts_inside_triangle_but_not_outside_local_hull():
    model = RadioMapEstimator.fit(np.array([[0,0],[100,0],[0,100]],float),np.full(3,-70.),np.full(3,3.),field_configuration())
    assert model.predict(np.array([[10.,10.],[90.,90.]]))['state'].tolist()==[FieldState.INTERPOLATED,FieldState.MODEL_EXTRAPOLATED]


def test_calibration_must_cover_whole_integrated_channel():
    observation = dict(frequency_hz=800e6,bandwidth_hz=25000,time_ns='0')
    calibration = dict(frequency_low_hz=800e6-1000,frequency_high_hz=800e6+1000)
    with pytest.raises(ValueError,match='积分频带'):
        validate_calibration_scope(observation,calibration)
    validate_calibration_scope(observation,dict(frequency_low_hz=800e6-12500,frequency_high_hz=800e6+12500))


def test_center_calibration_approximation_requires_evidence_and_bandwidth_limit():
    observation = dict(frequency_hz=800e6,bandwidth_hz=25000,time_ns='0')
    calibration = dict(frequency_low_hz=800e6-1000,frequency_high_hz=800e6+1000,frequency_scope='center_with_band_approximation')
    with pytest.raises(ValueError,match='适用证据'):
        validate_calibration_scope(observation,calibration)
    validate_calibration_scope(observation,{**calibration,'band_approximation_evidence':'analytic contract','maximum_bandwidth_hz':25000})


def test_calibration_cannot_use_narrower_declared_edges_than_integrated_bandwidth():
    with pytest.raises(ValueError,match='积分带宽与频率边界不一致'):
        validate_calibration_scope(dict(frequency_hz=800e6,bandwidth_hz=25000,time_ns='0',
            frequency_low_hz=800e6-1000,frequency_high_hz=800e6+1000),
            dict(frequency_low_hz=800e6-1000,frequency_high_hz=800e6+1000))


def test_coverage_bounds_include_all_unobserved_time_without_sampling_assumption():
    result = window_occupancy_bounds(dict(occupied_s=.42,valid_s=5,window_s=600))
    assert result['window_occupancy_lower_bound']==pytest.approx(.0007)
    assert result['window_occupancy_upper_bound']==pytest.approx(595.42/600)
    assert window_occupancy_bounds(dict(occupied_s=0,valid_s=0,window_s=0))['window_occupancy_lower_bound'] is None


def test_query_and_export_share_explicit_unknown_applicability():
    selected = dict(calibration_basis='engineering_assumed', spatial_height_verified=False,
                    height_datum='AGL', temporal_basis='engineering_window_quasi_static',data_age_s=9,quality=76)
    output = field_applicability({'engineering_estimate':True}, selected)
    assert output['data_age_s']==9 and output['engineering_estimate']
    assert output['spatial_height_verified'] is False
    assert output['support_policy']=='legacy_global_hull'
    assert field_applicability({}, {})['spatial_height_verified'] is None


def test_station_leaveout_refits_mean_without_held_observation_leakage():
    from emr.calculation.field_generalization import refit_without_group
    predictions = refit_without_group(np.array([[0,0],[100,0],[0,100]],float),
        np.array([100.,0.,0.]),np.ones(3),[{'held'},{'train1'},{'train2'}],'held',field_configuration())
    assert predictions[0]['predicted_dbv_per_m']==pytest.approx(0)
    assert predictions[0]['error_db']==pytest.approx(-100)


def test_leaveout_metrics_keep_missing_points_in_acceptance_denominator():
    from emr.calculation.field_generalization import generalization_metrics
    metrics = generalization_metrics([{'error_db':0.},{'error_db':None},{'error_db':10.}])
    assert metrics['evaluation_count']==3 and metrics['missing_count']==1
    assert metrics['within_3_db_ratio_all_points']==pytest.approx(1/3)
    assert metrics['rmse_db']==pytest.approx(np.sqrt(50))


def test_api_rejects_new_calculation_with_incompatible_worker_build(tmp_path):
    import json
    from fastapi.testclient import TestClient
    from emr.api import create_app
    application = create_app(tmp_path)
    (tmp_path/'worker_heartbeat.json').write_text(json.dumps({'build_id':'old-worker'}),encoding='utf8')
    with TestClient(application) as client:
        response = client.post('/api/compute/runs',json={'session_id':'unused','task_kind':'field'})
        assert response.status_code==422
        assert '构建版本不一致' in response.text


def test_field_csv_keeps_same_applicability_as_point_query_and_missing_values(tmp_path):
    import csv
    from emr.calculation.competition_export import write_competition_exports
    selected = dict(time_ns='0',frequency_hz=800e6,calibration_basis='engineering_assumed',
        spatial_height_verified=False,height_datum='AGL',data_age_s=9,quality=76,
        temporal_basis='engineering_window_quasi_static')
    result = {'engineering_estimate':True,'slices':[selected],
        'competition_submission':{'task_kind':'field','records':[
            {'time_ns':'0','frequency_hz':800e6,'cell_id':'contract','grid_i':0,'grid_j':0,
             'x_m':5,'y_m':5,'z_m':None,'height_reference':'unresolved',
             'value_method':'cell_center','value_dbv_per_m':None,'missing_reason':'no_support'}]}}
    write_competition_exports(None,{},result,tmp_path)
    with (tmp_path/'field_50_points.csv').open(encoding='utf-8-sig',newline='') as stream:
        record = next(csv.DictReader(stream))
    assert record['calibration_basis']=='engineering_assumed'
    assert record['spatial_height_verified']=='False'
    assert record['data_age_s']=='9' and record['quality']=='76'
    assert record['value_dbv_per_m']=='' and record['missing_reason']=='no_support'
