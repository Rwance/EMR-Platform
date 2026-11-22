"""场强评估固定网格与测量定义核对。只选择唯一且坐标一致的结果，不重建或读取原始数据。"""
from .configuration import rules

def matching_field_slice(candidates: list[dict], actual: dict, reference: dict) -> tuple[dict | None, str | None]:
    """按UTC时刻、Hz及固定网格选择唯一切片；歧义保留为缺失。规范2.2.1（2）。"""
    selected = [item for item in candidates if str(item['time_ns']) == str(actual['time_ns']) and item['frequency_hz'] == actual['frequency_hz']]
    definition = reference.get('grid_definition')
    if definition:
        keys = ('polarization', 'detector', 'bandwidth_hz', 'grid_size_m')
        if not definition.get('vertical_definition'):
            keys += ('height_m', 'height_datum')
        else:
            selected = [item for item in selected if item.get('layer_z_m') == actual.get('z_m') and item.get('height_reference') == 'ENU_UP']
            from .field_vertical import cell_query_position
            cells = [cell for cell in definition['evaluation_cells'] if cell['cell_id'] == actual.get('cell_id')]
            if len(cells) != 1 or cell_query_position(cells[0], definition) != [actual.get('x_m'), actual.get('y_m'), actual.get('z_m')]:
                return None, 'reference_query_position_mismatch'
            if any(actual.get(key) != cells[0][key] for key in ('grid_i', 'grid_j')):
                return None, 'reference_grid_index_mismatch'
            if actual.get('value_method') != cells[0]['value_method']:
                return None, 'reference_value_method_mismatch'

        def compatible(item):
            """核对索引所对应的实际米范围及测量定义，避免同索引错位比较。"""
            bounds = [item['x_min_m'], item['y_min_m'], item['x_min_m'] + item['shape'][1] * item['grid_size_m'], item['y_min_m'] + item['shape'][0] * item['grid_size_m']]
            return bounds == definition.get('bounds_m') and all((item.get(key) == definition.get(key) for key in keys))
        selected = [item for item in selected if compatible(item)]
    if len(selected) != 1:
        return (None, 'ambiguous_slice' if len(selected) > 1 else 'missing_or_incompatible_slice')
    return (selected[0], None)

def field_score_eligibility(slices: list[dict], reference: dict, complete: bool) -> tuple[bool, str]:
    """真实校准、完整50点、明确固定网格才提供10分分项结果。"""
    if any((item.get('calibration_basis') == 'engineering_assumed' for item in slices)):
        return (False, 'engineering_estimate_unverified')
    if not complete:
        return (False, 'reference_subset_diagnostic')
    definition = reference.get('grid_definition')
    required = ('origin_lon_lat_alt', 'bounds_m', 'polarization', 'detector', 'bandwidth_hz', 'grid_size_m')
    if not definition or any((definition.get(name) is None for name in required)):
        return (False, 'reference_grid_definition_required')
    bounds = definition['bounds_m']
    if len(bounds) != 4 or bounds[2] - bounds[0] != rules()['field']['scene_width_m'] or bounds[3] - bounds[1] != rules()['field']['scene_height_m']:
        raise ValueError('评分参考不是固定1km×1km区域')
    if definition['grid_size_m'] != rules()['field']['grid_size_m']:
        raise ValueError('评分参考网格间距不是10m')
    if reference.get('origin_lon_lat_alt') != definition['origin_lon_lat_alt']:
        raise ValueError('评分参考固定网格原点不一致')
    if not definition.get('vertical_definition'):
        return False, 'legacy_height_reference_unverified'
    from .field_vertical import validate_vertical_definition, validate_spatial_cells
    import numpy as np
    validate_vertical_definition(definition['vertical_definition'])
    validate_spatial_cells(definition, np.array([rules()['field']['scene_width_m'], rules()['field']['scene_height_m']]) / rules()['field']['grid_size_m'])
    if definition['vertical_definition']['definition_basis'] != 'official':
        return False, 'height_definition_pending_official'
    return (True, 'fixed_reference_evaluated')


def field_prediction(item: dict, actual: dict, load_values) -> tuple[float | None, str | None]:
    """读取预先计算的格心/指定点原值，不以评分参考坐标重新插值。规范2.2.1。"""
    import numpy as np
    if actual.get('value_method') == 'specified_point':
        samples = [row for row in item.get('evaluation_samples', []) if row['cell_id'] == actual.get('cell_id')
                   and all(row.get(name) == actual.get(name) for name in ('grid_i', 'grid_j', 'x_m', 'y_m', 'z_m', 'value_method'))]
        if len(samples) == 1 and samples[0]['value_dbv_per_m'] is not None:
            return samples[0]['value_dbv_per_m'], None
        return None, 'missing_or_unsupported_frozen_point'
    values = load_values(item)
    north, east = actual['grid_j'], actual['grid_i']
    if 0 <= north < values.shape[0] and 0 <= east < values.shape[1] and np.isfinite(values[north, east]):
        return float(values[north, east]), None
    return None, 'unsupported_or_outside_grid'
