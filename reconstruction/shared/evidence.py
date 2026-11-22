"""单个结果的证据查询：输入版本/实体或格索引，输出观测来源及支撑。

不重新计算物理量、不将质量位当概率，不读取独立评分参考。依据方案第8章。
"""
import json

import numpy as np

from .storage import load_array


def evidence_chain(store, run_id: str, record_id: str) -> dict:
    """返回当前run实体及其直接观测引用；UTC ns字符串、距离m、质量为位集合。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    run = store.run(run_id)
    result = store.result(run_id)
    with store.connect() as connection:
        row = connection.execute('SELECT payload FROM calculation_rows WHERE run_id=? AND record_id=?', (run_id, record_id)).fetchone()
        entity = json.loads(row['payload']) if row else next((item for name in ('points', 'fixes') for item in result.get(name, []) if (item.get('record_id') or item.get('observation_id')) == record_id), None)
        if entity is None:
            raise KeyError('本版本没有该实体')
        upstream = []
        for identifier in entity.get('evidence_ids', []):
            row = connection.execute('SELECT payload FROM calculation_rows WHERE run_id=? AND record_id=?', (run_id, identifier)).fetchone()
            if row:
                upstream.append(json.loads(row['payload']))
    if entity.get('record_kind') == 'SignalEvent':
        upstream.extend(event_decisions(store, run_id, entity))
    return {'run_id': run_id, 'entity': entity, 'upstream': upstream, 'input_files': run['config']['sources'],
            'configuration_hash': run['config_hash'], 'configuration': run['config'], 'algorithm_version': result['metadata']['algorithm_version'],
            'checksum_scope': '原地输入为mtime/头摘要及已读取窗口SHA；上传文件另有全文件SHA'}


def event_decisions(store, run_id: str, event: dict) -> list[dict]:
    """只取事件范围内判决的有界证据页，完整实体可用records接口继续分页。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from ..workbench.contracts import settings
    with store.connect() as connection:
        rows = connection.execute("SELECT payload FROM calculation_rows WHERE run_id=? AND record_kind='OccupancyDecision' AND channel_id=? AND station_id=? AND time_ns>=? AND time_ns<? ORDER BY time_ns LIMIT ?",
                                  (run_id, event['channel_id'], event['station_id'], int(event['start_ns']), int(event['end_ns']), settings()['algorithm']['resource']['result_page_size']))
        return [json.loads(row['payload']) for row in rows]


def field_support(store, run_id: str, slice_index: int, grid_i: int, grid_j: int) -> dict:
    """读取原始分辨率单格，返回dBV/m/null、测点ID、距离m与采集时间偏移s。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    slices = store.result(run_id).get('slices', [])
    if not 0 <= slice_index < len(slices):
        raise ValueError('场强切片索引越界')
    selected = slices[slice_index]
    if not (0 <= grid_j < selected['shape'][0] and 0 <= grid_i < selected['shape'][1]):
        raise ValueError('网格索引越界')
    arrays = selected['array_references']
    value = load_array(arrays['values'], store.data)[grid_j, grid_i]
    indices = load_array(arrays['used_indices'], store.data)[grid_j, grid_i]
    used = [int(index) for index in indices if index >= 0]
    nearest = load_array(arrays['nearest_m'], store.data)[grid_j, grid_i]
    model_details = {}
    if selected.get('model', {}).get('algorithm') == 'matern_5_2_residual_gp':
        model_details = {'field_state': int(load_array(arrays['state'], store.data)[grid_j, grid_i]),
            'state_codes': selected['model']['state_codes'],
            'latent_standard_deviation_db': float(load_array(arrays['latent_standard_deviation_db'], store.data)[grid_j, grid_i]),
            'observation_standard_deviation_db': float(load_array(arrays['observation_standard_deviation_db'], store.data)[grid_j, grid_i]),
            'model_training_observation_ids': selected['support_observation_ids'],
            'nearest_indices_are_diagnostic_only': True, 'model': selected['model']}
    return {**model_details, 'slice_index': slice_index, 'grid_i': grid_i, 'grid_j': grid_j,
            'query_position_enu_m': [selected['x_min_m'] + (grid_i + .5) * selected['grid_size_m'],
                selected['y_min_m'] + (grid_j + .5) * selected['grid_size_m'], selected.get('layer_z_m')],
            'height_reference': selected.get('height_reference', 'legacy_height_definition'),
            'support_positions_enu_m': [selected.get('measurement_observation_positions_enu_m', [])[index]
                                      for index in used] if selected.get('measurement_observation_positions_enu_m') else [],
            'value_dbv_per_m': float(value) if np.isfinite(value) else None, 'supported': bool(np.isfinite(value)),
              'nearest_m': float(nearest) if np.isfinite(nearest) else None,
              'support_count': selected.get('model', {}).get('training_point_count', len(used)),
              'nearest_diagnostic_point_count': len(used),
            'observation_ids': [selected['support_observation_ids'][index] for index in used],
            'time_offsets_s': [selected.get('support_time_offsets_s', [])[index] for index in used],
            'time_ns': selected['time_ns'], 'estimated': True, 'quality': selected.get('quality', 0),
            'calibration_basis': selected.get('calibration_basis'), 'temporal_basis': selected.get('temporal_basis')}
