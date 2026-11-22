"""观测→校准→时间/频率切片→传播均值与残差GP→网格；不读取评分真值。

输入单位显式，输出dBV/m与支撑掩码。依据方案第6章、规范2.2.1(2)。
"""
import numpy as np
from scipy.spatial import Delaunay, KDTree, QhullError

from ..common import Quality, to_ns
from ..coordinates import lla_to_enu
from .configuration import parameters, rules, nanoseconds_per_second
from .field_gp import FieldState


def field_strength_dbv_per_m(value: float, unit: str, calibration: dict | None) -> float:
    """换算物理量；value按unit给出，校准须有来源；不将接收电平直接标场强。
    依据：方案第6章；字段单位见docs/input_format.md。"""
    if not np.isfinite(value):
        raise ValueError('测量值不是有限数')
    conversion = parameters()
    if unit == 'dBV/m':
        return float(value)
    if unit in ('dBuV/m', 'dBμV/m'):
        return float(value - conversion['microvolt_to_volt_db'])
    if unit == 'V/m' and value > 0:
        return float(conversion['logarithmic_field_factor'] * np.log10(value))
    if not calibration or not all(name in calibration for name in ('antenna_factor_db_per_m', 'cable_loss_db', 'receiver_gain_db', 'impedance_ohm', 'source_file_id')):
        raise ValueError('缺少有来源的AF/L/G/阻抗校准链')
    if not np.isfinite([calibration[name] for name in ('antenna_factor_db_per_m', 'cable_loss_db', 'receiver_gain_db', 'impedance_ohm')]).all():
        raise ValueError('AF/L/G/阻抗校准含非有限数')
    if calibration['impedance_ohm'] <= 0:
        raise ValueError('阻抗必须为正')
    if unit == 'dBuV':
        voltage_dbuv = value
    elif unit == 'dBm':
        voltage_dbuv = value - conversion['dbm_to_watt_db'] + conversion['logarithmic_power_factor'] * np.log10(calibration['impedance_ohm']) + conversion['microvolt_to_volt_db']
    else:
        raise ValueError('不支持或非法的物理量：' + unit)
    return float(voltage_dbuv + calibration['antenna_factor_db_per_m'] + calibration['cable_loss_db'] - calibration['receiver_gain_db'] - conversion['microvolt_to_volt_db'])


def horizontal_position(observation: dict, origin: list[float]) -> list[float]:
    """返回本任务共同ENU原点下的m；未测高度用参考面，不宣称三维定位。
    依据：方案第6章；字段单位见docs/input_format.md。"""
    if 'x_m' in observation and 'y_m' in observation:
        if observation.get('coordinate_origin_lon_lat_alt') is not None and list(observation['coordinate_origin_lon_lat_alt']) != list(origin):
            raise ValueError('水平ENU原点与任务原点冲突，必须显式转换后接入')
        if observation.get('coordinate_frame', 'ENU') != 'ENU':
            raise ValueError('平面坐标不是本任务约定ENU米，需显式转换后接入')
        position=[float(observation['x_m']),float(observation['y_m'])]
        if not np.isfinite(position).all():
            raise ValueError('观测平面坐标非有限数')
        return position
    longitude = float(observation['longitude_deg'])
    latitude = float(observation['latitude_deg'])
    if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
        raise ValueError('观测经纬度越界')
    if observation.get('geodetic_datum', 'WGS84') != 'WGS84':
        raise ValueError('经纬度基准尚未适配：' + observation['geodetic_datum'])
    position = lla_to_enu(longitude, latitude, observation.get('altitude_m', 0), tuple(origin))[:2]
    if not np.isfinite(position).all():
        raise ValueError('ENU转换产生无效坐标，请检查高度及原点')
    return position.tolist()


