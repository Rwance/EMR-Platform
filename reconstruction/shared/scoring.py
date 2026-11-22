"""独立评分器：只读取锁定计算结果及显式参考；不向计算模块传回真值。

缺参考不制造零分/成功；所有参考点进入分母。依据规范2.2.1，stage2_plan第4节。
"""
import numpy as np
from decimal import Decimal
from scipy.optimize import linear_sum_assignment
from ..common import to_ns

from .configuration import rules, parameters, nanoseconds_per_second


def occupancy_score(summaries: list[dict], reference: dict) -> dict:
    """将锁定占用结果与独立参考比较，不向判决器传答案。
    参数：summaries含源/站点口径、分子分母及覆盖；reference指定基准比例与统计口径。
    返回：逐项误差、信用及全部参考数；源级默认要求完整600秒支持，不把短窗口当正式成绩。
    official_score保留None，规范缩放未澄清；quality不是评分概率。
    依据：方案第9章、规范2.2.1。"""
    rows = []
    for actual in reference['records']:
        if not np.isfinite(actual['channel_occupancy_ratio']) or not 0 <= actual['channel_occupancy_ratio'] <= 1:
            raise ValueError('信道参考占用率必须在0至1之间')
        if actual.get('source_id'):
            matched=next((summary for summary in summaries if summary.get('source_id')==actual['source_id']),None)
        else:
            matched = next((summary for summary in summaries if summary.get('station_id') == actual.get('station_id') and summary.get('frequency_low_hz') == actual.get('frequency_low_hz') and summary.get('frequency_high_hz') == actual.get('frequency_high_hz')), None)
        full_window_required = reference.get('metric_basis') == 'full_window' or (actual.get('source_id') and reference.get('metric_basis') != 'observed_support')
        predicted = matched.get('full_window_occupancy_ratio' if full_window_required else 'channel_occupancy_ratio') if matched else None
        if full_window_required and matched and matched.get('window_s') != rules()['occupancy']['scoring_window_s']:
            predicted = None
        decimal_error = abs(Decimal(str(predicted))-Decimal(str(actual['channel_occupancy_ratio']))) if predicted is not None else None
        error=float(decimal_error) if decimal_error is not None else None
        credit = 0
        for threshold, value in zip(rules()['occupancy']['error_limits'], rules()['occupancy']['channel_credits']):
            if decimal_error is not None and decimal_error < Decimal(str(threshold)):
                credit = value
                break
        rows.append({**actual, 'predicted': predicted, 'absolute_error': error, 'credit': credit,
                     'source_mapping_status': 'not_inferred_from_channel' if actual.get('source_id') else 'station_channel_diagnostic'})
    return {'score_status': 'diagnostic_unscaled', 'rows': rows, 'reference_count': len(rows),
            'credit_sum': sum(row['credit'] for row in rows), 'official_score': None,
            'reason': '信道与频段评分缩放未澄清；测站信道不等于未知辐射源得分'}


def combined_occupancy_credit(channel: dict, frequency: dict) -> dict:
    """保留规范原式及两位小数显示；未满足源级/窗口条件时不冒充官方10分。
    依据：方案第9章；字段单位见docs/input_format.md。"""
    frequency_credit = frequency.get('frequency_band_credit')
    source_based = bool(channel['rows']) and all(row.get('source_id') and row.get('predicted') is not None for row in channel['rows'])
    combined = (channel['credit_sum'] + frequency_credit) / rules()['occupancy']['stated_aggregation_divisor'] if source_based and frequency_credit is not None and frequency.get('official_window_supported') else None
    return {'stated_formula_unscaled': combined, 'formula': '(source_channel_credit_sum + frequency_band_M_over_N) / 2',
            'frequency_band_credit_2dp': format(frequency_credit, '.2f') if frequency_credit is not None else None,
            'official_score': None, 'scaling_status': 'pending_official_clarification'}


