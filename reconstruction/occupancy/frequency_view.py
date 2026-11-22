"""频点占用分页与精确导出。输入锁定统计数组，输出每个频点分子分母，不作显示抽样。"""
import numpy as np
from .storage import load_array

def frequency_grid_arrays(store, run_id: str, grid_id: str) -> tuple[dict, dict, np.ndarray]:
    """读取当前版本指定网格并验证SHA；未观测频点保留null。"""
    result = store.result(run_id)
    statistic = next((row for row in result.get('point_statistics', []) if row['grid_id'] == grid_id), None)
    if statistic is None:
        raise KeyError('当前版本没有该频率网格')
    arrays = {
        key: load_array(value, store.data) for key,
        value in statistic['array_references'].items() if key in ('frequency_centers_hz', 'frequency_occupancy_ratio', 'valid_counts', 'occupied_counts')
    }
    centers = arrays['frequency_centers_hz']
    low, high = (statistic.get('frequency_low_hz'), statistic.get('frequency_high_hz'))
    if low is not None and high is not None:
        indices = np.flatnonzero((centers >= low) & (centers < high))
    else:
        observed = np.flatnonzero(arrays['valid_counts'] > 0)
        indices = np.arange(observed[0], observed[-1] + 1) if len(observed) else np.array([], dtype=int)
    return (statistic, arrays, indices)

def frequency_page(store, run_id: str, grid_id: str, offset: int, limit: int) -> dict:
    """返回完整精度的一页Hz/次数/比例，total为选择范围内频点总数。"""
    statistic, arrays, indices = frequency_grid_arrays(store, run_id, grid_id)
    rows = []
    for index in indices[offset:offset + limit]:
        ratio = arrays['frequency_occupancy_ratio'][index]
        rows.append({
            'frequency_hz': float(arrays['frequency_centers_hz'][index]),
            'occupied_count': int(arrays['occupied_counts'][index]),
            'valid_count': int(arrays['valid_counts'][index]),
            'occupancy_ratio': float(ratio) if np.isfinite(ratio) else None
        })
    return {
        'grid_id': grid_id,
        'station_id': statistic['station_id'],
        'offset': offset,
        'total': len(indices),
        'rows': rows,
        'sampling': 'none'
    }
