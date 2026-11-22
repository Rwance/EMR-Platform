"""场强切片分组、时间选择及空间支撑检查。输入真实测点，输出有界计算计划。
严格区分频率、带宽、高度、检波、极化和校准依据，不通过合并异频观测扩大覆盖。方案第6章。
"""
from collections import defaultdict
import numpy as np

from .configuration import parameters, rules, nanoseconds_per_second

DEFINITION_FIELDS = ('frequency_hz', 'bandwidth_hz', 'height_m', 'height_datum', 'polarization', 'detector', 'calibration_basis', 'engineering_height_stratum')


def automatic_bounds(observations: list[dict]) -> list[float]:
    """从合格接收测点确定10m网格边界，包含负ENU坐标；不假定原点位于西南角。"""
    grid_m = rules()['field']['grid_size_m']
    positions = np.asarray([row['position_m'] for row in observations])
    lower = np.floor(positions.min(axis=0) / grid_m) * grid_m - grid_m
    upper = np.ceil(positions.max(axis=0) / grid_m) * grid_m + grid_m
    return [float(lower[0]), float(lower[1]), float(upper[0]), float(upper[1])]


def slice_plans(observations: list[dict], options: dict):
    """按完整定义分组；实测回放使用观测时刻，比赛模式严格按分钟起点。时间UTC ns。"""
    groups = defaultdict(list)
    fields = DEFINITION_FIELDS
    if options.get('vertical_definition'):
        fields = tuple(key for key in fields if key not in ('height_m', 'height_datum'))
    for row in observations:
        groups[tuple(row.get(key) for key in fields)].append(row)
    plans = []
    step_ns = parameters()['minute_seconds'] * nanoseconds_per_second()
    for definition, records in groups.items():
        configuration = {**options, **dict(zip(fields, definition))}
        configuration['bounds_m'] = options.get('bounds_m') or automatic_bounds(records)
        first_ns = min(int(row['time_ns']) for row in records)
        start_ns = int(options.get('start_ns', first_ns // step_ns * step_ns))
        end_ns = int(options.get('end_ns', start_ns + rules()['occupancy']['scoring_window_s'] * nanoseconds_per_second()))
        if end_ns <= start_ns:
            raise ValueError('场强切片窗口需满足start<end')
        if options.get('field_time_mode', 'competition') == 'observed':
            targets = []
            gap_ns = int(2 * options['time_tolerance_s'] * nanoseconds_per_second())
            for time_ns in sorted({int(row['time_ns']) for row in records}):
                if ('start_ns' not in options or time_ns >= start_ns) and ('end_ns' not in options or time_ns < end_ns):
                    if not targets or time_ns - targets[-1] > gap_ns:
                        targets.append(time_ns)
        elif options.get('field_time_mode') == 'window':
            width_ns = int(2 * parameters()['field']['engineering_window_half_width_s'] * nanoseconds_per_second())
            targets = sorted({int(row['time_ns']) // width_ns * width_ns + width_ns // 2 for row in records})
            configuration['time_tolerance_s'] = parameters()['field']['engineering_window_half_width_s']
            configuration['temporal_basis'] = 'engineering_window_quasi_static'
        else:
            targets = range(start_ns, end_ns, step_ns)
        for target in targets:
            if ('start_ns' in options and target < start_ns) or ('end_ns' in options and target >= end_ns):
                continue
            layers = options['vertical_definition']['layer_heights_m'] if options.get('vertical_definition') else [None]
            for layer_z_m in layers:
                layer_configuration = dict(configuration)
                if layer_z_m is not None:
                    layer_configuration.update(layer_z_m=layer_z_m, height_m=layer_z_m, height_datum='ENU_UP')
                plans.append((records, target, definition[0], layer_configuration))
                if len(plans) > parameters()['maximum_field_slices']:
                    raise ValueError('场强时间/频率/高度切片超过配置上限，请分批处理')
    return plans


def support_diagnostics(points_m: list, supported_fraction: float) -> dict:
    """报告独立点数、几何退化与实际有效覆盖；质量位不解释为概率。"""
    points = np.asarray(points_m, float).reshape(-1, 2)
    if len(points) < rules()['field']['minimum_support_points']:
        status = 'insufficient_points'
    else:
        singular = np.linalg.svd(points - points.mean(axis=0), compute_uv=False)
        if singular[-1] <= singular[0] * parameters()['field']['collinear_ratio']:
            status = 'near_collinear'
        elif supported_fraction == 0:
            status = 'no_supported_cells'
        else:
            status = 'supported'
    return {'spatial_support_status': status, 'unique_measurement_points': len(points)}