def field_score(slices: list[dict], reference: dict, load_values) -> dict:
    """读取指定格与时刻的原值评分，不重新插值或挑选最优点。
    参数：slices为锁定网格引用；reference为预先规定的格索引/UTC纳秒/Hz/dBV/m，load_values读取原始分辨率数组。
    返回：全部参考点信用、缺失数、误差及覆盖；5格×10个连续分钟起点才标完整分项。
    缺失计未达，误差统计和全参考覆盖分别报告。
    依据：方案第9章、规范2.2.1。"""
    from .field_evaluation import matching_field_slice, field_score_eligibility, field_prediction
    rows = []
    for actual in reference['records']:
        actual = {**actual, 'time_ns': str(to_ns(actual['time_ns']))}
        if reference.get('grid_definition', {}).get('vertical_definition'):
            if not actual.get('cell_id') or actual.get('height_reference') != 'ENU_UP' or actual.get('value_method') not in ('cell_center', 'specified_point'):
                raise ValueError('空间场强基准缺少评分格ID、ENU高度基准或取值方式')
            if any(actual.get(key) is None for key in ('x_m', 'y_m', 'z_m')) or not np.isfinite([actual['x_m'], actual['y_m'], actual['z_m']]).all():
                raise ValueError('空间场强基准缺少有限XYZ米坐标')
        if type(actual.get('grid_i')) is not int or type(actual.get('grid_j')) is not int or not np.isfinite(actual['reference_value_dbv_per_m']):
            raise ValueError('场强参考格索引或场强值无效')
        item,missing_reason = matching_field_slice(slices,actual,reference)
        predicted = None
        if item is not None:
            predicted, missing_reason = field_prediction(item, actual, load_values)
        error = abs(predicted - actual['reference_value_dbv_per_m']) if predicted is not None else None
        credit = 0
        for threshold, value in zip(rules()['field']['scoring_error_limits_db'], rules()['field']['scoring_credits']):
            if error is not None and error <= threshold:
                credit = value
                break
        rows.append({**actual, 'predicted_dbv_per_m': predicted, 'absolute_error_db': error, 'credit': credit, 'missing_reason':missing_reason if predicted is None else None})
    complete = complete_field_reference(rows)
    errors = [row['absolute_error_db'] for row in rows if row['absolute_error_db'] is not None]
    eligible,status = field_score_eligibility(slices,reference,complete)
    return {'score_status': status, 'rows': rows,
            'reference_source_description': reference.get('reference_source_description'),
            'reference_grid_definition': reference.get('grid_definition'),
            'official_score':sum(row['credit'] for row in rows) if eligible else None,
            'reference_count': len(rows), 'missing_count': sum(row['predicted_dbv_per_m'] is None for row in rows),
            'credit_sum': sum(row['credit'] for row in rows), 'mae_db': float(np.mean(errors)) if errors else None,
            'rmse_db': float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
            'valid_reference_coverage': len(errors) / len(rows) if rows else None,
            'error_quantiles_db': {str(quantile): float(np.quantile(errors, quantile)) for quantile in parameters()['error_quantiles']} if errors else {},
            'within_6db_fraction_all': sum(row['absolute_error_db'] is not None and row['absolute_error_db'] <= rules()['field']['scoring_error_limits_db'][1] for row in rows) / len(rows) if rows else None,
            'within_3db_fraction_all': sum(row['absolute_error_db'] is not None and row['absolute_error_db'] <= rules()['field']['scoring_error_limits_db'][0] for row in rows) / len(rows) if rows else None}


def complete_field_reference(rows: list[dict]) -> bool:
    """检查5格×10个连续分钟起点，重复点或错时刻不能冒充完整50点。
    依据：方案第9章；字段单位见docs/input_format.md。"""
    rule = rules()['field']
    cells = {(row['grid_j'], row['grid_i'], row.get('z_m'), row.get('cell_id')) for row in rows}
    times = sorted({int(row['time_ns']) for row in rows})
    frequencies = {row['frequency_hz'] for row in rows}
    step_ns = rule['scoring_minute_step_s'] * nanoseconds_per_second()
    if len(cells) != rule['scoring_cell_count'] or len(times) != rule['scoring_minute_count'] or len(frequencies) != 1:
        return False
    if any(later - earlier != step_ns for earlier, later in zip(times, times[1:])):
        return False
    keys = {(row['grid_j'], row['grid_i'], row.get('z_m'), row.get('cell_id'), int(row['time_ns'])) for row in rows}
    return len(rows) == len(keys) == len(cells) * len(times)


