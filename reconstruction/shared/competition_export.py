"""比赛内部提交文件导出。只读本运行锁定结果，输出CSV和JSON，不生成官方模板认证。"""
import csv
import json
import numpy as np
from ..common import write_json
from .frequency_view import frequency_grid_arrays

def write_competition_exports(store, parent: dict, result: dict, folder) -> list:
    """完整导出源级600秒、每个频点计数或预定50格值，保留null和缺失原因。"""
    submission = result.get('competition_submission')
    if not submission:
        return []
    manifest = folder / 'competition_submission.json'
    write_json(manifest, submission)
    paths = [manifest]
    if submission['task_kind'] == 'field':
        from .applicability import field_applicability
        target = folder / 'field_50_points.csv'
        records = submission['records']
        with target.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['time_ns', 'frequency_hz', 'cell_id', 'grid_i', 'grid_j',
                'x_m', 'y_m', 'z_m', 'height_reference', 'value_method', 'value_dbv_per_m', 'missing_reason',
                'calibration_basis', 'spatial_height_verified', 'height_datum', 'temporal_basis', 'data_age_s',
                'engineering_estimate', 'quality', 'support_policy', 'independent_reference_status', 'accuracy_validation_status'])
            writer.writeheader()
            for record in records:
                candidates = [selected for selected in result.get('slices', [])
                              if str(selected['time_ns']) == str(record['time_ns']) and selected['frequency_hz'] == record['frequency_hz']
                              and (record.get('z_m') is None or selected.get('layer_z_m') == record['z_m'])]
                selected = candidates[0] if len(candidates) == 1 else {}
                applicable = field_applicability(result, selected)
                writer.writerow({key: {**record, **{name: value for name, value in applicable.items() if name not in record}}.get(key)
                                 for key in writer.fieldnames})
        paths.append(target)
    else:
        target = folder / 'source_occupancy_600s.csv'
        fields = ['source_id', 'start_ns', 'end_ns', 'occupied_s', 'valid_s', 'window_s', 'full_window_occupancy_ratio', 'observation_coverage_ratio']
        with target.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(submission['source_records'])
        paths.append(target)
    return paths

def write_frequency_export(store, parent: dict, result: dict, folder):
    """流式导出所有频率网格的每个频点，包含0有效次数及null占用率。"""
    if result['metadata']['task_kind'] != 'occupancy':
        return None
    target = folder / 'frequency_points.csv'
    with target.open('w', encoding='utf-8-sig', newline='') as stream:
        fields = ['grid_id', 'station_id', 'frequency_hz', 'occupied_count', 'valid_count', 'occupancy_ratio']
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for grid in result.get('point_statistics', []):
            statistic, arrays, indices = frequency_grid_arrays(store, parent['id'], grid['grid_id'])
            for index in indices:
                ratio = arrays['frequency_occupancy_ratio'][index]
                writer.writerow({
                    'grid_id': grid['grid_id'],
                    'station_id': grid['station_id'],
                    'frequency_hz': float(arrays['frequency_centers_hz'][index]),
                    'occupied_count': int(arrays['occupied_counts'][index]),
                    'valid_count': int(arrays['valid_counts'][index]),
                    'occupancy_ratio': float(ratio) if np.isfinite(ratio) else None
                })
    return target
