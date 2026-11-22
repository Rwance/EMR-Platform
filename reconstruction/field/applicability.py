"""派生结果的物理适用条件。输入冻结切片，输出查询和导出共用的解释字段。

说明书第6–8章、专家审查F04/F05/S06/S07；不补造校准、高度、同步或精度证据。
"""

FIELD_APPLICABILITY_FIELDS = (
    'calibration_basis', 'spatial_height_verified', 'height_datum', 'height_reference',
    'temporal_basis', 'data_age_s', 'quality', 'support_window_start_ns',
    'support_window_end_ns', 'reconstruction_dimension',
)


def field_applicability(result: dict, selected: dict) -> dict:
    """返回冻结切片的单位/时间/校准限制；未知字段为None，quality仍是位集合而非概率。"""
    configuration = selected.get('model', {}).get('configuration', {})
    return {
        **{key: selected.get(key) for key in FIELD_APPLICABILITY_FIELDS},
        'engineering_estimate': result.get('engineering_estimate'),
        'support_policy': configuration.get('gp', {}).get('support_policy', 'legacy_global_hull'),
        'independent_reference_status': result.get('scoring', {}).get('score_status', 'not_available'),
        'accuracy_validation_status': '现场精度须结合独立参考状态判断；条件标准差不是全误差置信区间',
    }
