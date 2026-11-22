"""频段M/N评分。评分参考仅读取锁定频点结果；完整N保留，歧义和缺失均记为未达。"""
from decimal import Decimal
import numpy as np
from .configuration import rules, parameters, nanoseconds_per_second

def score_frequency_points(result: dict, reference: dict, array_loader) -> dict:
    """给出每频点误差、有效计数M及总数N，不在多个频率网格间任意选取。"""
    prepared = []
    for statistic in result.get('point_statistics', []):
        refs = statistic['array_references']
        edges = array_loader(refs['frequency_edges_hz'])
        prepared.append((statistic, (edges[:-1] + edges[1:]) / 2, array_loader(refs['frequency_occupancy_ratio'])))
    rows = []
    supported_rows = []
    for actual in reference.get('frequency_points', []):
        candidates = []
        for statistic, frequencies, ratios in prepared:
            if statistic['station_id'] != str(actual['station_id']):
                continue
            if actual.get('grid_id') and actual['grid_id'] != statistic['grid_id']:
                continue
            indices = np.flatnonzero(np.abs(frequencies - actual['frequency_hz']) <= parameters()['frequency_support_tolerance_hz'])
            if len(indices) == 1 and np.isfinite(ratios[indices[0]]):
                candidates.append(float(ratios[indices[0]]))
        predicted = candidates[0] if len(candidates) == 1 else None
        supported_rows.append(any((summary.get('station_id') == str(actual['station_id']) and summary['frequency_low_hz'] <= actual['frequency_hz'] < summary['frequency_high_hz'] and (summary['window_s'] == rules()['occupancy']['scoring_window_s']) and (summary['observation_coverage_ratio'] == 1) for summary in result.get('summaries', []))))
        if not np.isfinite(actual['occupancy_ratio']) or not 0 <= actual['occupancy_ratio'] <= 1:
            raise ValueError('频点参考占用率必须在0至1之间')
        error = abs(Decimal(str(predicted)) - Decimal(str(actual['occupancy_ratio']))) if predicted is not None else None
        rows.append({
            **actual,
            'predicted': predicted,
            'absolute_error': float(error) if error is not None else None,
            'valid': error is not None and error < Decimal(str(rules()['occupancy']['error_limits'][0])),
            'missing_reason': None if predicted is not None else 'ambiguous_frequency_grid' if len(candidates) > 1 else 'missing_frequency_point'
        })
    count = len(rows)
    valid = sum((row['valid'] for row in rows))
    complete = result.get('window_start_ns') is not None and result.get('window_end_ns') is not None and (int(result['window_end_ns']) - int(result['window_start_ns']) == rules()['occupancy']['scoring_window_s'] * nanoseconds_per_second()) and bool(rows) and all(supported_rows)
    return {
        'rows': rows,
        'denominator': count,
        'valid_count': valid,
        'official_window_supported': complete,
        'frequency_band_credit': valid / count if count else None,
        'frequency_band_credit_2dp': format(valid / count, '.2f') if count else None
    }
