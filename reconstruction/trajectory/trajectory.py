"""已有定位/测向→候选定位→门控指派→条件滤波→航迹分段。

输入ENU米与UTC纳秒，输出原始证据、候选身份和分段；不读取RTK真值、不预测未来。
依据方案第7章、规范2.2.1(3)。
"""
from itertools import combinations, groupby

import numpy as np
from scipy.optimize import least_squares, linear_sum_assignment

from ..common import Quality, config_hash
from .configuration import parameters, nanoseconds_per_second
from .field import horizontal_position


def wrapped_angle(angle_rad):
    """角差归一至[-π,π)，弧度；π是数学常量而非可调规则。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    return (np.asarray(angle_rad) + np.pi) % (2 * np.pi) - np.pi


def solve_bearings(observations: list[dict], options: dict) -> dict:
    """从测站平面位置和方位角稳健求二维交汇，不推定源身份或高度。
    参数：observations含position_m、station_id、正北0顺时针azimuth_deg；options含m边界及工程几何门限。
    返回：valid、位置m、角残差度、条件数或拒绝原因。无可信误差模型时协方差为None。
    默认角标准差仅作求解权重，不作为已验证定位误差依据。
    依据：方案第7章。"""
    configuration = {**parameters()['trajectory'], **options}
    positions = np.asarray([row['position_m'] for row in observations])
    angles = np.radians([row['azimuth_deg'] for row in observations])
    if len({row['station_id'] for row in observations}) < 2:
        return {'valid': False, 'reason': 'single_station_direction_only'}
    normals = np.column_stack((np.cos(angles), -np.sin(angles)))
    condition_number = float(np.linalg.cond(normals.T @ normals))
    if condition_number > configuration['condition_number_limit']:
        return {'valid': False, 'reason': 'near_parallel', 'condition_number': condition_number}
    initial = np.linalg.lstsq(normals, (normals * positions).sum(axis=1), rcond=None)[0]
    lower_x, lower_y, upper_x, upper_y = options['bounds_m']
    if not (lower_x <= initial[0] <= upper_x and lower_y <= initial[1] <= upper_y):
        return {'valid': False, 'reason': 'intersection_outside_bounds'}
    sigma = np.radians([row.get('angle_error_std_deg', configuration['angle_error_default_deg']) for row in observations])
    if not np.isfinite(sigma).all() or np.any(sigma<=0):
        return {'valid':False,'reason':'invalid_angle_noise_model'}
    def residual(position):
        """返回角度差/提供标准差的无量纲残差，用于稳健二维交汇。
        依据：方案第7章；字段单位见docs/input_format.md。"""
        return wrapped_angle(np.arctan2(position[0] - positions[:, 0], position[1] - positions[:, 1]) - angles) / sigma
    seeds = [initial, np.array([(lower_x + upper_x) / 2, (lower_y + upper_y) / 2])]
    solutions = [least_squares(residual, seed, bounds=([lower_x, lower_y], [upper_x, upper_y]), loss='soft_l1') for seed in seeds]
    solution = min(solutions, key=lambda item: np.sum(residual(item.x)**2))
    angular_errors = np.degrees(wrapped_angle(np.arctan2(solution.x[0] - positions[:, 0], solution.x[1] - positions[:, 1]) - angles))
    if not solution.success or np.max(np.abs(angular_errors)) > configuration['angular_residual_limit_deg']:
        return {'valid': False, 'reason': 'bearing_residual_exceeded', 'angular_residual_deg': angular_errors.tolist()}
    directions = np.column_stack((np.sin(angles), np.cos(angles)))
    if np.any(((solution.x - positions) * directions).sum(axis=1) <= 0):
        return {'valid': False, 'reason': 'backward_intersection'}
    if np.linalg.norm(solutions[0].x - solutions[1].x) > configuration['initialization_difference_limit_m']:
        return {'valid': False, 'reason': 'initialization_sensitive'}
    if np.min(np.r_[solution.x - [lower_x, lower_y], [upper_x, upper_y] - solution.x]) <= configuration['boundary_tolerance_m']:
        return {'valid': False, 'reason': 'boundary_uncertain'}
    return {'valid': True, 'position_m': solution.x.tolist(), 'angular_residual_deg': angular_errors.tolist(),
            'condition_number': condition_number, 'position_covariance_m2': None, 'uncertainty_basis': 'no_validated_error_model'}


def bearing_fixes(observations: list[dict], options: dict) -> tuple[list, list]:
    """限量组合求解同频近同时候选，歧义保留，不将同频作为源身份。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    configuration = {**parameters()['trajectory'], **options}
    groups = {}
    fixes, issues = [], []
    for observation in sorted(observations, key=lambda row: int(row['time_ns'])):
        if observation.get('angle_frame') != 'north_clockwise':
            issues.append({'observation_id': observation['observation_id'], 'reason': 'azimuth_reference_not_normalized'})
            continue
        frequency_hz = observation['frequency_hz']
        anchors = [key for key in groups if key[1] == frequency_hz and 0 <= int(observation['time_ns']) - key[0] <= configuration['bearing_time_tolerance_s'] * nanoseconds_per_second()]
        key = max(anchors) if anchors else (int(observation['time_ns']), frequency_hz)
        groups.setdefault(key, []).append(observation)
    for (time_ns, frequency_hz), group in groups.items():
        if len({record['station_id'] for record in group}) < 2:
            issues.extend(direction_only(record) for record in group)
            continue
        accepted = []
        for attempt, pair in enumerate(combinations(group, 2)):
            if attempt >= configuration['maximum_combinations']:
                issues.append({'time_ns': str(time_ns), 'reason': 'candidate_combinations_truncated'})
                break
            solution = solve_bearings(list(pair), options)
            if solution['valid']:
                selected={record['station_id']:record for record in pair}
                for station_id in {record['station_id'] for record in group}-set(selected):
                    selected[station_id] = min((record for record in group if record['station_id'] == station_id),
                                               key=lambda record: bearing_angular_error(record, solution['position_m']))
                pair=list(selected.values())
                solution=solve_bearings(pair,options)
            if not solution['valid']:
                issues.append({'time_ns': str(time_ns), **solution})
                continue
            evidence_ids = [row['observation_id'] for row in pair]
            if any(np.linalg.norm(np.asarray(item['position_m']) - solution['position_m']) < configuration['boundary_tolerance_m'] for item in accepted):
                continue
            accepted.append({**solution, 'record_kind': 'LocationFix', 'observation_id': config_hash(evidence_ids),
                             'time_ns': str(time_ns), 'frequency_hz': frequency_hz, 'source_id': None,
                             'evidence_ids': evidence_ids, 'quality': int(Quality.IDENTITY_UNCERTAIN), 'association_scope': 'canonical_bearing_group'})
        for fix in accepted:
            fix['ambiguous'] = any(other is not fix and set(other['evidence_ids']) & set(fix['evidence_ids']) for other in accepted)
        fixes.extend(accepted)
    return fixes, issues