def restricted_idw(points_m: np.ndarray, values_dbv_per_m: np.ndarray, queries_m: np.ndarray, support_radius_m: float) -> dict:
    """计算受限二维IDW，不填凸包外或支撑不足的查询点。
    参数：points_m为[N,2]东/北米，values_dbv_per_m为[N]场强；queries_m为[M,2]格心，半径单位m。
    返回：估值、有效掩码、支撑数、最近距离m及测点索引；无支撑保留NaN文件值/接口null。
    重合点直接取值；一般分支使用规则配置的邻点数、p与非共线/凸包/半径约束。
    依据：方案第6章。"""
    rule = rules()['field']
    limits = parameters()['field']
    values = np.full(len(queries_m), np.nan)
    supported = np.zeros(len(queries_m), dtype=bool)
    counts = np.zeros(len(queries_m), dtype='uint16')
    nearest_m = np.full(len(queries_m), np.nan)
    used_indices = np.full((len(queries_m), rule['max_neighbors']), -1, dtype='int32')
    if not len(points_m):
        return {'values': values, 'valid_mask': supported, 'support_count': counts, 'nearest_m': nearest_m, 'used_indices': used_indices}
    distances, indices = KDTree(points_m).query(queries_m, k=min(len(points_m), rule['max_neighbors']))
    distances, indices = np.asarray(distances).reshape(len(queries_m), -1), np.asarray(indices).reshape(len(queries_m), -1)
    nearest_m[:] = distances[:, 0]
    try:
        in_hull = Delaunay(points_m).find_simplex(queries_m) >= 0
    except QhullError:
        in_hull = np.zeros(len(queries_m), dtype=bool)
    for query_index, neighbors in enumerate(indices):
        if distances[query_index, 0] <= limits['coincident_tolerance_m']:
            used = neighbors[:1]
            values[query_index] = values_dbv_per_m[used[0]]
        else:
            used = neighbors[distances[query_index] <= support_radius_m]
            if len(used) < rule['minimum_support_points'] or not in_hull[query_index]:
                continue
            singular = np.linalg.svd(points_m[used] - points_m[used].mean(axis=0), compute_uv=False)
            if singular[-1] <= singular[0] * limits['collinear_ratio']:
                continue
            weights = 1 / np.linalg.norm(points_m[used] - queries_m[query_index], axis=1) ** rule['distance_power']
            values[query_index] = np.dot(weights, values_dbv_per_m[used]) / weights.sum()
        supported[query_index] = True
        counts[query_index] = len(used)
        used_indices[query_index, :len(used)] = used
    return {'values': values, 'valid_mask': supported, 'support_count': counts, 'nearest_m': nearest_m, 'used_indices': used_indices}


def normalize_field_observations(observations: list[dict], calibrations: dict, origin: list[float]) -> tuple[list, list]:
    """校准与质量过滤；输出有来源的dBV/m观测，排除项保留理由和原单位。
    依据：方案第6章；字段单位见docs/input_format.md。"""
    accepted, excluded = [], []
    for observation in observations:
        try:
            if observation['record_kind'] != 'FieldObservation':
                raise ValueError('当前记录是原生接收量/表格，尚非规范场强观测')
            required=('time_ns','frequency_hz','bandwidth_hz','detector','polarization','value','unit')
            if any(observation.get(name) in (None,'') for name in required):
                raise ValueError('场强定义字段不完整：'+','.join(name for name in required if observation.get(name) in (None,'')))
            if not np.isfinite([observation[name] for name in ('frequency_hz', 'bandwidth_hz')]).all() or observation['frequency_hz'] <= 0 or observation['bandwidth_hz'] <= 0:
                raise ValueError('场强频率/带宽须为有限正Hz，高度须为有限m')
            invalid = int(Quality.MISSING | Quality.INVALID | Quality.TIME_UNCERTAIN | Quality.UNSUPPORTED | Quality.UNCALIBRATED)
            if observation.get('calibration_basis') == 'engineering_assumed':
                invalid = int(Quality.MISSING | Quality.INVALID | Quality.UNSUPPORTED)
            if int(observation.get('quality', 0)) & invalid:
                raise ValueError('测量质量或时间定义不足')
            calibration = calibrations.get(observation.get('calibration_id'))
            if not calibration:
                raise ValueError('缺少逐测量校准来源引用')
            validate_calibration_scope(observation, calibration)
            value = field_strength_dbv_per_m(float(observation['value']), observation['unit'], calibration)
            from .field_coordinates import resolve_field_position
            spatial = resolve_field_position(observation, origin)
            normalized = {**observation, **spatial, 'field_dbv_per_m': value, 'position_m': spatial['position_enu_m'][:2]}
            if observation.get('height_m') is None or observation.get('height_datum') is None:
                if spatial['height_resolution_state'] != 'resolved':
                    raise ValueError('缺少明确高度定义或可追溯三维坐标')
                normalized.update(height_m=spatial['position_enu_m'][2], height_datum='ENU_UP')
            accepted.append(normalized)
        except (ValueError, KeyError, TypeError) as error:
            excluded.append({'observation_id': observation['observation_id'], 'reason': str(error), 'source_file_id': observation['source_file_id']})
    return accepted, excluded


