"""Loc接收观测展开、采集位置及校准关联。输入真实接收记录，输出可追溯测点。
工程模式采用显式理想天线假设，质量位保留未校准及时间不确定性。方案第6、8章。
"""
import numpy as np

from ..common import Quality, config_hash
from .configuration import parameters
from .field import validate_calibration_scope, horizontal_position


def expand_dp_receiver(parent: dict) -> dict:
    """DP测向记录中的端口电平绑定该记录的接收机位置，不使用目标坐标。说明书4.1。"""
    return {**parent, 'record_kind': 'ReceiverFieldObservation',
        'observation_id': config_hash([parent['observation_id'], 'receiver']),
        'parent_observation_id': parent['observation_id'],
        'value': parent['received_level_dbuv'], 'unit': 'dBuV',
        'raw_time_ns': parent['time_ns'], 'coordinate_source': 'receiver_at_acquisition',
        'raw_altitude_m': parent.get('altitude_m'), 'raw_altitude_datum': 'UNSPECIFIED_SEA_LEVEL',
        'altitude_datum': 'UNSPECIFIED_SEA_LEVEL', 'altitude_reference_point': 'device_reference',
        'position_enu_m': [None, None, None], 'height_resolution_state': 'unresolved',
        'height_resolution_reason': 'DP接收海拔基准及天线参考点未明确',
        'native_quality': parent.get('quality', 0),
        'field_format_scope': 'validated_dp_record_length_and_receiver_level_layout_angle_identity_not_used',
        'quality': int(parent.get('quality', 0)) & int(Quality.MISSING | Quality.INVALID)
                   | int(Quality.UNCALIBRATED | Quality.TIME_UNCERTAIN)}


def expand_loc_receivers(parent: dict):
    """每个接收设备独立输出dBμV、Hz、UTC ns与WGS84位置，保留原字节证据。"""
    for index, receiver in enumerate(parent.get('receivers', [])):
        yield {
            **receiver, 'record_kind': 'ReceiverFieldObservation',
            'observation_id': config_hash([parent['observation_id'], 'receiver', index]),
            'source_file_id': parent['source_file_id'], 'record_index': parent['record_index'],
            'parent_observation_id': parent['observation_id'], 'receiver_index': index,
            'value': receiver['received_level_dbuv'], 'unit': 'dBuV',
            'raw_time_ns': receiver['time_ns'], 'coordinate_source': 'receiver_at_acquisition',
            'raw_altitude_m': receiver.get('altitude_m'), 'raw_altitude_datum': 'UNSPECIFIED_SEA_LEVEL',
            'altitude_datum': 'UNSPECIFIED_SEA_LEVEL', 'altitude_reference_point': 'device_reference',
            'position_enu_m': [None, None, None], 'height_resolution_state': 'unresolved',
            'height_resolution_reason': '原始设备海拔的垂直基准与天线参考点未明确',
            'geodetic_datum': 'WGS84', 'time_basis': parent['time_basis'],
            'quality': int(Quality.UNCALIBRATED | Quality.TIME_UNCERTAIN),
            'evidence': parent.get('evidence'), 'metadata_evidence': parent.get('metadata_evidence'),
        }


def engineering_calibration(observation: dict) -> dict:
    """理想匹配全向天线有效孔径模型；AF单位dB/m，全部工程参数写入结果。"""
    defaults = parameters()['field']['engineering_defaults']
    gain = 10 ** (defaults['antenna_gain_dbi'] / parameters()['logarithmic_power_factor'])
    wavelength_m = defaults['speed_of_light_m_per_s'] / observation['frequency_hz']
    antenna_factor = np.sqrt(4 * np.pi * defaults['free_space_impedance_ohm'] /
                             (defaults['impedance_ohm'] * gain * wavelength_m ** 2))
    return {
        **defaults, 'antenna_factor_db_per_m': parameters()['logarithmic_field_factor'] * np.log10(antenna_factor),
        'calibration_id': 'engineering-' + config_hash([defaults, observation['frequency_hz']]),
        'frequency_hz': observation['frequency_hz'],
        'source_file_id': 'run_configuration', 'status': 'engineering_assumed',
        'measurement_definition': {'height_m': defaults['antenna_height_m'], 'height_datum': 'AGL_assumed',
                                   'polarization': defaults['polarization'], 'detector': defaults['detector']},
    }