def direction_only(observation: dict) -> dict:
    """单站仅返回测向射线原点m/单位向量，不赋予距离或伪造定位点。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    angle_rad = np.radians(observation['azimuth_deg'])
    return {'reason': 'single_station_direction_only', 'observation_id': observation['observation_id'],
            'time_ns': observation['time_ns'], 'frequency_hz': observation['frequency_hz'],
            'direction_origin_m': observation['position_m'], 'direction_east_north': [float(np.sin(angle_rad)), float(np.cos(angle_rad))]}


def validate_covariance(covariance) -> np.ndarray:
    """检查测量协方差m²有限、对称和正定；无依据的协方差不由本函数生成。"""
    matrix = np.asarray(covariance, float)
    if matrix.shape != (2, 2) or not np.isfinite(matrix).all() or not np.allclose(matrix, matrix.T) or np.min(np.linalg.eigvalsh(matrix)) <= 0:
        raise ValueError('定位协方差不是有限、对称、正定二维矩阵')
    return matrix


def prepare_fixes(observations: list[dict], origin: list[float], options: dict) -> tuple[list, list]:
    """单位/质量/来源过滤后产生定位输入；设备名义时间仅同文件相对历史，不用于官方对齐。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    fixes, bearings, issues = [], [], []
    for observation in observations:
        try:
            kind = observation.get('record_kind')
            if kind not in ('LocationFix', 'LocationFixCandidate', 'BearingObservation'):
                continue
            if observation.get('time_ns') is None or observation.get('frequency_hz') is None or not np.isfinite(observation['frequency_hz']) or observation['frequency_hz'] <= 0:
                raise ValueError('定位/测向记录缺少有效UTC纳秒时间或正频率Hz')
            if kind == 'BearingObservation' and (observation.get('azimuth_deg') is None or not np.isfinite(observation['azimuth_deg'])):
                raise ValueError('测向记录缺少有限方位角度')
            if kind == 'BearingObservation' and not observation.get('station_id'):
                raise ValueError('测向记录缺少测站标识')
            invalid = int(Quality.MISSING | Quality.INVALID | Quality.UNSUPPORTED)
            if observation.get('quality', 0) & invalid:
                raise ValueError('定位/测向质量不合格')
            relative_only = observation.get('time_basis') == 'device_epoch_milliseconds_nominal'
            if observation.get('quality', 0) & Quality.TIME_UNCERTAIN and not relative_only:
                raise ValueError('缺少可解释的时间基准')
            position = horizontal_position(observation, origin)
            if observation.get('position_covariance_m2') is not None:
                validate_covariance(observation['position_covariance_m2'])
            prepared = {**observation, 'position_m': position, 'relative_time_only': relative_only,
                        'association_scope': observation['source_file_id'] if relative_only else 'canonical_utc',
                        'evidence_ids': [observation['observation_id']]}
            if prepared.get('external_source_id') and (prepared.get('identity_basis') not in ('trusted_external', 'explicit_user_mapping') or prepared.get('quality', 0) & int(Quality.IDENTITY_UNCERTAIN)):
                prepared.pop('external_source_id')
                issues.append({'observation_id': observation['observation_id'], 'reason': '外部源编号缺少身份依据，仅保留候选'})
            if kind == 'BearingObservation':
                bearings.append(prepared)
            else:
                fixes.append(prepared)
        except (ValueError, KeyError, TypeError) as error:
            issues.append({'observation_id': observation['observation_id'], 'reason': str(error)})
    computed, bearing_issues = bearing_fixes(bearings, options)
    return fixes + computed, issues + bearing_issues