def validate_calibration_scope(observation: dict, calibration: dict) -> None:
    """校验已声明的校准设备/频率/有效期范围，不将缺省范围解释为现场认证。
    依据：方案第6章。
    """
    for name in ('station_id', 'frequency_hz', 'bandwidth_hz', 'polarization', 'detector'):
        if calibration.get(name) is not None and calibration[name] != observation.get(name):
            raise ValueError('测量与校准定义不一致：' + name)
    if calibration.get('status') in ('invalid', 'expired', 'uncalibrated'):
        raise ValueError('校准记录状态不可用于场强：' + calibration['status'])
    frequency_hz = observation['frequency_hz']
    bandwidth_hz = observation.get('bandwidth_hz', 0)
    lower = observation.get('frequency_low_hz', frequency_hz-bandwidth_hz/2)
    upper = observation.get('frequency_high_hz', frequency_hz+bandwidth_hz/2)
    if not np.isfinite([frequency_hz, bandwidth_hz, lower, upper]).all() or bandwidth_hz < 0 or lower > upper:
        raise ValueError('校准适用检查遇到无效积分频带')
    if not np.isclose(upper-lower, bandwidth_hz, rtol=0, atol=parameters()['frequency_support_tolerance_hz']):
        raise ValueError('积分带宽与频率边界不一致，不能以较窄边界绕过校准范围检查')
    approximation = calibration.get('frequency_scope') == 'center_with_band_approximation'
    if approximation and (not calibration.get('band_approximation_evidence') or calibration.get('maximum_bandwidth_hz', 0) < bandwidth_hz):
        raise ValueError('中心频率校准近似缺少带内适用证据或允许带宽')
    if not approximation and ((calibration.get('frequency_low_hz') is not None and lower < calibration['frequency_low_hz']) or
                              (calibration.get('frequency_high_hz') is not None and upper > calibration['frequency_high_hz'])):
        raise ValueError('积分频带超出校准覆盖范围；不得仅按中心频率放行')
    if 'frequency_low_hz' in calibration and frequency_hz < calibration['frequency_low_hz']:
        raise ValueError('测量频率低于校准范围')
    if 'frequency_high_hz' in calibration and frequency_hz >= calibration['frequency_high_hz']:
        raise ValueError('测量频率超出校准半开范围')
    for name, comparison in (('valid_start_ns', lambda time, boundary: time < boundary), ('valid_end_ns', lambda time, boundary: time >= boundary)):
        if calibration.get(name) is not None and comparison(int(observation['time_ns']), to_ns(calibration[name])):
            raise ValueError('测量时间不在校准有效期：' + name)