def bind_receiver(observation: dict, calibrations: dict, mode: str) -> tuple[dict, dict]:
    """按站点、频率/带宽、有效期选唯一校准；多个候选拒绝，工程回退需显式选用。"""
    required = ('frequency_hz','bandwidth_hz','value','longitude_deg','latitude_deg')
    if not np.isfinite([observation[key] for key in required]).all() or observation['frequency_hz'] <= 0 or observation['bandwidth_hz'] <= 0:
        raise ValueError('接收观测含非法频率、带宽、电平或坐标')
    matches = []
    for calibration in calibrations.values():
        if str(calibration.get('station_id')) != observation['station_id']:
            continue
        if not all(key in calibration for key in ('frequency_low_hz', 'frequency_high_hz', 'valid_start_ns', 'valid_end_ns')):
            continue
        try:
            definition = calibration.get('measurement_definition', {})
            corrected = {**observation, 'time_ns': str(int(observation['raw_time_ns']) + int(definition.get('clock_offset_ns', 0)))}
            validate_calibration_scope(corrected, calibration)
            matches.append(calibration)
        except ValueError:
            continue
    if len(matches) > 1:
        raise ValueError('多个校准同时适用，请明确设备/频段/有效期')
    if matches:
        calibration = matches[0]
        definition = calibration.get('measurement_definition', {})
        if not definition.get('time_sync_evidence') or 'clock_offset_ns' not in definition:
            raise ValueError('校准缺少测量定义和时间同步依据')
        uncertainty = definition.get('time_uncertainty_s')
        if uncertainty is None or not 0 <= uncertainty <= parameters()['field']['time_tolerance_s']:
            raise ValueError('测量时间误差未提供或超过切片容差')
        basis = 'provided_calibration'
    elif mode == 'engineering':
        calibration = engineering_calibration(observation)
        definition = calibration['measurement_definition']
        basis = 'engineering_assumed'
    else:
        raise ValueError('缺少此接收设备、频率和时间适用的真实校准')
    time_ns = int(observation['raw_time_ns']) + int(definition.get('clock_offset_ns', 0))
    quality = int(observation.get('quality', 0)) & int(Quality.MISSING | Quality.INVALID | Quality.UNSUPPORTED | Quality.IDENTITY_UNCERTAIN)
    if basis == 'engineering_assumed':
        quality |= int(Quality.ESTIMATED | Quality.UNCALIBRATED | Quality.TIME_UNCERTAIN)
    converted = {**observation, **{key: definition.get(key) for key in ('height_m', 'height_datum', 'polarization', 'detector')},
                 'record_kind': 'FieldObservation', 'calibration_id': calibration['calibration_id'],
                 'time_ns': str(time_ns), 'calibration_basis': basis, 'quality': quality,
                 'calibration_evidence': calibration}
    if basis == 'engineering_assumed':
        converted['engineering_height_stratum'] = str(observation.get('raw_altitude_m', 'unknown'))
    from .field_coordinates import attach_height_definition
    return attach_height_definition(converted, calibration), calibration


