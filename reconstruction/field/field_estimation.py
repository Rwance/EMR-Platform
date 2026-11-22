"""接入统一场图估计器。输入同条件独立测点及配置，输出同模型查询与可恢复模型。

说明书第6–8章；IDW保留为独立基线，不与GP按方差自动混合，不读取评分参考。
"""
import numpy as np

from .configuration import rules
from .field_gp import RadioMapEstimator, FieldState
from .field_prior import select_source_priors


class FieldModelFitError(ValueError):
    """单个切片建模失败；可记录为partial，不能混同检查点损坏。说明书8.3。"""


def fit_slice_model(compatible: dict, values_dbv_per_m: np.ndarray, target_ns: int,
                     frequency_hz: float, configuration: dict) -> tuple[RadioMapEstimator | None, dict]:
    """为切片冻结模型；位置m、场强dBV/m、不确定度dB，缺方差显式使用未标定初值。说明书6.3。"""
    if configuration['estimator'] == 'idw' or not compatible:
        return None, {'algorithm': 'restricted_idw' if compatible else 'unavailable', 'reason': None if compatible else 'no_compatible_measurements'}
    dimension = configuration['gp']['distance_dimensions']
    points = np.asarray(list(compatible), float).reshape(-1, dimension)
    if dimension == 3:
        if len(points) < configuration['gp']['minimum_3d_points'] or np.ptp(points[:, 2]) < configuration['gp']['minimum_vertical_span_m']:
            raise FieldModelFitError('三维GP缺少足够真实竖向分布，不能从单高度层生成三维测量支撑')
    uncertainties, bases = [], []
    for records in compatible.values():
        declared = [row.get('measurement_standard_uncertainty_db', row.get('calibration_evidence', {}).get('measurement_standard_uncertainty_db')) for row in records]
        if any(value is not None and (not isinstance(value, (int, float)) or not np.isfinite(value) or value < 0) for value in declared):
            raise FieldModelFitError('测量标准不确定度必须为有限非负dB数值；非法提供值不能静默替换为初值')
        valid = [float(value) for value in declared if value is not None]
        uncertainties.append(max(valid) if len(valid) == len(records) else configuration['gp']['unknown_measurement_standard_uncertainty_db'])
        bases.append('provided_conservative_group_uncertainty' if len(valid) == len(records) else 'engineering_initialization_unverified')
    try:
        sources, excluded = select_source_priors(configuration.get('source_priors', []), target_ns, frequency_hz, configuration)
        model_configuration = {**configuration, 'diagnostic_neighbors': rules()['field']['max_neighbors']}
        model = RadioMapEstimator.fit(points, values_dbv_per_m, np.asarray(uncertainties), model_configuration, sources)
    except ValueError as error:
        raise FieldModelFitError(str(error)) from error
    metadata = {**model.diagnostics, 'measurement_uncertainty_basis': bases, 'excluded_source_priors': excluded,
                'configuration': model_configuration, 'dimension': dimension,
                'state_codes': {'0': 'unsupported', '1': 'measured_location_posterior', '2': 'measurement_supported_estimate', '3': 'model_extrapolated'},
                'support_index_definition': 'nearest_diagnostic_neighbors_gp_uses_all_training_points'}
    return model, metadata


def query_slice_model(model: RadioMapEstimator | None, compatible: dict, values_dbv_per_m: np.ndarray,
                       queries_m: np.ndarray, configuration: dict) -> dict:
    """地图、指定点共用查询；返回NaN/mask或真实模型计算值，不另建展示算法。说明书7.1。"""
    if model is not None:
        return model.predict(queries_m)
    from .field import restricted_idw
    points = np.asarray(list(compatible), float).reshape(-1, 2)
    output = restricted_idw(points, values_dbv_per_m, queries_m, configuration['support_radius_m'])
    output['state'] = np.where(output['valid_mask'], FieldState.INTERPOLATED, FieldState.UNSUPPORTED).astype('uint8')
    output['measurement_supported_mask'] = output['valid_mask'].copy()
    output['latent_standard_deviation_db'] = np.full(len(queries_m), np.nan)
    output['observation_standard_deviation_db'] = np.full(len(queries_m), np.nan)
    return output
