"""固定任务定义的结果清单及验收缺口。输入已发布候选结果，只读网格数组。
输出600秒源级占用状态、50个预定场强值与缺失原因，不读取独立参考。规范2.2.1。
"""
import numpy as np
from ..common import Quality
from .configuration import rules, nanoseconds_per_second
from .storage import load_array

def field_submission(result: dict, options: dict, data_root) -> dict:
    """对预定5格×10个分钟起点逐项取原值；缺失始终保留50项分母。"""
    if options.get('vertical_definition'):
        from .field_spatial_submission import spatial_field_submission
        return spatial_field_submission(result, options, data_root)
    grid_keys = ('bounds_m', 'height_m', 'height_datum', 'polarization', 'detector', 'bandwidth_hz')
    expected = {name: options[name] for name in grid_keys}
    expected['grid_size_m'] = rules()['field']['grid_size_m']
    expected['origin_lon_lat_alt'] = result['origin_lon_lat_alt']
    start_ns = int(options['start_ns'])
    step_ns = rules()['field']['scoring_minute_step_s'] * nanoseconds_per_second()
    records = []
    for minute in range(rules()['field']['scoring_minute_count']):
        time_ns = start_ns + minute * step_ns
        candidates = [item for item in result['slices'] if int(item['time_ns']) == time_ns and item['frequency_hz'] == options['field_frequency_hz']]
        for east_index, north_index in options['evaluation_cells']:
            value = None
            reason = 'missing_slice'
            if len(candidates) == 1:
                item = candidates[0]
                array = load_array(item['array_references']['values'], data_root)
                measured = array[north_index, east_index]
                if np.isfinite(measured):
                    value = float(measured)
                    reason = None
                else:
                    reason = 'unsupported_cell'
            elif len(candidates) > 1:
                reason = 'ambiguous_slice'
            records.append({
                'time_ns': str(time_ns),
                'frequency_hz': options['field_frequency_hz'],
                'grid_i': east_index,
                'grid_j': north_index,
                'value_dbv_per_m': value,
                'missing_reason': reason
            })
    return {
        'task_kind': 'field',
        'grid_definition': expected,
        'records': records,
        'missing_count': sum((row['value_dbv_per_m'] is None for row in records)),
        'format_status': 'internal_contract_official_template_not_supplied'
    }

def attach_competition_result(store, run: dict, result: dict) -> None:
    """保存缺失条件和内部提交清单；真实精度只由独立参考比较确定。"""
    options = run['config']['options']
    if options.get('analysis_profile') != 'competition':
        return
    gaps = []
    if run['config']['task_kind'] == 'occupancy':
        sources = result.get('source_statistics', [])
        if not sources:
            gaps.append('缺少可信源—信道定义或事件—源映射')
        if any((row.get('full_window_occupancy_ratio') is None for row in sources)):
            gaps.append('源级600秒有效覆盖不足或身份存在冲突')
        if not result.get('summaries') or any((row['full_window_occupancy_ratio'] is None for row in result['summaries'])):
            gaps.append('部分信道未取得完整600秒有效观测')
        if not result.get('point_statistics'):
            gaps.append('缺少频点次数占用结果')
        if int(result.get('quality', 0)) & int(Quality.NOISE_UNVERIFIED):
            gaps.append('实测背景的噪声底提取及幅度链仍含未核验条件')
        submission = {
            'task_kind': 'occupancy',
            'window_start_ns': options['start_ns'],
            'window_end_ns': options['end_ns'],
            'source_records': sources,
            'frequency_grids': result.get('point_statistics', []),
            'format_status': 'internal_contract_official_template_not_supplied'
        }
    else:
        submission = field_submission(result, options, store.data)
        if not options.get('vertical_definition'):
            gaps.append('旧二维高度约定未声明统一空间高度，不能视为三维区域重建')
        elif options['vertical_definition']['definition_basis'] != 'official':
            gaps.append('竖向划分与评分位置/取值方式为工程声明，尚无官方定义依据')
        if submission['missing_count']:
            gaps.append('预定50个网格时刻中存在缺失或无支撑值')
        if result.get('engineering_estimate'):
            gaps.append('工程假设结果不能认定为真实校准结果')
    if gaps:
        result['quality'] = int(result.get('quality', 0)) | int(Quality.UNSUPPORTED)
    result['competition_submission'] = submission
    result['competition_validation'] = {
        'window_s': rules()['occupancy']['scoring_window_s'],
        'input_conditions_satisfied': not gaps,
        'gaps': gaps,
        'accuracy_status': 'awaiting_independent_reference'
    }