def reconstruct_slice(observations: list[dict], target_ns: int, frequency_hz: float, options: dict) -> tuple[dict, dict]:
    """在指定时刻构建同定义场强网格，不使用整分钟平均替代瞬时值。
    参数：observations为合格dBV/m观测；target_ns为UTC纳秒，frequency_hz为Hz，options含边界/高度m及检波定义。
    返回：标量元数据和grid[j,i]数组，i向东、j向北；支撑、时偏与估计质量一并返回。
    依据：方案第6章。"""
    configuration = {**parameters()['field'], **options}
    lower_x, lower_y, upper_x, upper_y = configuration['bounds_m']
    grid_m = rules()['field']['grid_size_m']
    east = np.arange(lower_x + grid_m / 2, upper_x, grid_m)
    north = np.arange(lower_y + grid_m / 2, upper_y, grid_m)
    if len(east) * len(north) > configuration['maximum_grid_cells']:
        raise ValueError('场图超过配置的网格规模')
    mesh_east, mesh_north = np.meshgrid(east, north)
    queries = np.column_stack((mesh_east.ravel(), mesh_north.ravel()))
    from .field_points import prepare_measurement_points
    compatible, values, position_conflicts = prepare_measurement_points(observations, target_ns, frequency_hz, configuration)
    from .field_estimation import fit_slice_model, query_slice_model
    model, model_metadata = fit_slice_model(compatible, values, target_ns, frequency_hz, configuration)
    dimension = configuration['gp']['distance_dimensions']
    points = np.asarray(list(compatible), float).reshape(-1, dimension)
    if dimension == 3:
        queries = np.column_stack((queries, np.full(len(queries), configuration['height_m'])))
    reconstruction = query_slice_model(model, compatible, values, queries, configuration)
    shape = (len(north), len(east))
    arrays = {name: array.reshape(*shape, -1) if array.ndim > 1 else array.reshape(shape) for name, array in reconstruction.items()}
    support_ids = [[row['observation_id'] for row in records] for records in compatible.values()]
    temporal_basis = configuration.get('temporal_basis', 'instantaneous_with_tolerance')
    metadata = {'temporal_basis': temporal_basis,
                'duplicate_observation_mappings': [{'retained_observation_id': row['observation_id'], 'duplicate_observation_ids': row['duplicate_observation_ids']}
                    for records in compatible.values() for row in records if row.get('duplicate_observation_ids')],
                'engineering_height_stratum': configuration.get('engineering_height_stratum'),
                'spatial_height_verified': not any(row.get('height_resolution_state') != 'resolved' for rows in compatible.values() for row in rows),
                'supported_cell_count': int(reconstruction['valid_mask'].sum()),
                'layer_z_m': configuration.get('layer_z_m'),
                'height_reference': 'ENU_UP' if configuration.get('vertical_definition') else 'legacy_height_definition',
                'reconstruction_dimension': 'three_dimensional' if dimension == 3 else 'layered_2d',
                'model': model_metadata,
                'measurement_supported_fraction': float(reconstruction['measurement_supported_mask'].mean()),
                'model_extrapolated_fraction': float((reconstruction['state'] == FieldState.MODEL_EXTRAPOLATED).mean()),
                'measurement_observation_positions_enu_m': [[row.get('position_enu_m', [*row['position_m'], None]) for row in records] for records in compatible.values()],
                'coincident_measurement_conflicts': position_conflicts,
                'measurement_selection': 'nearest_epoch_per_station_with_cross_calibration_required_for_coincident_devices',
                'support_window_start_ns': str(target_ns-int(configuration['time_tolerance_s']*nanoseconds_per_second())),
                'support_window_end_ns': str(target_ns+int(configuration['time_tolerance_s']*nanoseconds_per_second())),
                'time_ns': str(target_ns), 'frequency_hz': frequency_hz, 'unit': 'dBV/m', 'shape': list(shape),
                'x_min_m': lower_x, 'y_min_m': lower_y, 'grid_size_m': grid_m, 'height_m': configuration['height_m'],
                'supported_fraction': float(reconstruction['valid_mask'].mean()), 'support_observation_ids': support_ids,
                'measurement_positions_m': points[:, :2].tolist(), 'measurement_values_dbv_per_m': values.tolist(),
                'support_time_offsets_s': [[(int(row['time_ns']) - target_ns) / nanoseconds_per_second() for row in records] for records in compatible.values()],
                'data_age_s': max((abs(int(row['time_ns']) - target_ns) / nanoseconds_per_second() for records in compatible.values() for row in records), default=None),
                'quality': int(Quality.ESTIMATED if reconstruction['valid_mask'].any() else Quality.UNSUPPORTED),
                'fixed_color_limits_dbv_per_m': configuration['color_limits_dbv_per_m'], 'estimated': True}
    from .field_spatial_submission import calculate_evaluation_samples
    metadata['evaluation_samples'] = calculate_evaluation_samples(compatible, values, configuration, model)
    if model is not None:
        arrays.update({'model_' + name: array for name, array in model.frozen_arrays().items()})
    return metadata, arrays
