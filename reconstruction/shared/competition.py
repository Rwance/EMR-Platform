"""比赛任务窗口与固定网格定义。输入普通任务元数据，输出冻结参数；不读取评分参考值。
仅落实规范2.2.1的600秒窗口和10m固定网格，不生成观测、源身份或校准值。
"""
from pathlib import PurePosixPath
import numpy as np
from ..common import to_ns
from .configuration import rules, nanoseconds_per_second
from .inputs import structured_document, is_reference

def task_parameters(sources: list[dict], requested: dict, configuration: dict) -> dict:
    """读取唯一task_definition.json，合并明确参数；冲突拒绝，参考文件保持隔离。"""
    files = [source for source in sources if PurePosixPath(source['relative_path']).name.lower() == 'task_definition.json' and (not is_reference(source, configuration))]
    if len(files) > 1:
        raise ValueError('每次运行只接受一份task_definition.json')
    result = dict(requested)
    if files:
        document = structured_document(files[0])
        if document.get('template_only'):
            raise ValueError('任务定义仍是待填写模板')
        if document.get('record_kind') != 'CompetitionTaskDefinition':
            raise ValueError('task_definition.json需声明CompetitionTaskDefinition')
        allowed = {
            'analysis_profile',
            'start_ns',
            'end_ns',
            'frequency_low_hz',
            'frequency_high_hz',
            'origin_lon_lat_alt',
            'bounds_m',
            'height_m',
            'height_datum',
            'polarization',
            'detector',
            'bandwidth_hz',
            'field_frequency_hz',
            'evaluation_cells',
            'vertical_definition'
        }
        supplied = document.get('parameters', {})
        if set(supplied) - allowed:
            raise ValueError('任务定义包含不支持字段，评分参考值请单独导入')
        for name, value in supplied.items():
            equivalent = name in ('start_ns', 'end_ns') and result.get(name) is not None and (value is not None) and (to_ns(result[name]) == to_ns(value))
            if name in result and result[name] != value and (not equivalent):
                raise ValueError('页面参数与任务定义冲突：' + name)
            result[name] = value
    if result.get('analysis_profile') == 'competition':
        duration_ns = rules()['occupancy']['scoring_window_s'] * nanoseconds_per_second()
        if result.get('start_ns') in (None, ''):
            raise ValueError('比赛模式需指定600秒窗口起点，可在页面填写或导入task_definition.json')
        result['start_ns'] = str(to_ns(result['start_ns']))
        expected_end = int(result['start_ns']) + duration_ns
        if result.get('end_ns') is not None and to_ns(result['end_ns']) != expected_end:
            raise ValueError('比赛窗口必须恰好600秒')
        result['end_ns'] = str(expected_end)
    return result

def validate_competition_field(options: dict) -> None:
    """场强比赛使用固定1km平面、明确高度/频率定义、预先指定5格及分钟起点。"""
    required = ('origin_lon_lat_alt', 'bounds_m', 'polarization', 'detector', 'bandwidth_hz', 'field_frequency_hz', 'evaluation_cells', 'start_ns', 'end_ns')
    if not options.get('vertical_definition'):
        required += ('height_m', 'height_datum')
    missing = [name for name in required if options.get(name) is None]
    if missing:
        raise ValueError('场强比赛缺少固定网格定义：' + ','.join(missing))
    if int(options['end_ns']) - int(options['start_ns']) != rules()['occupancy']['scoring_window_s'] * nanoseconds_per_second():
        raise ValueError('场强比赛窗口必须恰好600秒；10个时刻相对任务起点每60秒查询')
    grid_m = rules()['field']['grid_size_m']
    bounds = np.asarray(options['bounds_m'], float)
    if bounds.shape != (4,) or not np.isfinite(bounds).all():
        raise ValueError('固定网格边界应为四个有限米坐标')
    if not np.allclose(bounds[2:] - bounds[:2], [rules()['field']['scene_width_m'], rules()['field']['scene_height_m']], rtol=0, atol=0):
        raise ValueError('比赛场强网格范围必须为1km×1km')
    if not np.allclose(bounds / grid_m, np.round(bounds / grid_m), rtol=0, atol=0):
        raise ValueError('固定网格边界必须按10m对齐')
    shape = ((bounds[2:] - bounds[:2]) / grid_m).astype(int)
    if options.get('vertical_definition'):
        from .field_vertical import validate_vertical_definition, validate_spatial_cells
        validate_vertical_definition(options['vertical_definition'])
        validate_spatial_cells(options, shape)
    else:
        cells = options['evaluation_cells']
        if len(cells) != rules()['field']['scoring_cell_count']:
            raise ValueError('需预先指定5个评分网格')
        if any(not isinstance(cell, list) or len(cell) != 2 or any(type(value) is not int for value in cell) for cell in cells):
            raise ValueError('评分网格使用整数[grid_i,grid_j]')
        if len({tuple(cell) for cell in cells}) != len(cells) or any(not 0 <= cell[0] < shape[0] or not 0 <= cell[1] < shape[1] for cell in cells):
            raise ValueError('评分网格重复或超出固定范围')
    if options.get('field_calibration_mode', 'strict') != 'strict':
        raise ValueError('比赛场强须使用真实校准模式')
    options['field_time_mode'] = 'competition'
    options['field_calibration_mode'] = 'strict'
