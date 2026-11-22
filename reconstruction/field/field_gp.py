"""无线电地图估计器：独立测点m/dBV/m到冻结Matérn5/2残差GP及同口径点查询。

说明书第5–7章。复用SciPy分解，不读取原始设备文件、评分参考或身份真值。
测量方差、数值稳定项和模型条件标准差分别保存，不给出未经标定的现场置信区间。
"""
from dataclasses import dataclass
from enum import IntEnum

import numpy as np
from scipy.linalg import cholesky, cho_solve, solve_triangular
from scipy.optimize import minimize
from scipy.spatial import Delaunay, KDTree, QhullError

from .field_prior import fit_propagation_mean, propagation_mean


class FieldState(IntEnum):
    """逐格适用状态，独立于质量位和标准差。说明书7.2。"""
    UNSUPPORTED = 0
    MEASURED = 1
    INTERPOLATED = 2
    MODEL_EXTRAPOLATED = 3


def matern_five_halves(left_m: np.ndarray, right_m: np.ndarray,
                        length_scales_m: np.ndarray, signal_variance_db2: float) -> np.ndarray:
    """Matérn5/2协方差；距离m、长度尺度m，返回dB²。常数为核的数学定义，说明书6.2。"""
    radius = np.linalg.norm((left_m[:, None, :] - right_m[None, :, :]) / length_scales_m, axis=2)
    scaled = np.sqrt(5) * radius
    return signal_variance_db2 * (1 + scaled + scaled ** 2 / 3) * np.exp(-scaled)


def factor_covariance(points_m: np.ndarray, variances_db2: np.ndarray, lengths_m: np.ndarray,
                       signal_variance_db2: float, configuration: dict) -> tuple[np.ndarray, float]:
    """含逐点测量方差的协方差Cholesky；仅数值失败按配置递增稳定项，超限显式失败。说明书6.3–6.4。"""
    covariance = matern_five_halves(points_m, points_m, lengths_m, signal_variance_db2)
    jitter = configuration['jitter_variance_db2']
    while jitter <= configuration['maximum_jitter_variance_db2']:
        try:
            return cholesky(covariance + np.diag(variances_db2 + jitter), lower=True), jitter
        except np.linalg.LinAlgError:
            jitter *= configuration['jitter_multiplier']
    raise ValueError('GP协方差分解失败，已达到数值稳定项上限')


def optimize_kernel(points_m: np.ndarray, residual_db: np.ndarray, variances_db2: np.ndarray,
                    configuration: dict) -> tuple[np.ndarray, float, dict]:
    """可选有界边际似然拟合；样本不足冻结工程初值，保存初值/边界/收敛状态。说明书6.4。"""
    dimension = points_m.shape[1]
    lengths = np.asarray(configuration['length_scales_m'][:dimension], float)
    deviation = configuration['signal_standard_deviation_db']
    if not configuration['optimize'] or len(points_m) < configuration['minimum_optimization_points']:
        return lengths, deviation ** 2, {'enabled': False, 'reason': 'disabled_or_insufficient_independent_positions'}
    initial = np.log([*lengths, deviation])
    bounds = [tuple(np.log(configuration['length_scale_bounds_m']))] * dimension
    bounds += [tuple(np.log(configuration['signal_standard_deviation_bounds_db']))]
    def negative_log_likelihood(vector):
        """在训练集上求负对数边际似然，参数为对数长度尺度与核标准差；说明书6.4。"""
        kernel_lengths, kernel_deviation = np.exp(vector[:-1]), np.exp(vector[-1])
        factor, _ = factor_covariance(points_m, variances_db2, kernel_lengths, kernel_deviation ** 2, configuration)
        coefficient = cho_solve((factor, True), residual_db)
        return float(residual_db @ coefficient / 2 + np.log(np.diag(factor)).sum() + len(points_m) * np.log(2 * np.pi) / 2)
    result = minimize(negative_log_likelihood, initial, method='L-BFGS-B', bounds=bounds,
                      options={'maxiter': configuration['maximum_optimizer_iterations'], 'ftol': configuration['optimizer_tolerance']})
    if not result.success:
        raise ValueError('GP边际似然拟合未收敛：' + str(result.message))
    return np.exp(result.x[:-1]), float(np.exp(result.x[-1]) ** 2), {
        'enabled': True, 'converged': True, 'initial_log_parameters': initial.tolist(),
        'log_parameter_bounds': bounds, 'iterations': int(result.nit), 'objective': float(result.fun)}