def point_at_time(points: list[dict], time_ns: int, interpolation_gap_s: float | None):
    """仅同一segment内短间隔插值；默认未确认政策时只使用原始时间戳。
    依据：方案第9章；字段单位见docs/input_format.md。"""
    ordered = sorted(points, key=lambda point: int(point['time_ns']))
    exact = next((point for point in ordered if int(point['time_ns']) == time_ns), None)
    if exact:
        return np.asarray(exact['position_m'])
    if interpolation_gap_s is None:
        return None
    for earlier, later in zip(ordered, ordered[1:]):
        earlier_ns, later_ns = int(earlier['time_ns']), int(later['time_ns'])
        if earlier['segment_id'] != later['segment_id']:
            continue
        if earlier_ns < time_ns < later_ns and (later_ns - earlier_ns) / nanoseconds_per_second() <= interpolation_gap_s:
            fraction = (time_ns - earlier_ns) / (later_ns - earlier_ns)
            return np.asarray(earlier['position_m']) * (1 - fraction) + np.asarray(later['position_m']) * fraction
    return None


def trajectory_credit(distance_m: float | None) -> float:
    """100m以内1分、100至200m线性、缺失0；阈值来自rules.yaml。
    依据：方案第9章；字段单位见docs/input_format.md。"""
    if distance_m is None or not np.isfinite(distance_m):
        return 0
    full_m = rules()['trajectory']['full_credit_distance_m']
    zero_m = rules()['trajectory']['zero_credit_distance_m']
    if distance_m <= full_m:
        return 1
    return max(0, (zero_m - distance_m) / (zero_m - full_m))


def trajectory_score(points: list[dict], reference: dict, options: dict) -> dict:
    """按整轨一对一匹配和真实参考时间戳计算分项，全部参考点进入分母。
    参数：points为锁定m轨迹及分段；reference含仅用于评估的source_id、UTC纳秒和位置；options限定显式插值政策。
    返回：逐点距离m、信用、缺失/覆盖及原始总信用；名义未对齐时间不参与精度证明。
    依据：方案第9章、规范2.2.1。"""
    tracks = sorted({point['track_id'] for point in points})
    sources = sorted({point['source_id'] for point in reference['records']})
    gap_s = options.get('scoring_interpolation_maximum_gap_s')
    by_track = {track:[point for point in points if point['track_id'] == track and not point.get('relative_time_only')] for track in tracks}
    cost = np.empty((len(sources), len(tracks)))
    for source_index, source in enumerate(sources):
        actual_points = [point for point in reference['records'] if point['source_id'] == source]
        for track_index, track in enumerate(tracks):
            distances = []
            for actual in actual_points:
                position = point_at_time(by_track[track], int(actual['time_ns']), gap_s)
                distances.append(float(np.linalg.norm(position - [actual['x_m'], actual['y_m']])) if position is not None else rules()['trajectory']['zero_credit_distance_m'])
            cost[source_index, track_index] = np.mean(distances)
    matched = {sources[row]:tracks[column] for row, column in zip(*linear_sum_assignment(cost))} if sources and tracks else {}
    rows = []
    for actual in reference['records']:
        track = matched.get(actual['source_id'])
        predicted = point_at_time(by_track.get(track, []), int(actual['time_ns']), gap_s)
        distance_m = float(np.linalg.norm(predicted - [actual['x_m'], actual['y_m']])) if predicted is not None else None
        rows.append({**actual, 'matched_track_id': track, 'distance_m': distance_m, 'credit': trajectory_credit(distance_m)})
    per_source = [{'source_id':source, 'denominator':sum(row['source_id'] == source for row in rows),
                   'score':np.mean([row['credit'] for row in rows if row['source_id'] == source]),
                   'score_2dp': format(np.mean([row['credit'] for row in rows if row['source_id'] == source]), '.2f')} for source in sources]
    distances = [row['distance_m'] for row in rows if row['distance_m'] is not None]
    return {'score_status':'reference_evaluated_policy_unconfirmed', 'rows':rows, 'per_source':per_source,
            'credit_sum':float(sum(item['score'] for item in per_source)), 'matching':'whole_track_one_to_one',
            'missing_assignment_cost_m':rules()['trajectory']['zero_credit_distance_m'],
            'reference_count': len(rows), 'missing_count': len(rows) - len(distances),
            'time_coverage_ratio': len(distances) / len(rows) if rows else None,
            'distance_quantiles_m': {str(quantile): float(np.quantile(distances, quantile)) for quantile in parameters()['error_quantiles']} if distances else {},
            'official_track_count_supported': len(sources) <= rules()['trajectory']['maximum_score_tracks'],
            'interpolation_maximum_gap_s':gap_s, 'official_total_score':None}
