"""可信源—信道定义到600秒源级占用。身份来自显式输入，基准结果只由评分器读取。
区间重叠求并集，身份冲突保留未知；同频本身不证明同源。规范2.2.1（1）。
"""
from collections import defaultdict
import math
from ..common import config_hash, Quality
from ..workbench.contracts import OccupancyState
from .configuration import parameters, nanoseconds_per_second
from .occupancy import interval_summary
from .storage import record_rows, save_records

def validate_assignments(records: list[dict]) -> None:
    """校验源、测站、Hz及UTC ns定义和身份依据，拒绝无证据的同频归源。"""
    if len(records) > parameters()['maximum_channels']:
        raise ValueError('源—信道定义超过单任务资源上限')
    for row in records:
        required = ('source_id', 'station_id', 'frequency_low_hz', 'frequency_high_hz', 'start_ns', 'end_ns', 'identity_evidence')
        if any((row.get(name) in (None, '') for name in required)):
            raise ValueError('源—信道定义缺少标识、范围或身份依据')
        if row.get('identity_basis') not in ('trusted_external', 'explicit_user_mapping'):
            raise ValueError('源—信道定义需要可信外部标识或有依据的显式映射')
        if not all((math.isfinite(row[name]) for name in ('frequency_low_hz', 'frequency_high_hz'))):
            raise ValueError('源—信道频率必须为有限Hz值')
        if row['frequency_low_hz'] <= 0 or row['frequency_high_hz'] <= row['frequency_low_hz'] or int(row['end_ns']) <= int(row['start_ns']):
            raise ValueError('源—信道定义的时频范围无效')

def assignment_conflicts(assignments: list[dict]) -> list[dict]:
    """同测站重叠时频范围声明不同源时返回冲突，不任意选取源。"""
    conflicts = []
    for index, first in enumerate(assignments):
        for second in assignments[index + 1:]:
            if first['source_id'] == second['source_id'] or first['station_id'] != second['station_id']:
                continue
            if min(first['frequency_high_hz'], second['frequency_high_hz']) <= max(first['frequency_low_hz'], second['frequency_low_hz']):
                continue
            start_ns = max(int(first['start_ns']), int(second['start_ns']))
            end_ns = min(int(first['end_ns']), int(second['end_ns']))
            if end_ns > start_ns:
                conflicts.append({
                    'record_kind': 'SourceAssociationConflict',
                    'record_id': config_hash([first, second]),
                    'station_id': first['station_id'],
                    'candidate_source_ids': [first['source_id'], second['source_id']],
                    'start_ns': str(start_ns),
                    'end_ns': str(end_ns),
                    'quality': int(Quality.IDENTITY_UNCERTAIN)
                })
    return conflicts

def source_assignment_statistics(store, run: dict, assignments: list[dict], start_ns: int, end_ns: int) -> list[dict]:
    """依可信源—信道定义统计，包括全空闲源；缺测/身份冲突不产生完整窗口占用率。"""
    validate_assignments(assignments)
    conflicts = [row for row in assignment_conflicts(assignments) if int(row['start_ns']) < end_ns and int(row['end_ns']) > start_ns]
    save_records(store, run['id'], conflicts)
    results = []
    for source_id in sorted({row['source_id'] for row in assignments}):
        selected = [row for row in assignments if row['source_id'] == source_id]
        decisions = []
        for assignment in selected:
            for decision in record_rows(store, run['id'], 'OccupancyDecision', station_id=str(assignment['station_id'])):
                if not assignment['frequency_low_hz'] <= decision['frequency_low_hz'] < decision['frequency_high_hz'] <= assignment['frequency_high_hz']:
                    continue
                lower = max(start_ns, int(assignment['start_ns']), int(decision['start_ns']))
                upper = min(end_ns, int(assignment['end_ns']), int(decision['end_ns']))
                if upper > lower:
                    decisions.append({**decision, 'start_ns': str(lower), 'end_ns': str(upper)})
        source_cells = source_support_cells(selected, decisions, start_ns, end_ns)
        summary, _ = interval_summary(source_cells, start_ns, end_ns)
        ambiguous = any((source_id in conflict['candidate_source_ids'] for conflict in conflicts))
        if ambiguous:
            summary['full_window_occupancy_ratio'] = None
            summary['channel_occupancy_ratio'] = None
        results.append({
            **summary,
            'source_id': source_id,
            'start_ns': str(start_ns),
            'end_ns': str(end_ns),
            'identity_state': 'conflicted' if ambiguous else 'confirmed_input',
            'assignment_ids': [row['observation_id'] for row in selected],
            'object_type': 'explicit_source_channel_assignment'
        })
    return results

def assignment_is_observed(assignment: dict, decisions: list[dict]) -> bool:
    """验证某时刻整个归属频带均有有效观测；不能以其中一条空闲信道代替全带空闲。规范2.2.1。"""
    covered_until_hz = assignment['frequency_low_hz']
    intervals = sorted(((row['frequency_low_hz'], row['frequency_high_hz']) for row in decisions if row['station_id'] == assignment['station_id'] and row['state'] in (OccupancyState.IDLE, OccupancyState.OCCUPIED)))
    for lower_hz, upper_hz in intervals:
        if lower_hz > covered_until_hz:
            break
        covered_until_hz = max(covered_until_hz, upper_hz)
    return covered_until_hz >= assignment['frequency_high_hz']

def source_support_cells(assignments: list[dict], decisions: list[dict], start_ns: int, end_ns: int) -> list[dict]:
    """源级时间扫描：占用取并集，空闲要求当前归属的完整频率支撑，缺测保留未知。
    输入为可信归属、四态信道判决及UTC ns窗口；输出供区间统计的源级四态单元。
    规范2.2.1；同源多站采用保守的完整支撑检查，不推断不可见区域的源状态。
    """
    boundaries = defaultdict(list)
    for index, decision in enumerate(decisions):
        boundaries[int(decision['start_ns'])].append((index, True))
        boundaries[int(decision['end_ns'])].append((index, False))
    assignment_edges = {max(start_ns, int(row['start_ns'])) for row in assignments}
    assignment_edges.update((min(end_ns, int(row['end_ns'])) for row in assignments))
    edges = sorted({
        start_ns,
        end_ns,
        *boundaries,
        *[value for value in assignment_edges if start_ns <= value <= end_ns]
    })
    active = {}
    cells = []
    for lower_ns, upper_ns in zip(edges, edges[1:]):
        for index, entering in boundaries[lower_ns]:
            if entering:
                active[index] = decisions[index]
            else:
                active.pop(index, None)
        current = list(active.values())
        required = [row for row in assignments if int(row['start_ns']) <= lower_ns < int(row['end_ns'])]
        states = {row['state'] for row in current}
        state = OccupancyState.UNOBSERVED
        if OccupancyState.OCCUPIED in states:
            state = OccupancyState.OCCUPIED
        elif required and all((assignment_is_observed(row, current) for row in required)):
            state = OccupancyState.IDLE
        elif OccupancyState.INVALID in states:
            state = OccupancyState.INVALID
        cells.append({'start_ns': str(lower_ns), 'end_ns': str(upper_ns), 'state': state})
    return cells