def constant_velocity_matrices(elapsed_s: float, acceleration_std_m_per_s2: float) -> tuple[np.ndarray, np.ndarray]:
    """二维[x,y,vx,vy]离散F/Q；秒与m/s²输入，Q保留相应状态量纲。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    transition = np.eye(4)
    transition[:2, 2:] = np.eye(2) * elapsed_s
    acceleration_map = np.vstack((np.eye(2) * elapsed_s**2 / 2, np.eye(2) * elapsed_s))
    return transition, acceleration_map @ acceleration_map.T * acceleration_std_m_per_s2**2


def update_filter(track: dict, fix: dict, elapsed_s: float, configuration: dict) -> tuple[list, str]:
    """只在提供有依据的二维测量协方差时调用FilterPy恒速滤波。
    参数：track为[x,y,vx,vy]历史状态；fix含m位置与m²协方差；elapsed_s为实际秒差，configuration含运动噪声。
    返回：平面位置m及滤波状态说明。无R时返回原始位置，不伪造误差半径。
    依据：方案第7章。"""
    covariance = fix.get('position_covariance_m2')
    if covariance is None or not fix.get('uncertainty_basis') or fix['uncertainty_basis'] == 'no_validated_error_model':
        return fix['position_m'], 'disabled_no_validated_covariance'
    from filterpy.kalman import KalmanFilter
    measurement_covariance = validate_covariance(covariance)
    kalman = track.get('kalman')
    if kalman is None:
        kalman = KalmanFilter(dim_x=4, dim_z=2)
        kalman.x = np.r_[track['position_m'], track['velocity_m_per_s']]
        kalman.P = np.diag([configuration['position_margin_m']**2]*2 + [configuration['initial_velocity_variance']]*2)
        kalman.H = np.column_stack((np.eye(2), np.zeros((2, 2))))
        track['kalman'] = kalman
    kalman.F, kalman.Q = constant_velocity_matrices(elapsed_s, configuration['acceleration_std_m_per_s2'])
    kalman.R = measurement_covariance
    kalman.predict()
    kalman.update(np.asarray(fix['position_m']))
    return kalman.x[:2].tolist(), 'filtered_with_provided_covariance'


def assignment_cost(track: dict, fix: dict, time_ns: int, configuration: dict) -> float | None:
    """时间/频率/范围及身份门控；输出无量纲代价或不匹配，不读取真值。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    elapsed_s = (time_ns - track['time_ns']) / nanoseconds_per_second()
    if elapsed_s <= 0 or elapsed_s > configuration['maximum_gap_s'] or track['association_scope'] != fix.get('association_scope'):
        return None
    if track.get('source_id') and fix.get('external_source_id') and track['source_id'] != fix['external_source_id']:
        return None
    if track['frequency_hz'] != fix['frequency_hz'] and not (track.get('source_id') and track['source_id'] == fix.get('external_source_id')):
        return None
    predicted = np.asarray(track['position_m']) + np.asarray(track['velocity_m_per_s']) * elapsed_s
    distance_m = float(np.linalg.norm(predicted - fix['position_m']))
    gate_m = configuration['speed_limit_m_per_s'] * elapsed_s + configuration['position_margin_m']
    covariance=fix.get('position_covariance_m2')
    previous_covariance=track.get('position_covariance_m2')
    if covariance is not None and previous_covariance is not None and fix.get('uncertainty_basis'):
        kalman = track.get('kalman')
        if kalman is not None:
            transition, process_noise = constant_velocity_matrices(elapsed_s, configuration['acceleration_std_m_per_s2'])
            predicted_covariance = transition @ kalman.P @ transition.T + process_noise
            innovation_covariance = kalman.H @ predicted_covariance @ kalman.H.T + np.asarray(covariance, float)
        else:
            innovation_covariance=np.asarray(covariance,float)+np.asarray(previous_covariance,float)
        if innovation_covariance.shape!=(2,2) or np.min(np.linalg.eigvalsh(innovation_covariance))<=0:
            return None
        displacement=predicted-np.asarray(fix['position_m'])
        squared_distance=float(displacement@np.linalg.solve(innovation_covariance,displacement))
        if squared_distance>configuration['mahalanobis_squared_limit'] or distance_m>gate_m:
            return None
        return squared_distance/configuration['mahalanobis_squared_limit']
    return (distance_m / gate_m)**2 if distance_m <= gate_m else None