@dataclass
class RadioMapEstimator:
    """冻结模型；训练数组独立存文件，可安全回载，无pickle。说明书8.1。"""
    points_m: np.ndarray
    values_dbv_per_m: np.ndarray
    measurement_variances_db2: np.ndarray
    lengths_m: np.ndarray
    signal_variance_db2: float
    cholesky_factor: np.ndarray
    coefficient: np.ndarray
    mean_model: dict
    configuration: dict
    diagnostics: dict

    @classmethod
    def fit(cls, points_m: np.ndarray, values_dbv_per_m: np.ndarray, uncertainties_db: np.ndarray,
            configuration: dict, sources: list[dict] | None = None):
        """输入N×D位置m、N个dBV/m、N个非负dB标准不确定度，返回冻结模型。说明书6。"""
        points_m, values_dbv_per_m = np.asarray(points_m, float), np.asarray(values_dbv_per_m, float)
        uncertainties_db = np.asarray(uncertainties_db, float)
        count = len(points_m)
        if points_m.ndim != 2 or points_m.shape[1] not in (2, 3) or not count:
            raise ValueError('GP需要至少一个二维或三维独立测量位置')
        if values_dbv_per_m.shape != (count,) or uncertainties_db.shape != (count,):
            raise ValueError('GP测点、场强及逐点不确定度长度不一致')
        if not np.isfinite(points_m).all() or not np.isfinite(values_dbv_per_m).all() or not np.isfinite(uncertainties_db).all() or np.any(uncertainties_db < 0):
            raise ValueError('GP输入含非有限数或负不确定度')
        if count > configuration['gp']['maximum_training_points']:
            raise ValueError('GP独立点数超过精确模型资源上限，请明确分区后分批运行')
        mean = fit_propagation_mean(points_m, values_dbv_per_m, sources or [], configuration)
        residual = values_dbv_per_m - propagation_mean(points_m, mean)
        variances = uncertainties_db ** 2
        lengths, signal_variance, optimization = optimize_kernel(points_m, residual, variances, configuration['gp'])
        factor, jitter = factor_covariance(points_m, variances, lengths, signal_variance, configuration['gp'])
        diagnostics = {'algorithm': 'matern_5_2_residual_gp', 'model_version': configuration['model_version'],
            'mean_model': mean, 'length_scales_m': lengths.tolist(), 'signal_variance_db2': signal_variance,
            'jitter_variance_db2': jitter, 'optimization': optimization,
            'parameter_basis': configuration['gp']['parameter_basis'], 'training_point_count': count,
            'support_policy': configuration['gp'].get('support_policy', 'legacy_global_hull'),
            'support_definition': 'local_geometry_is_not_independent_accuracy_validation',
            'standard_deviation_gate_note': '条件标准差上限不等于经现场标定的精度阈值；核标准差等于门限时不提供额外筛选保证',
            'standard_deviation_definition': 'conditional_latent_field_not_calibrated_confidence_interval',
            'observation_prediction_noise_variance_db2': float(variances.mean()),
            'observation_prediction_noise_definition': 'generic_next_observation_uses_training_mean_measurement_variance'}
        return cls(points_m, values_dbv_per_m, variances, lengths, signal_variance, factor,
                   cho_solve((factor, True), residual), mean, configuration, diagnostics)

    def predict(self, queries_m: np.ndarray) -> dict:
        """同模型分块查询；输入M×D米，返回dBV/m、潜在场/新观测标准差dB、状态与支撑。说明书6.5、7。"""
        queries_m = np.asarray(queries_m, float)
        if queries_m.ndim != 2 or queries_m.shape[1] != self.points_m.shape[1] or not np.isfinite(queries_m).all():
            raise ValueError('查询坐标维度无效或含非有限数')
        means, variances = [], []
        for start in range(0, len(queries_m), self.configuration['gp']['query_block_size']):
            block = queries_m[start:start + self.configuration['gp']['query_block_size']]
            covariance = matern_five_halves(self.points_m, block, self.lengths_m, self.signal_variance_db2)
            projection = solve_triangular(self.cholesky_factor, covariance, lower=True)
            means.append(propagation_mean(block, self.mean_model) + covariance.T @ self.coefficient)
            variances.append(np.maximum(self.signal_variance_db2 - np.sum(projection ** 2, axis=0), 0))
        values = np.concatenate(means) if means else np.empty(0)
        latent_std = np.sqrt(np.concatenate(variances)) if variances else np.empty(0)
        output = self._query_support(queries_m, latent_std)
        if not self.configuration['gp']['extrapolation_enabled']:
            values[output['state'] == FieldState.MODEL_EXTRAPOLATED] = np.nan
            output['state'][~np.isfinite(values)] = FieldState.UNSUPPORTED
        output.update(values=values, valid_mask=np.isfinite(values), latent_standard_deviation_db=latent_std,
                      observation_standard_deviation_db=np.sqrt(latent_std ** 2 + np.mean(self.measurement_variances_db2)))
        return output

    def _query_support(self, queries_m: np.ndarray, latent_std_db: np.ndarray) -> dict:
        """几何与可信范围分别标记，不把凸包外预测称为实测支撑。说明书7.2。"""
        neighbors = min(len(self.points_m), self.configuration['diagnostic_neighbors'])
        distances, indices = KDTree(self.points_m).query(queries_m, k=neighbors)
        distances = np.asarray(distances).reshape(len(queries_m), neighbors)
        indices = np.asarray(indices, dtype='int32').reshape(len(queries_m), neighbors)
        nearest = distances[:, 0]
        states = np.full(len(queries_m), FieldState.MODEL_EXTRAPOLATED, dtype='uint8')
        try:
            inside = Delaunay(self.points_m).find_simplex(queries_m) >= 0
        except QhullError:
            inside = np.zeros(len(queries_m), bool)
        singular_values = np.linalg.svd(self.points_m - self.points_m.mean(axis=0), compute_uv=False)
        if len(singular_values) < self.points_m.shape[1] or singular_values[-1] <= singular_values[0] * self.configuration['collinear_ratio']:
            inside[:] = False
        supported = inside & (nearest <= self.configuration['support_radius_m'])
        if self.configuration['gp'].get('support_policy') == 'local_geometry_v1':
            supported[:] = False
            groups = {}
            for index in range(len(queries_m)):
                local = tuple(sorted(indices[index][distances[index] <= self.configuration['support_radius_m']].tolist()))
                groups.setdefault(local, []).append(index)
            for local, query_indices in groups.items():
                minimum = max(self.configuration['gp']['minimum_local_support_points'], self.points_m.shape[1]+1)
                if len(local) < minimum:
                    continue
                points = self.points_m[list(local)]
                singular = np.linalg.svd(points-points.mean(axis=0), compute_uv=False)
                if len(singular) < points.shape[1] or singular[-1] <= singular[0]*self.configuration['collinear_ratio']:
                    continue
                try:
                    supported[query_indices] = Delaunay(points).find_simplex(queries_m[query_indices]) >= 0
                except QhullError:
                    continue
        supported &= latent_std_db <= self.configuration['gp']['maximum_supported_standard_deviation_db']
        states[supported] = FieldState.INTERPOLATED
        states[nearest <= self.configuration['coincident_tolerance_m']] = FieldState.MEASURED
        return {'state': states, 'measurement_supported_mask': (states == FieldState.INTERPOLATED) | (states == FieldState.MEASURED),
                'nearest_m': nearest, 'support_count': np.full(len(queries_m), len(self.points_m), dtype='uint16'),
                'local_support_count': np.sum(distances <= self.configuration['support_radius_m'], axis=1).astype('uint16'),
                'used_indices': indices}

    def frozen_arrays(self) -> dict:
        """返回可校验模型数值，无反序列化执行能力。说明书8.3。"""
        return {'training_positions_m': self.points_m, 'training_values_dbv_per_m': self.values_dbv_per_m,
                'training_variances_db2': self.measurement_variances_db2, 'cholesky_factor': self.cholesky_factor,
                'coefficient': self.coefficient}

    @classmethod
    def restore(cls, metadata: dict, arrays: dict):
        """从已校验数组和冻结JSON恢复；不重新拟合，点查询与原版本一致。说明书8.3。"""
        return cls(arrays['training_positions_m'], arrays['training_values_dbv_per_m'], arrays['training_variances_db2'],
            np.asarray(metadata['length_scales_m']), metadata['signal_variance_db2'], arrays['cholesky_factor'],
            arrays['coefficient'], metadata['mean_model'], metadata['configuration'], metadata)
