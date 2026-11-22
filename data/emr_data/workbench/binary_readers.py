"""有界二进制读取：输入真实文件和记录号，输出原生字段与片段证据。

布局来自源4随附协议及已核对文件，冲突保留候选标记；不做定位、标定或身份关联。
对应实施依据“任务与原始来源”，比测规范3.2.2。

依据：docs/workbench_stage1.md 第3节。"""
import struct
from pathlib import Path
from typing import Iterator

import numpy as np

from ..common import Quality
from .contracts import settings
from .reader import read_window, window_evidence


def location_records(path: Path, start_record: int, record_limit: int) -> Iterator[dict]:
    """按272字节步长读取定位明细；UTC ns为字符串，位置WGS84；身份仍不确定。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为定位明细原件；start_record为0起始记录号；record_limit为最多记录数。
    返回：定位候选迭代器，频率Hz、经纬度度、海拔m、时间UTC纳秒字符串。
    质量：IDENTITY_UNCERTAIN表示未确认物理源，INVALID表示设备剔除的定位点。"""
    native = settings()['algorithm']['native']
    stride_bytes = native['loc_record_bytes']
    if path.stat().st_size % stride_bytes:
        raise ValueError('Loc大小不符合已核对272字节布局：' + str(path))
    total_records = path.stat().st_size // stride_bytes
    for record_index in range(start_record, min(total_records, start_record + record_limit)):
        payload = read_window(path, record_index * stride_bytes, stride_bytes)
        sync_value = struct.unpack_from('<i', payload, native['loc_sync_offset_bytes'])[0]
        if sync_value != native['loc_sync_value']:
            raise ValueError(f'Loc同步头不符：{path} record={record_index}')
        time_ms = struct.unpack_from('<q', payload, native['loc_time_offset_bytes'])[0]
        template_id, frequency_hz, bandwidth_hz, location_count = struct.unpack_from(native['loc_signal_struct'], payload, native['loc_signal_offset_bytes'])
        longitude, latitude, altitude_m, speed = struct.unpack_from(native['loc_position_struct'], payload, native['loc_position_offset_bytes'])
        receivers = []
        for receiver_index in range(native['loc_receiver_count']):
            offset = native['loc_receivers_offset_bytes'] + receiver_index * native['loc_receiver_stride_bytes']
            device, east, north, height, frequency, bandwidth, angle, level, time_offset, take_cross = struct.unpack_from(native['loc_receiver_struct'], payload, offset)
            if not device:
                continue
            receivers.append({'station_id': str(device), 'longitude_deg': east / native['coordinate_divisor'],
                              'latitude_deg': north / native['coordinate_divisor'], 'altitude_m': height,
                              'frequency_hz': frequency, 'bandwidth_hz': bandwidth,
                              'device_angle_deg': angle / native['angle_divisor'],
                              'angle_role': 'elevation' if take_cross == native['elevation_take_cross_code'] else 'azimuth_convention_pending',
                              'received_level_dbuv': level / native['level_divisor'],
                              'time_ns': str((time_ms + time_offset) * native['milliseconds_to_nanoseconds']),
                              'take_cross': take_cross})
        yield {'record_index': record_index, 'record_kind': 'LocationFixCandidate',
               'time_ns': str(time_ms * native['milliseconds_to_nanoseconds']),
               'frequency_hz': frequency_hz, 'bandwidth_hz': bandwidth_hz,
               'longitude_deg': longitude / native['coordinate_divisor'],
               'latitude_deg': latitude / native['coordinate_divisor'], 'altitude_m': altitude_m,
               'device_speed_m_per_s': speed / native['level_divisor'], 'location_count': location_count,
               'template_id': str(template_id), 'source_identity': None, 'receivers': receivers,
               'quality': int(Quality.TIME_UNCERTAIN | Quality.IDENTITY_UNCERTAIN | (Quality.INVALID if not location_count else Quality.VALID)),
               'time_basis': 'device_epoch_milliseconds_nominal',
               'limitations': ['设备毫秒按名义Unix时间保留；跨设备时区和同步未核实，不擅自加减8小时', '协议给出WGS84；272字节实测布局与文档约252字节说明有差异', '模板编号不是已确认辐射源编号'],
               'evidence': window_evidence(path, record_index * stride_bytes, payload), 'total_records': total_records}