def append_track_point(track: dict, fix: dict, configuration: dict) -> dict:
    """更新航迹状态并返回带来源点；质量保留身份/设备时间不确定性。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    elapsed_s = (int(fix['time_ns']) - track['time_ns']) / nanoseconds_per_second()
    if not track['source_id'] and fix.get('external_source_id'):
        track['source_id'] = fix['external_source_id']
        track['segment']['source_id'] = fix['external_source_id']
    position, filter_state = update_filter(track, fix, elapsed_s, configuration)
    if elapsed_s > 0:
        track['velocity_m_per_s'] = track['kalman'].x[2:].tolist() if filter_state == 'filtered_with_provided_covariance' else ((np.asarray(position) - track['position_m']) / elapsed_s).tolist()
    track.update(position_m=position, time_ns=int(fix['time_ns']), hits=track['hits'] + 1)
    track['position_covariance_m2']=fix.get('position_covariance_m2')
    return {'record_id': config_hash([track['track_id'], fix['observation_id']]), 'record_kind': 'TrackPoint',
            'track_id': track['track_id'], 'segment_id': track['segment_id'], 'source_id': track['source_id'],
            'location_fix_id': fix['observation_id'],
            'time_ns': fix['time_ns'], 'position_m': position, 'raw_position_m': fix['position_m'],
            'filter_state': filter_state, 'fix_identity_state': 'external_confirmed' if fix.get('external_source_id') else 'candidate',
            'continuity_confirmed': track['hits'] >= configuration['confirmation_hits'], 'evidence_ids': fix['evidence_ids'],
            'quality': int(fix.get('quality', 0) | (Quality.VALID if fix.get('external_source_id') else Quality.IDENTITY_UNCERTAIN)),
            'relative_time_only': fix.get('relative_time_only', False)}


def track_fixes(fixes: list[dict], options: dict, check_control=None) -> dict:
    """对定位点执行有界门控指派，输出原始/条件滤波轨迹及独立分段。
    参数：fixes含UTC纳秒、ENU米、Hz及证据；options为运动约束配置；check_control为中断检查回调。
    返回：tracks、segments、points、conflicts及fixes；身份候选保留IDENTITY_UNCERTAIN。
    长断档结束段，明确同一外部源重现也重新初始化段内状态，不插补长空档。
    依据：方案第7章。"""
    configuration = {**parameters()['trajectory'], **options}
    tracks, segments, points, conflicts, unfinished = [], [], [], [], []
    for time_ns, records in groupby(sorted(fixes, key=lambda row: int(row['time_ns'])), key=lambda row: int(row['time_ns'])):
        if check_control is not None:
            check_control()
        measurements = list(records)
        active = [track for track in unfinished if 0 < (time_ns - track['time_ns']) / nanoseconds_per_second() <= configuration['maximum_gap_s']]
        if len(active)>configuration['maximum_active_tracks'] or len(measurements)>configuration['maximum_fixes_per_timestamp']:
            raise ValueError('同一时刻轨迹指派规模超过配置上限，拒绝分配无界代价矩阵')
        costs = np.full((len(active), len(measurements) + len(active)), configuration['unmatched_assignment_cost'])
        for track_index, track in enumerate(active):
            for fix_index, fix in enumerate(measurements):
                cost = assignment_cost(track, fix, time_ns, configuration)
                if cost is not None:
                    costs[track_index, fix_index] = cost
        used = set()
        for track_index, fix_index in zip(*linear_sum_assignment(costs)):
            if fix_index >= len(measurements) or costs[track_index, fix_index] >= configuration['unmatched_assignment_cost']:
                continue
            alternatives = np.r_[np.delete(costs[track_index, :len(measurements)], fix_index), np.delete(costs[:, fix_index], track_index)]
            if measurements[fix_index].get('ambiguous') or (len(alternatives) and alternatives.min() - costs[track_index, fix_index] < configuration['ambiguity_margin']):
                conflicts.append({'time_ns': str(time_ns), 'reason': 'identity_ambiguous', 'fix_id': measurements[fix_index]['observation_id']})
                continue
            track = active[track_index]
            points.append(append_track_point(track, measurements[fix_index], configuration))
            track['segment']['end_ns'] = str(time_ns)
            used.add(fix_index)
        for fix_index, fix in enumerate(measurements):
            if fix_index in used:
                continue
            track, segment = initialize_track(fix, time_ns, tracks, configuration)
            tracks.append(track)
            unfinished.append(track)
            segments.append(segment)
            points.append(append_track_point(track, fix, configuration))
        for track in unfinished:
            if (time_ns - track['time_ns']) / nanoseconds_per_second() > configuration['maximum_gap_s']:
                track['segment']['end_reason'] = 'long_gap'
        unfinished=[track for track in unfinished if track['segment']['end_reason']!='long_gap']
    return {'tracks': [{key:track[key] for key in ('track_id','source_id','frequency_hz')} for track in {track['track_id']: track for track in tracks}.values()],
            'segments': segments, 'points': points, 'conflicts': conflicts, 'fixes': fixes}


def bearing_angular_error(observation: dict, position_m: list[float]) -> float:
    """计算候选位置对应的绝对角残差，弧度；不承担同源确认。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    displacement = np.asarray(position_m) - observation['position_m']
    predicted_rad = np.arctan2(displacement[0], displacement[1])
    return abs(float(wrapped_angle(predicted_rad - np.radians(observation['azimuth_deg']))))


