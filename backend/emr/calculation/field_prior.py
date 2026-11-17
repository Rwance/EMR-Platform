"""传播均值：输入独立的可信源位置与训练场强，输出冻结的均值定义。

仅用于说明书第5章的传播趋势，不提供接收测量位置，也不读取评分基准或轨迹真值。
"""
import numpy as np
from scipy.optimize import least_squares
from scipy.special import logsumexp


def select_source_priors(records: list[dict], target_ns: int, frequency_hz: float,
                         configuration: dict) -> tuple[list[dict], list[dict]]:
    """按UTC ns、Hz及来源证据筛源位置；坐标为共同ENU m，位置不确定度为m。说明书5.1。"""
    selected, excluded = [], []
    limits = configuration['prior']
    for record in records:
        try:
            required = ('position_m', 'identity_evidence', 'position_evidence', 'position_uncertainty_m',
                        'valid_start_ns', 'valid_end_ns', 'frequency_low_hz', 'frequency_high_hz')
            if any(record.get(name) in (None, '') for name in required):
                raise ValueError('源先验缺少身份、位置、不确定度、频率或有效期证据')
            if record.get('coordinate_frame') != 'ENU' or record.get('coordinate_origin_lon_lat_alt') != configuration['origin_lon_lat_alt']:
                raise ValueError('源先验与任务ENU原点不一致')
            if not int(record['valid_start_ns']) <= target_ns < int(record['valid_end_ns']):
                continue
            if not record['frequency_low_hz'] <= frequency_hz < record['frequency_high_hz']:
                continue
            if int(record.get('quality', 0)):
                raise ValueError('源先验带未解决质量标记')
            position = np.asarray(record['position_m'], float)
            if position.shape != (configuration['gp']['distance_dimensions'],) or not np.isfinite(position).all():
                raise ValueError('源先验位置维度或数值无效')
            uncertainty = record['position_uncertainty_m']
            if not np.isfinite(uncertainty) or not 0 <= uncertainty <= limits['maximum_source_position_uncertainty_m']:
                raise ValueError('源位置不确定度超出配置适用范围')
            selected.append(dict(record))
        except (ValueError, KeyError, TypeError) as error:
            excluded.append({'observation_id': record.get('observation_id'), 'reason': str(error)})
    if len(selected) > limits['maximum_active_sources']:
        raise ValueError('同切片源先验超过配置资源上限')
    identifiers = [row.get('source_id') for row in selected]
    if len(identifiers) != len(set(identifiers)) or None in identifiers:
        raise ValueError('源先验身份缺失或同源有效期重叠，不能重复叠加')
    return selected, excluded


def propagation_mean(points_m: np.ndarray, model: dict) -> np.ndarray:
    """计算dBV/m均值；源在线性均方场域非相干叠加。输入点m，输出dBV/m。说明书5.3–5.5。"""
    if model['kind'] == 'constant':
        return np.full(len(points_m), model['constant_dbv_per_m'])
    contributions = []
    for source in model['sources']:
        distance_m = np.maximum(np.linalg.norm(points_m - source['position_m'], axis=1), model['reference_distance_m'])
        attenuation_db = 10 * source['path_loss_exponent'] * np.log10(distance_m / model['reference_distance_m'])
        contributions.append(source['reference_field_dbv_per_m'] - attenuation_db)
    return logsumexp(np.asarray(contributions) * np.log(10) / 10, axis=0) * 10 / np.log(10)


def fit_propagation_mean(points_m: np.ndarray, values_dbv_per_m: np.ndarray,
                         sources: list[dict], configuration: dict) -> dict:
    """拟合训练均值或有依据的单源对数距离趋势；多源参数缺失时拒绝不可辨识联合拟合。说明书5.2。"""
    if not sources:
        return {'kind': 'constant', 'constant_dbv_per_m': float(values_dbv_per_m.mean()),
                'reason': 'no_qualified_source_prior', 'parameter_basis': 'training_observations'}
    limits = configuration['prior']
    model = {'kind': 'source_log_distance', 'sources': [dict(row) for row in sources],
             'reference_distance_m': limits['reference_distance_m'], 'noncoherent_sum': True,
             'environment_term': 'unavailable_not_modeled', 'coherent_interference': 'not_modeled'}
    for source in model['sources']:
        source.setdefault('path_loss_exponent', limits['path_loss_exponent'])
        if not limits['path_loss_exponent_bounds'][0] <= source['path_loss_exponent'] <= limits['path_loss_exponent_bounds'][1]:
            raise ValueError('源路径损耗指数超出配置边界')
        if source.get('reference_field_dbv_per_m') is not None:
            if not np.isfinite(source['reference_field_dbv_per_m']) or not source.get('propagation_parameter_evidence'):
                raise ValueError('源参考场强缺少有限数值或参数证据')
            continue
        if len(sources) != 1:
            raise ValueError('多源缺参考场强；不能从总场任意拟合各源参数')
        distance_m = np.maximum(np.linalg.norm(points_m - source['position_m'], axis=1), limits['reference_distance_m'])
        logarithmic_distance = 10 * np.log10(distance_m / limits['reference_distance_m'])
        initial_reference = float(np.median(values_dbv_per_m + source['path_loss_exponent'] * logarithmic_distance))
        identifiable = len(points_m) >= limits['minimum_fit_points'] and distance_m.max() / distance_m.min() >= limits['minimum_distance_ratio']
        if identifiable:
            result = least_squares(lambda vector: vector[0] - vector[1] * logarithmic_distance - values_dbv_per_m,
                [initial_reference, source['path_loss_exponent']],
                bounds=([-np.inf, limits['path_loss_exponent_bounds'][0]], [np.inf, limits['path_loss_exponent_bounds'][1]]),
                loss=limits['robust_loss'], f_scale=limits['robust_scale_db'], max_nfev=limits['maximum_evaluations'])
            if not result.success:
                raise ValueError('传播均值拟合未收敛：' + result.message)
            source.update(reference_field_dbv_per_m=float(result.x[0]), path_loss_exponent=float(result.x[1]), parameter_fit='robust_joint_fit')
        else:
            source.update(reference_field_dbv_per_m=initial_reference, parameter_fit='fixed_exponent_robust_reference')
    return model
