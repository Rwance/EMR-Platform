"""场图目标频带整理：物理PSD按真实谱单元交叠宽度积分为端口功率。

输入SpectrumFrame与显式Hz频带，输出接收功率及覆盖证据。说明书4.3。
不从数字IQ猜物理缩放，不把信号估计带宽或RBW当作频谱积分带宽。
"""
import numpy as np
from ..common import Quality
from .configuration import parameters


def received_band_observation(frame: dict, target_band: dict) -> dict:
    """同频率支撑积分；Hz×W/Hz或mW/Hz→dBm，覆盖不足显式拒绝，位置仍需位姿或接收坐标。"""
    lower_hz, upper_hz = target_band['frequency_low_hz'], target_band['frequency_high_hz']
    edges = np.asarray(frame.get('frequency_edges_hz', []), float)
    density = np.asarray(frame.get('psd_linear_per_hz', []), float)
    if edges.shape != (density.size + 1,) or density.ndim != 1 or not density.size:
        raise ValueError('场图频谱缺真实谱单元边界与线性PSD；不能用显示采样点猜边界')
    if not np.isfinite(edges).all() or np.any(np.diff(edges) <= 0):
        raise ValueError('场图谱单元边界必须有限且严格递增')
    unit = frame.get('psd_unit')
    if unit not in ('W/Hz', 'mW/Hz'):
        raise ValueError('数字PSD缺物理功率缩放依据，不能换算绝对场强')
    mask = np.asarray(frame.get('valid_mask', np.ones(len(density), bool)), bool)
    if mask.shape != density.shape:
        raise ValueError('场图频谱有效掩码与PSD长度不一致')
    usable = mask & np.isfinite(density) & (density >= 0)
    widths = np.maximum(0, np.minimum(edges[1:], upper_hz) - np.maximum(edges[:-1], lower_hz))
    covered_hz = float(widths[usable].sum())
    if abs(covered_hz - (upper_hz - lower_hz)) > parameters()['frequency_support_tolerance_hz']:
        raise ValueError(f'目标频带覆盖不完整：{covered_hz}/{upper_hz-lower_hz} Hz，不作为全带场强')
    power = float(np.dot(density[usable], widths[usable]))
    if power <= 0:
        raise ValueError('目标频带积分功率非正，不能取对数')
    power_dbm = parameters()['logarithmic_power_factor'] * np.log10(power)
    if unit == 'W/Hz':
        power_dbm += parameters()['dbm_to_watt_db']
    return {**frame, 'record_kind': 'ReceiverFieldObservation', 'value': float(power_dbm), 'unit': 'dBm',
        'frequency_hz': (lower_hz + upper_hz) / 2, 'bandwidth_hz': upper_hz - lower_hz,
        'integration_frequency_low_hz': lower_hz, 'integration_frequency_high_hz': upper_hz,
        'frequency_coverage_ratio': covered_hz / (upper_hz - lower_hz),
        'raw_time_ns': frame['time_ns'], 'coordinate_source': 'receiver_at_acquisition',
        'quality': int(frame.get('quality', 0)) & ~int(Quality.NOISE_UNVERIFIED),
        'physical_power_basis': frame.get('physical_power_basis', 'declared_normalized_psd_unit')}


def select_field_band(observations: list[dict], options: dict) -> tuple[list[dict], list[dict]]:
    """按任务范围筛观测；指定精确频带时只接受已有相同支撑的电平，不按带宽比例猜电平。说明书4.3。"""
    selected, excluded = [], []
    tolerance_hz = parameters()['frequency_support_tolerance_hz']
    for row in observations:
        frequency_hz = row['frequency_hz']
        reason = None
        if frequency_hz < options.get('frequency_low_hz', -np.inf) or frequency_hz >= options.get('frequency_high_hz', np.inf):
            reason = '不在本任务选择的中心频率范围'
        if options.get('field_frequency_hz') is not None and abs(frequency_hz - options['field_frequency_hz']) > tolerance_hz:
            reason = '中心频率与本次场图对象不一致'
        if options.get('field_target_band'):
            band = options['field_target_band']
            lower_hz = row.get('integration_frequency_low_hz', frequency_hz - row['bandwidth_hz'] / 2)
            upper_hz = row.get('integration_frequency_high_hz', frequency_hz + row['bandwidth_hz'] / 2)
            if abs(lower_hz - band['frequency_low_hz']) > tolerance_hz or abs(upper_hz - band['frequency_high_hz']) > tolerance_hz:
                reason = '电平频率支撑与目标频带不一致，缺原频谱不能重新积分'
        if reason:
            excluded.append({'observation_id': row['observation_id'], 'source_file_id': row['source_file_id'], 'reason': reason})
        else:
            selected.append(row)
    return selected, excluded