def bearing_records(path: Path, start_record: int, record_limit: int) -> Iterator[dict]:
    """读取已核对40+24N[+尾标识]候选DP；角基准/协议布局差异不静默确认。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为DP原件；start_record为0起始信号条目号；record_limit为最多条目数。
    返回：测向候选迭代器，角度度、频率Hz、接收电平dBμV、时间UTC纳秒字符串。
    质量：UNSUPPORTED保留协议布局/角参考冲突；UNCALIBRATED及IDENTITY_UNCERTAIN不参与可信物理结论。"""
    native = settings()['algorithm']['native']
    header_structure = struct.Struct(native['dp_header_struct'])
    signal_structure = struct.Struct(native['dp_signal_struct'])
    payload = read_window(path, 0, native['dp_header_bytes'])
    magic, length_bytes, function_code, device_id, task_id = header_structure.unpack_from(payload)
    longitude, latitude, altitude, time_ms, signal_count = struct.unpack_from(native['dp_position_struct'], payload, header_structure.size)
    expected_bytes = native['dp_header_bytes'] + signal_count * signal_structure.size
    trailer = bytes.fromhex(native['dp_trailer_hex'])
    if magic != native['dp_magic'] or length_bytes != path.stat().st_size or signal_count > native['dp_maximum_signals']:
        raise ValueError('DP同步头、声明长度或信号数量不符：' + str(path))
    if length_bytes == expected_bytes + len(trailer):
        if read_window(path, expected_bytes, len(trailer)) != trailer:
            raise ValueError('DP尾标识不符：' + str(path))
    elif length_bytes != expected_bytes:
        raise ValueError('DP未匹配已核对40+24N布局：' + str(path))
    for record_index in range(start_record, min(signal_count, start_record + record_limit)):
        offset_bytes = native['dp_header_bytes'] + record_index * signal_structure.size
        signal = read_window(path, offset_bytes, signal_structure.size)
        frequency, bandwidth, level, angle, offset_ms, dwell_ms, occupancy, flag, signal_type, reserved = signal_structure.unpack(signal)
        yield {'record_index': record_index, 'record_kind': 'BearingObservationCandidate',
               'station_id': str(device_id), 'device_task_id': str(task_id),
               'time_ns': str((time_ms + offset_ms) * native['milliseconds_to_nanoseconds']),
               'frequency_hz': frequency, 'bandwidth_hz': bandwidth,
               'longitude_deg': longitude / native['coordinate_divisor'],
               'latitude_deg': latitude / native['coordinate_divisor'],
               'altitude_m': altitude / native['dp_altitude_divisor'],
               'device_angle_deg': angle / native['angle_divisor'],
               'received_level_dbuv': level / native['level_divisor'], 'device_dwell_ms': dwell_ms,
               'device_occupancy_percent': occupancy, 'source_identity': None,
               'quality': int(Quality.TIME_UNCERTAIN | Quality.UNCALIBRATED | Quality.IDENTITY_UNCERTAIN | Quality.UNSUPPORTED),
               'time_basis': 'device_epoch_milliseconds_nominal',
               'limitations': ['设备占用率不替代3dB重新判决', '文档DP经纬度写double，实测布局为int32；该候选未用于自动定位', '角参考/绝对航向尚未核实'],
               'evidence': window_evidence(path, offset_bytes, signal),
               'header_evidence': window_evidence(path, 0, payload), 'total_records': signal_count}


