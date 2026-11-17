"""说明书5–8章数学不变量；仅内存中的代数样本，不生成或导入仿真监测文件。"""
import copy
import numpy as np
import pytest
from emr.calculation.configuration import parameters, rules
from emr.calculation.field_gp import RadioMapEstimator, FieldState, matern_five_halves
from emr.calculation.field_prior import propagation_mean, select_source_priors


def configuration():
    """冻结工程初值，不将这些数值当作实测标定。"""
    result = copy.deepcopy(parameters()['field'])
    result['diagnostic_neighbors'] = rules()['field']['max_neighbors']
    result['origin_lon_lat_alt'] = [113., 31., 0.]
    return result


def test_gp_covariance_and_prediction_match_independent_linear_system():
    options = configuration()
    points = np.array([[0., 0.], [100., 0.]])
    values = np.array([-40., -60.])
    uncertainties = np.array([2., 4.])
    model = RadioMapEstimator.fit(points, values, uncertainties, options)
    distance = np.sqrt(5) * 100 / 250
    off_diagonal = 36 * (1 + distance + distance * distance / 3) * np.exp(-distance)
    covariance = np.array([[36 + 4 + 1e-8, off_diagonal], [off_diagonal, 36 + 16 + 1e-8]])
    query_covariance = np.array([36., off_diagonal])
    expected_mean = -50 + query_covariance @ np.linalg.solve(covariance, values + 50)
    expected_variance = 36 - query_covariance @ np.linalg.solve(covariance, query_covariance)
    prediction = model.predict(points[:1])
    assert prediction['values'][0] == pytest.approx(expected_mean)
    assert prediction['latent_standard_deviation_db'][0] ** 2 == pytest.approx(expected_variance)
    assert prediction['observation_standard_deviation_db'][0] ** 2 == pytest.approx(expected_variance + 10)


def test_gp_keeps_extrapolation_separate_from_measurement_support():
    model = RadioMapEstimator.fit(np.array([[0., 0.], [100., 0.]]), np.array([-40., -60.]), np.ones(2), configuration())
    prediction = model.predict(np.array([[50., 50.], [0., 0.]]))
    assert np.isfinite(prediction['values']).all()
    assert prediction['state'].tolist() == [FieldState.MODEL_EXTRAPOLATED, FieldState.MEASURED]
    assert prediction['measurement_supported_mask'].tolist() == [False, True]


def test_gp_frozen_restore_and_query_blocking_are_numerically_identical():
    options = configuration()
    options['gp']['query_block_size'] = 1
    model = RadioMapEstimator.fit(np.array([[0., 0.], [100., 0.], [0., 100.]]), np.array([-40., -60., -50.]), np.ones(3), options)
    queries = np.array([[10., 10.], [20., 20.]])
    restored = RadioMapEstimator.restore({**model.diagnostics, 'configuration': options}, model.frozen_arrays())
    assert np.array_equal(model.predict(queries)['values'], restored.predict(queries)['values'])
    options['gp']['query_block_size'] = 2
    assert np.allclose(model.predict(queries)['values'], restored.predict(queries)['values'], rtol=0, atol=1e-12)


def test_source_mean_combines_noncoherent_fields_and_is_not_db_sum():
    source = {'position_m': [0., 0.], 'reference_field_dbv_per_m': -40., 'path_loss_exponent': 2}
    mean = propagation_mean(np.array([[1., 0.], [10., 0.]]), {'kind': 'source_log_distance', 'sources': [source, source], 'reference_distance_m': 1})
    assert mean == pytest.approx(np.array([-40., -60.]) + 10 * np.log10(2))


def test_source_prior_requires_identity_position_time_and_coordinate_evidence():
    options = configuration()
    selected, excluded = select_source_priors([{'source_id': 'untrusted', 'position_m': [0., 0.]}], 0, 800e6, options)
    assert not selected and len(excluded) == 1


def test_negative_noise_and_resource_overflow_are_rejected():
    with pytest.raises(ValueError, match='负不确定度'):
        RadioMapEstimator.fit(np.array([[0., 0.]]), np.array([-40.]), np.array([-1.]), configuration())
    options = configuration()
    options['gp']['maximum_training_points'] = 1
    with pytest.raises(ValueError, match='资源上限'):
        RadioMapEstimator.fit(np.array([[0., 0.], [1., 1.]]), np.zeros(2), np.ones(2), options)


