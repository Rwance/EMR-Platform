"""同位置场强观测选择。输入已校准同条件观测，输出独立测点及冲突，不执行空间插值。

方案第6章：先按设备去重；跨设备只有交叉校准及不确定度依据充分时才合并。
"""
from collections import defaultdict
import numpy as np
from .configuration import nanoseconds_per_second
from .configuration import parameters


def select_position_observations(candidates: list[dict], target_ns: int) -> tuple[list[dict], float | None, str | None]:
    """选最接近UTC目标时刻的设备观测；返回原始证据、dBV/m估值和不兼容原因。

    同设备并列观测采用电平中位数；跨设备按已声明dB标准不确定度的逆方差加权。
    不把多个重合设备算成多个空间支撑点，不用时间平均替代分钟起点瞬时值。
    """
    by_station = defaultdict(list)
    for row in candidates:
        by_station[str(row.get('station_id', row['source_file_id']))].append(row)
    selected = []
    station_values = []
    profiles = []
    for records in by_station.values():
        # 并列距离时优先较早epoch，禁止将同一移动站的前后位置作为同时测站
        selected_epoch = min({int(row['time_ns']) for row in records}, key=lambda epoch: (abs(epoch-target_ns), epoch))
        nearest = {row['observation_id']: row for row in records if int(row['time_ns']) == selected_epoch}
        selected.extend(nearest.values())
        levels = [row['field_dbv_per_m'] for row in nearest.values()]
        if max(levels) - min(levels) > parameters()['field']['same_station_conflict_limit_db']:
            return selected, None, '同设备最近时刻电平冲突超过配置门限，未取平均'
        station_values.append(float(np.median([row['field_dbv_per_m'] for row in nearest.values()])))
        profiles.append(next(iter(nearest.values())).get('calibration_evidence', {}))
    if len(station_values) == 1:
        return selected, station_values[0], None
    groups = {profile.get('cross_calibration_group') for profile in profiles}
    uncertainties = [profile.get('measurement_standard_uncertainty_db') for profile in profiles]
    if len(groups) != 1 or None in groups or '' in groups:
        return selected, None, '同位置多设备缺少共同交叉校准依据，未取平均'
    if any(value is None or not np.isfinite(value) or value <= 0 for value in uncertainties):
        return selected, None, '同位置多设备缺少有效dB标准不确定度，未取平均'
    weights = 1 / np.square(uncertainties)
    value = float(np.dot(weights, station_values) / weights.sum())
    return selected, value, None


def prepare_measurement_points(observations: list[dict], target_ns: int, frequency_hz: float, configuration: dict) -> tuple[dict, np.ndarray, list[dict]]:
    """按完整测量定义和时间容差准备独立位置；输出位置组、同序dBV/m值及冲突证据。方案第6章。"""
    candidates_by_position = defaultdict(list)
    candidates_by_station = defaultdict(list)
    conflicts = []
    dimension = configuration.get('gp', parameters()['field']['gp'])['distance_dimensions']
    tolerance_ns = int(configuration['time_tolerance_s'] * nanoseconds_per_second())
    for observation in observations:
        offset_ns = int(observation['time_ns']) - target_ns
        time_valid = abs(offset_ns) <= tolerance_ns
        if configuration.get('temporal_basis') == 'engineering_window_quasi_static':
            time_valid = -tolerance_ns <= offset_ns < tolerance_ns
        if not time_valid or observation['frequency_hz'] != frequency_hz:
            continue
        fields = ('polarization', 'detector', 'bandwidth_hz')
        if configuration.get('engineering_height_stratum') is not None:
            fields += ('engineering_height_stratum',)
        if not configuration.get('vertical_definition'):
            fields += ('height_datum',)
        definition_matches = all(observation.get(key) == configuration.get(key) for key in fields)
        height_m = observation.get('height_m')
        if configuration.get('vertical_definition'):
            height_m = observation.get('position_enu_m', [None, None, None])[2]
        three_dimensional = dimension == 3
        if not definition_matches or height_m is None or (not three_dimensional and abs(height_m - configuration['height_m']) > configuration['height_tolerance_m']):
            continue
        candidates_by_station[str(observation.get('station_id', observation['source_file_id']))].append(observation)
    # 说明书4.4：先按设备选最近时刻，避免移动站在一个瞬时切片中变成多个独立接收站
    for records in candidates_by_station.values():
        selected_epoch = min({int(row['time_ns']) for row in records}, key=lambda epoch: (abs(epoch-target_ns), epoch))
        epoch_records = [row for row in records if int(row['time_ns']) == selected_epoch]
        positions = {tuple(row['position_enu_m'] if dimension == 3 else row['position_m']) for row in epoch_records}
        if len(positions) != 1:
            conflicts.append({'station_id': epoch_records[0].get('station_id'),
                              'reason': '同设备同一时刻存在冲突位置，整组不参与空间支撑',
                              'observation_ids': [row['observation_id'] for row in epoch_records]})
            continue
        fingerprints = {}
        for observation in records:
            if int(observation['time_ns']) != selected_epoch:
                continue
            position = observation['position_enu_m'] if dimension == 3 else observation['position_m']
            fingerprint = (str(observation.get('station_id', observation['source_file_id'])), int(observation['time_ns']), tuple(position), observation['frequency_hz'], observation['bandwidth_hz'], observation['field_dbv_per_m'])
            if fingerprint in fingerprints:
                fingerprints[fingerprint].setdefault('duplicate_observation_ids', []).append(observation['observation_id'])
                continue
            selected = dict(observation)
            fingerprints[fingerprint] = selected
            candidates_by_position[tuple(position)].append(selected)
    accepted = {}
    values = []
    for position, candidates in candidates_by_position.items():
        selected, value, reason = select_position_observations(candidates, target_ns)
        if reason:
            conflicts.append({'position_m': list(position), 'reason': reason,
                'observation_ids': [row['observation_id'] for row in selected],
                'measurement_values_dbv_per_m': [row['field_dbv_per_m'] for row in selected]})
        else:
            accepted[position] = selected
            values.append(value)
    return accepted, np.asarray(values, float), conflicts