def shr_header(path: Path) -> dict:
    """校验SHR2结构及长度；返回Hz/原生量定义，不推断dBV/m或驻留。
    
    依据：docs/workbench_stage1.md 第3节。"""
    native = settings()['algorithm']['native']
    structure = struct.Struct(native['shr_file_struct'])
    payload = read_window(path, 0, structure.size)
    unpacked = structure.unpack(payload)
    if unpacked[0] != native['shr_magic'] or unpacked[1] != native['shr_version']:
        raise ValueError('SHR签名或版本不符，当前仅支持已核对SHR2：' + str(path))
    header = {name: unpacked[index] for name, index in native['shr_header_fields'].items()}
    if not 0 < header['bins'] <= native['shr_maximum_bins'] or not 0 < header['sweep_count'] <= native['shr_maximum_sweeps']:
        raise ValueError('SHR频点或扫描数超出配置限制：' + str(path))
    if not np.isfinite([header['first_hz'], header['step_hz'], header['rbw_hz']]).all() or header['step_hz'] <= 0:
        raise ValueError('SHR频率定义非法：' + str(path))
    header['sweep_header_bytes'] = struct.calcsize(native['shr_sweep_struct'])
    header['values_bytes'] = header['bins'] * np.dtype(native['shr_sample_dtype']).itemsize
    header['sweep_bytes'] = header['sweep_header_bytes'] + header['values_bytes']
    if header['data_offset'] < structure.size or header['data_offset'] + header['sweep_count'] * header['sweep_bytes'] != path.stat().st_size:
        raise ValueError('SHR声明长度或数据偏移与原件不符：' + str(path))
    header['header_evidence'] = window_evidence(path, 0, payload)
    return header


def spectrum_sweeps(path: Path, start_record: int, record_limit: int) -> Iterator[dict]:
    """原地读取指定SHR扫描；仅返回有界显示采样，不把原生读数当物理场强。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为SHR原件；start_record为0起始扫描号；record_limit为最多扫描数。
    返回：原生扫描记录迭代器，频率Hz、时间UTC纳秒字符串及有界显示采样。
    质量：UNCALIBRATED表示未转为场强，INVALID表示溢出或非有限样本。"""
    native = settings()['algorithm']['native']
    header = shr_header(path)
    maximum_points = settings()['algorithm']['resource']['plot_maximum_points']
    for record_index in range(start_record, min(header['sweep_count'], start_record + record_limit)):
        offset_bytes = header['data_offset'] + record_index * header['sweep_bytes']
        payload = read_window(path, offset_bytes, header['sweep_bytes'])
        time_ms, latitude, longitude, altitude_m, overflow, reserved = struct.unpack_from(native['shr_sweep_struct'], payload)
        values = np.frombuffer(payload, dtype=native['shr_sample_dtype'], offset=header['sweep_header_bytes'])
        stride = max(1, int(np.ceil(header['bins'] / maximum_points)))
        indices = np.arange(0, header['bins'], stride)
        yield {'record_index': record_index, 'record_kind': 'SpectrumSweep',
               'time_ns': str(time_ms * native['milliseconds_to_nanoseconds']),
               'longitude_deg': longitude, 'latitude_deg': latitude, 'altitude_m': altitude_m,
               'frequency_hz': header['center_hz'], 'rbw_hz': header['rbw_hz'],
               'native_scale_code': header['scale_code'], 'value_unit': 'SHR_native_scale',
               'frequency_sample_hz': (header['first_hz'] + indices * header['step_hz']).tolist(),
               'received_native_values': values[indices].tolist(), 'adc_overflow': bool(overflow),
               'quality': int(Quality.UNCALIBRATED | (Quality.INVALID if overflow or not np.isfinite(values).all() else Quality.VALID)),
               'limitations': ['SHR原生读数不等于已校准场强', '扫描时刻不等于逐频点驻留；显示采样不用于占用评分'],
               'evidence': window_evidence(path, offset_bytes, payload), 'total_records': header['sweep_count']}
