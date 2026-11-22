"""从真实接收观测确定绘图对象并记录七步处理证据，不使用目标定位或评分基准。

输入接收机观测及已分层网格，输出范围、分组、换算依据与空间支撑摘要。
工程高度仅表示同一假设测量条件，不将未知海拔解释成已测ENU高度。方案第6、8章。
"""
from collections import defaultdict

from ..common import Quality
from .configuration import parameters


def receiver_origin(observations: list[dict], options: dict) -> list[float] | None:
    """只从接收机位置选择局部参考原点；高度为数学参考面m，不是实测海拔。"""
    if options.get('origin_lon_lat_alt'):
        return options['origin_lon_lat_alt']
    receivers = [row for row in observations if row.get('record_kind') == 'ReceiverFieldObservation' and row.get('longitude_deg') is not None and row.get('latitude_deg') is not None]
    if not receivers:
        return None
    first = min(receivers, key=lambda row: (str(row['station_id']), int(row['time_ns'])))
    return [first['longitude_deg'], first['latitude_deg'], parameters()['field']['engineering_origin_reference_height_m']]


def describe_field_workflow(receivers: list[dict], accepted: list[dict], slices: list[dict], options: dict) -> dict:
    """汇总七步证据；单位Hz、UTC ns字符串、m、dBV/m，非实测假设显式标识。"""
    groups = defaultdict(list)
    for row in accepted:
        key = tuple(row.get(name) for name in ('frequency_hz', 'bandwidth_hz', 'height_m', 'height_datum',
                                              'polarization', 'detector', 'calibration_basis', 'engineering_height_stratum'))
        groups[key].append(row)
    definitions = []
    for key, rows in sorted(groups.items(), key=lambda item: str(item[0])):
        definitions.append(dict(zip(('frequency_hz', 'bandwidth_hz', 'height_m', 'height_datum',
                                     'polarization', 'detector', 'calibration_basis', 'engineering_height_stratum'), key),
            observation_count=len(rows), station_ids=sorted({row['station_id'] for row in rows}),
            independent_position_count=len({tuple(row['position_m']) for row in rows}),
            start_ns=str(min(int(row['time_ns']) for row in rows)), end_ns=str(max(int(row['time_ns']) for row in rows))))
    supported = sum(item['supported_fraction'] > 0 for item in slices)
    locations = [(row['longitude_deg'], row['latitude_deg']) for row in receivers if row.get('longitude_deg') is not None and row.get('latitude_deg') is not None]
    receiver_extent = [min(row[0] for row in locations), min(row[1] for row in locations),
                       max(row[0] for row in locations), max(row[1] for row in locations)] if locations else None
    return {'coordinate_source': 'receiver_at_acquisition', 'target_positions_used': False,
        'receiver_extent_lon_lat': receiver_extent,
        'frequency_range_hz': [min(row['frequency_hz'] for row in accepted), max(row['frequency_hz'] for row in accepted)] if accepted else None,
        'receiver_count': len(receivers), 'accepted_count': len(accepted), 'groups': definitions,
        'slice_count': len(slices), 'supported_slice_count': supported,
        'supported_grid_cells': sum(item.get('supported_cell_count', 0) for item in slices),
        'conversion_formula': 'E(dBV/m) = U(dBμV) + AF(dB/m) + L(dB) - G(dB) - 120',
        'engineering_parameters': parameters()['field']['engineering_defaults'] if any(row.get('calibration_basis') == 'engineering_assumed' for row in accepted) else None,
        'time_basis': 'device_nominal_not_verified_utc' if any(row.get('quality', 0) & int(Quality.TIME_UNCERTAIN) for row in accepted) else 'provided_measurement_definition',
        'time_alignment_policy': options.get('field_time_alignment', 'native'),
        'height_fusion_policy': options.get('field_height_policy', 'preserve_raw_strata'),
        'measurement_compatibility_verified': not any(row.get('calibration_basis') == 'engineering_assumed' for row in accepted),
        'scope_basis': 'selected_receiver_observations_grouped_by_measurement_definition',
        'steps': [
            {'name': '确定绘图对象', 'detail': f'{len(definitions)}组兼容测量定义；区域取接收位置，时刻取实际记录'},
            {'name': '关联接收测量位置', 'detail': f'{len(receivers)}条接收观测；未使用目标定位坐标'},
            {'name': '电平换算场强', 'detail': f'{len(accepted)}条可用估值；工程参数与真实标定分别标注'},
            {'name': '同条件分组', 'detail': '时间、频率、带宽、高度条件、极化、检波和校准依据分别检查'},
            {'name': '去重与冲突', 'detail': '同设备取最近时刻；同位置跨设备缺交叉校准不合并；冲突随切片保留'},
            {'name': '拟合空间模型', 'detail': '优先使用可信源传播均值＋残差GP；无合格源先验采用训练均值＋GP；IDW仅作基线'},
            {'name': '同模型查询与质量', 'detail': f'{len(slices)}个切片，{supported}个返回估值；逐格区分测量位置、测量支撑估计、模型外推和无法计算，标准差另存'},
        ]}