def initialize_track(fix: dict, time_ns: int, previous_tracks: list[dict], configuration: dict) -> tuple[dict, dict]:
    """建立独立滤波段；只有明确同一外部源才能跨长断档沿用track_id，段间不连线。
    依据：方案第7章；字段单位见docs/input_format.md。"""
    identifier = config_hash(['track', fix['observation_id']])
    if fix.get('external_source_id'):
        expired = [track for track in previous_tracks if track['source_id'] == fix['external_source_id']
                   and (time_ns-track['time_ns']) / nanoseconds_per_second() > configuration['maximum_gap_s']]
        if expired:
            identifier = max(expired, key=lambda track: track['time_ns'])['track_id']
    segment = {'segment_id': config_hash(['segment', identifier, fix['observation_id']]), 'track_id': identifier,
               'start_ns': str(time_ns), 'end_ns': str(time_ns), 'end_reason': 'end_of_observations', 'source_id': fix.get('external_source_id')}
    track = {'track_id': identifier, 'segment_id': segment['segment_id'], 'segment': segment, 'position_m': fix['position_m'],
             'time_ns': time_ns, 'velocity_m_per_s': [0, 0], 'source_id': fix.get('external_source_id'),
             'frequency_hz': fix['frequency_hz'], 'association_scope': fix.get('association_scope'), 'hits': 0}
    return track, segment
