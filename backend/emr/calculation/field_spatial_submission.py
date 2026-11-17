"""固定空间评分格的计算与提交。输入冻结网格/高度/取值方式及算法结果，输出5格×10时刻。

不从评分基准选择高度或位置；缺层、缺支撑均保留null，禁止跨层借值。规范2.2.1。
"""
import numpy as np
from .configuration import rules, parameters, nanoseconds_per_second
from .field_vertical import spatial_grid_definition, cell_query_position
from .storage import load_array


def calculate_evaluation_samples(compatible: dict, values: np.ndarray, configuration: dict, model=None) -> list[dict]:
    """指定点调用已拟合的同一估计器；格心从同模型网格取，不读取评分基准。说明书7.1。"""
    if not configuration.get('vertical_definition'):
        return []
    from .field_estimation import query_slice_model
    definition = spatial_grid_definition(configuration, configuration['origin_lon_lat_alt'])
    cells = [cell for cell in configuration.get('evaluation_cells', [])
             if cell['z_m'] == configuration['layer_z_m'] and cell['value_method'] == 'specified_point']
    if not cells:
        return []
    dimension = configuration.get('gp', parameters()['field']['gp'])['distance_dimensions']
    queries = np.asarray([cell_query_position(cell, definition)[:dimension] for cell in cells])
    output = query_slice_model(model, compatible, values, queries, configuration)
    records = []
    for index, cell in enumerate(cells):
        value = output['values'][index]
        used = [int(item) for item in output['used_indices'][index] if item >= 0]
        groups = list(compatible.values())
        records.append({**cell, 'value_dbv_per_m': float(value) if np.isfinite(value) else None,
            'state': int(output['state'][index]),
            'latent_standard_deviation_db': float(output['latent_standard_deviation_db'][index]) if np.isfinite(output['latent_standard_deviation_db'][index]) else None,
            'support_count': len(used), 'observation_ids': [[row['observation_id'] for row in groups[item]] for item in used]})
    return records


def spatial_field_submission(result: dict, options: dict, data_root) -> dict:
    """输出每格独立高度与明确查询点的全部50项；不输出体积平均或未计算的高度层。"""
    definition = spatial_grid_definition(options, result['origin_lon_lat_alt'])
    step_ns = rules()['field']['scoring_minute_step_s'] * nanoseconds_per_second()
    records = []
    for minute in range(rules()['field']['scoring_minute_count']):
        time_ns = int(options['start_ns']) + minute * step_ns
        for cell in options['evaluation_cells']:
            position = cell_query_position(cell, definition)
            selected = [item for item in result['slices'] if int(item['time_ns']) == time_ns
                        and item['frequency_hz'] == options['field_frequency_hz'] and item.get('layer_z_m') == cell['z_m']]
            value, reason = None, 'missing_height_slice'
            if len(selected) == 1:
                item = selected[0]
                if cell['value_method'] == 'cell_center':
                    values = load_array(item['array_references']['values'], data_root)
                    measured = values[cell['grid_j'], cell['grid_i']]
                    value = float(measured) if np.isfinite(measured) else None
                else:
                    samples = [row for row in item.get('evaluation_samples', []) if row['cell_id'] == cell['cell_id']]
                    if len(samples) == 1:
                        value = samples[0]['value_dbv_per_m']
                reason = None if value is not None else 'unsupported_cell_or_point'
            elif len(selected) > 1:
                reason = 'ambiguous_height_slice'
            records.append({**cell, 'x_m': position[0], 'y_m': position[1], 'z_m': position[2],
                'height_reference': 'ENU_UP', 'time_ns': str(time_ns), 'frequency_hz': options['field_frequency_hz'],
                'value_dbv_per_m': value, 'missing_reason': reason})
    return {'task_kind': 'field', 'grid_definition': definition, 'records': records,
        'missing_count': sum(row['value_dbv_per_m'] is None for row in records),
        'format_status': 'internal_contract_official_template_not_supplied'}