def prepare_receiver_observations(observations: list[dict], calibrations: dict, mode: str, origin: list[float], options: dict | None = None) -> tuple[list, list]:
    """返回绑定后的场强输入与逐点排除原因；保留原始坐标、时间及校准参数。"""
    prepared, excluded = [], []
    for observation in observations:
        if observation['record_kind'] != 'ReceiverFieldObservation':
            prepared.append(observation)
            continue
        try:
            from .field_assumptions import align_receiver_time, apply_height_assumption
            selected_options = {**(options or {}), 'field_calibration_mode': mode}
            observation = align_receiver_time(observation, selected_options)
            position = horizontal_position(observation, origin)
            if np.linalg.norm(position) > parameters()['field']['maximum_receiver_distance_m']:
                raise ValueError('接收位置超出配置的本地测量区域，请核对设备位置或设置原点')
            converted, calibration = bind_receiver(observation, calibrations, mode)
            if selected_options.get('field_time_alignment') == 'filename_engineering' and converted['calibration_basis'] != 'engineering_assumed':
                raise ValueError('已有真实时钟校准，不能叠加文件名工程时轴；请选择原始时轴与真实校准')
            calibrations[calibration['calibration_id']] = calibration
            prepared.append(apply_height_assumption(converted, selected_options))
        except (ValueError, KeyError, TypeError) as error:
            excluded.append({'observation_id': observation['observation_id'], 'station_id': observation['station_id'],
                             'source_file_id': observation['source_file_id'], 'reason': str(error)})
    return prepared, excluded


def validate_competition_calibration(observation: dict, calibrations: dict) -> dict:
    """比赛场强校准准入。输入已换算观测与校准表，输出有明确来源的provided_calibration观测。

    频率Hz、时间UTC ns、高度m；缺设备/有效期/同步/测量定义则抛ValueError，不用工程值补齐。
    依据：方案第6、8章。此处验证输入依据完整性，不代表认证现场校准精度。
    """
    calibration = calibrations[observation['calibration_id']]
    required = ('station_id', 'frequency_low_hz', 'frequency_high_hz',
                'valid_start_ns', 'valid_end_ns', 'evidence_description')
    if calibration.get('status') != 'valid' or any(calibration.get(key) in (None, '') for key in required):
        raise ValueError('比赛校准需有效状态、设备、频段、有效期和真实来源说明')
    if str(calibration['station_id']) != str(observation['station_id']):
        raise ValueError('比赛校准设备与观测设备不一致')
    definition = calibration.get('measurement_definition', {})
    if not definition.get('time_sync_evidence') or definition.get('clock_offset_ns') is None:
        raise ValueError('比赛场强缺少可追溯的时间同步依据')
    uncertainty_s = definition.get('time_uncertainty_s')
    if uncertainty_s is None or not 0 <= uncertainty_s <= parameters()['field']['time_tolerance_s']:
        raise ValueError('比赛观测时间误差未明确或超过切片容差')
    keys = ('polarization', 'detector')
    if observation.get('height_datum') not in (None, 'ENU_UP'):
        keys += ('height_m', 'height_datum')
    if any(definition.get(key) is None or definition[key] != observation.get(key) for key in keys):
        raise ValueError('比赛校准与观测的高度、极化或检波定义不一致')
    return {**observation, 'calibration_basis': 'provided_calibration', 'calibration_evidence': calibration}


def filter_competition_observations(records: list[dict], calibrations: dict, options: dict) -> tuple[list, list]:
    """返回符合固定比赛定义的已校准观测和排除原因；比较校正UTC时间，不比较原设备时间。方案第6章。"""
    from .configuration import nanoseconds_per_second
    definition_keys = ('polarization', 'detector', 'bandwidth_hz')
    if not options.get('vertical_definition'):
        definition_keys += ('height_m', 'height_datum')
    tolerance_ns = int(options['time_tolerance_s'] * nanoseconds_per_second())
    accepted = []
    excluded = []
    for record in records:
        try:
            if record['frequency_hz'] != options['field_frequency_hz'] or not all(record.get(name) == options[name] for name in definition_keys):
                raise ValueError('测量定义不属于本次比赛固定网格任务')
            if not int(options['start_ns']) - tolerance_ns <= int(record['time_ns']) < int(options['end_ns']) + tolerance_ns:
                raise ValueError('校正后的观测时间不属于本次600秒窗口')
            if options.get('vertical_definition') and record.get('height_resolution_state') != 'resolved':
                raise ValueError('缺少可追溯三维测点高度：' + str(record.get('height_resolution_reason')))
            accepted.append(validate_competition_calibration(record, calibrations))
        except (ValueError, KeyError, TypeError) as error:
            excluded.append({'observation_id': record['observation_id'], 'source_file_id': record['source_file_id'], 'reason': str(error)})
    return accepted, excluded