def test_matern_kernel_variance_and_symmetry():
    points = np.array([[0., 0.], [10., 20.]])
    covariance = matern_five_halves(points, points, np.array([10., 20.]), 9)
    assert np.diag(covariance).tolist() == [9, 9]
    assert np.array_equal(covariance, covariance.T)
    assert np.linalg.eigvalsh(covariance).min() > 0


def test_unverified_noise_is_explicit_in_slice_model():
    from emr.calculation.field_estimation import fit_slice_model
    _, metadata = fit_slice_model({(0., 0.): [{'observation_id': 'algebra'}]}, np.array([-40.]), 0, 800e6, configuration())
    assert metadata['measurement_uncertainty_basis'] == ['engineering_initialization_unverified']
    assert metadata['mean_model']['kind'] == 'constant'


def test_field_band_integration_uses_overlap_width_and_rejects_digital_psd():
    from emr.calculation.field_frequency import received_band_observation
    frame = {'time_ns': '0', 'psd_unit': 'W/Hz', 'psd_linear_per_hz': [2., 4.], 'frequency_edges_hz': [100., 110., 120.]}
    band = {'frequency_low_hz': 105., 'frequency_high_hz': 115.}
    result = received_band_observation(frame, band)
    assert result['value'] == pytest.approx(10 * np.log10(30) + 30)
    with pytest.raises(ValueError, match='覆盖不完整'):
        received_band_observation(frame, {**band, 'frequency_high_hz': 125.})
    with pytest.raises(ValueError, match='数字PSD'):
        received_band_observation({**frame, 'psd_unit': 'digital_amplitude_squared/Hz'}, band)


def test_field_level_cannot_be_rescaled_into_another_band_without_spectrum():
    from emr.calculation.field_frequency import select_field_band
    observations = [{'observation_id': 'algebra', 'source_file_id': 'no_file', 'frequency_hz': 800e6, 'bandwidth_hz': 75000}]
    accepted, excluded = select_field_band(observations, {'field_target_band': {'frequency_low_hz': 799e6, 'frequency_high_hz': 801e6}})
    assert not accepted and '缺原频谱' in excluded[0]['reason']


def test_source_prior_residual_gp_preserves_analytic_log_distance_mean():
    options = configuration()
    points = np.array([[10., 0.], [20., 0.], [40., 0.], [80., 0.], [160., 0.], [320., 0.]])
    values = -30 - 25 * np.log10(points[:, 0])
    source = {'position_m': [0., 0.], 'source_id': 'algebra', 'path_loss_exponent': 2.}
    model = RadioMapEstimator.fit(points, values, np.ones(len(points)), options, [source])
    prior = model.mean_model['sources'][0]
    assert prior['path_loss_exponent'] == pytest.approx(2.5, abs=1e-6)
    assert prior['reference_field_dbv_per_m'] == pytest.approx(-30, abs=1e-6)
    assert model.predict(np.array([[1000., 0.]]))['values'][0] == pytest.approx(-105, abs=1e-6)


def test_negative_declared_measurement_uncertainty_is_not_replaced_by_default():
    from emr.calculation.field_estimation import fit_slice_model, FieldModelFitError
    with pytest.raises(FieldModelFitError, match='非法提供值'):
        fit_slice_model({(0., 0.): [{'observation_id': 'algebra', 'measurement_standard_uncertainty_db': -2}]}, np.array([-40.]), 0, 800e6, configuration())


def test_source_prior_validity_is_half_open_and_duplicate_sources_are_rejected():
    options = configuration()
    source = {'source_id':'algebra','position_m':[0.,0.],'identity_evidence':'algebra contract',
        'position_evidence':'algebra contract','position_uncertainty_m':1.,'valid_start_ns':'0','valid_end_ns':'10',
        'frequency_low_hz':799e6,'frequency_high_hz':801e6,'coordinate_frame':'ENU',
        'coordinate_origin_lon_lat_alt':options['origin_lon_lat_alt']}
    selected, excluded = select_source_priors([source], 0, 800e6, options)
    assert len(selected)==1 and not excluded
    assert select_source_priors([source], 10, 800e6, options)==([],[])
    with pytest.raises(ValueError,match='重叠'):
        select_source_priors([source,source],0,800e6,options)


def test_three_dimensional_model_refuses_a_single_real_height_layer():
    from emr.calculation.field_estimation import fit_slice_model, FieldModelFitError
    options=configuration()
    options['gp']['distance_dimensions']=3
    compatible={(float(index),float(index),0.):[{'observation_id':str(index)}] for index in range(6)}
    with pytest.raises(FieldModelFitError,match='竖向分布'):
        fit_slice_model(compatible,np.zeros(6),0,800e6,options)
