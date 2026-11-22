"""场强位置/高度结果说明。输入真实原始接收量与归一化观测，输出高度就绪状态和层内证据。

不补海拔或天线高，不执行传播建模；层覆盖不等于200m全体积重建。规范3.1.2、方案第6章。
"""
from .field_coordinates import resolve_field_position


def receiver_position_preview(receivers: list[dict], prepared: list[dict], origin: list[float]) -> list[dict]:
    """返回接收机原始海拔、离地高、ENU XYZ和未知原因；无效坐标单独标记，不拖垮整批。"""
    by_id = {row['observation_id']: row for row in prepared}
    result = []
    for receiver in receivers:
        selected = by_id.get(receiver['observation_id'], receiver)
        try:
            spatial = resolve_field_position(selected, origin)
        except (ValueError, KeyError, TypeError) as error:
            spatial = {'position_enu_m': [None, None, None], 'height_resolution_state': 'unresolved',
                       'height_resolution_reason': str(error), 'raw_altitude_m': receiver.get('altitude_m')}
        result.append({**receiver, **spatial})
    return result


def height_readiness(receivers: list[dict], accepted: list[dict], options: dict, slices: list[dict] | None = None) -> dict:
    """报告原始高度存在和实际三维高度可用两个不同计数，不将0直接认作真实地面高度。"""
    three_dimensional = bool(slices) and all(item.get('reconstruction_dimension') == 'three_dimensional' for item in slices)
    return {'receiver_count': len(receivers),
        'raw_altitude_present_count': sum(row.get('raw_altitude_m') is not None for row in receivers),
        'resolved_receiver_position_count': sum(row.get('height_resolution_state') == 'resolved' for row in receivers),
        'resolved_field_position_count': sum(row.get('height_resolution_state') == 'resolved' for row in accepted),
        'unresolved_receiver_position_count': sum(row.get('height_resolution_state') != 'resolved' for row in receivers),
        'layer_policy': options.get('vertical_definition', {}).get('layer_policy', 'legacy_height_definition'),
        'layer_heights_m': options.get('vertical_definition', {}).get('layer_heights_m', []),
        'origin_height_datum': options.get('vertical_definition', {}).get('origin_height_datum', 'not_verified'),
        'definition_basis': options.get('vertical_definition', {}).get('definition_basis', 'legacy_not_official'),
        'requested_dimension': options.get('gp', {}).get('distance_dimensions', 2),
        'reconstruction_dimension': 'three_dimensional' if three_dimensional else 'layered_2d',
        'volume_reconstruction_status': 'three_dimensional_model_queried_at_declared_layers' if three_dimensional else 'not_computed'}
