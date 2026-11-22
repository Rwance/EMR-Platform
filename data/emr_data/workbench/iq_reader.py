"""读取IQ片段及容器元数据：输入文件和窗口号，输出数字PSD或未解码原因。

仅IQ/XML已核对布局进入Welch；WAV/TXT不凭名称认定IQ。对应规范3.2.2及方案第5章。

依据：docs/workbench_stage1.md 第3节。"""
import re
import struct
from pathlib import Path
from typing import Iterator
from xml.etree import ElementTree

import numpy as np
from scipy.signal import welch

from ..common import Quality
from .contracts import settings
from .reader import read_window, window_evidence


def iq_metadata(path: Path, companion_path: Path | None = None) -> tuple[dict, dict]:
    """读取同名XML并验证cs16LE布局；返回原字段与元数据证据，不应用绝对幅度标定。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为原始.iq路径，配套XML必须同目录同名。
    返回：原始采集字段及XML字节证据；这里不声明幅度已校准。"""
    companion = companion_path or path.with_suffix('.xml')
    if not companion.is_file():
        raise ValueError('缺少同目录同名XML：' + str(companion))
    length_bytes = companion.stat().st_size
    maximum = settings()['algorithm']['resource']['xml_max_bytes']
    if not 0 < length_bytes <= maximum:
        raise ValueError('XML为空或超过配置限额：' + str(companion))
    payload = read_window(companion, 0, length_bytes)
    document = ElementTree.fromstring(payload)
    fields = {element.tag: element.text for element in document if element.tag != 'PreviewTrace'}
    if fields.get('DataType') != 'Complex Short':
        raise ValueError('IQ编码尚未核实：' + str(fields.get('DataType')))
    sample_rate_hz = float(fields['SampleRate'])
    limits = settings()['algorithm']['iq']
    if not np.isfinite(sample_rate_hz) or not limits['sample_rate_min_hz'] <= sample_rate_hz <= limits['sample_rate_max_hz']:
        raise ValueError('IQ采样率非法：' + str(path))
    sample_count = int(fields['SampleCount'])
    encoded_sample_bytes = np.dtype(limits['component_dtype']).itemsize * limits['component_count']
    if sample_count * encoded_sample_bytes != path.stat().st_size:
        raise ValueError('IQ声明样本数与文件大小不符：' + str(path))
    return fields, window_evidence(companion, 0, payload)


def iq_spectrum_frames(path: Path, start_record: int, record_limit: int, companion_path: Path | None = None) -> Iterator[dict]:
    """原地按窗口计算Welch；PSD数字幅度平方/Hz，质量标记未标定，非占用结果。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为原始IQ路径；start_record为0起始帧号；record_limit为最大帧数。
    返回：SpectrumFrame迭代器，频率Hz、时间UTC纳秒字符串、PSD数字幅度平方/Hz。
    质量：UNCALIBRATED表示无绝对幅度标定，NOISE_UNVERIFIED表示此阶段未完成噪声计算。"""
    fields, metadata_evidence = iq_metadata(path, companion_path)
    parameters = settings()['algorithm']['iq']
    frame_samples = parameters['window_samples']
    encoded_sample_bytes = np.dtype(parameters['component_dtype']).itemsize * parameters['component_count']
    sample_rate_hz = float(fields['SampleRate'])
    total_samples = int(fields['SampleCount'])
    total_records = int(np.ceil(total_samples / frame_samples))
    for record_index in range(start_record, min(total_records, start_record + record_limit)):
        sample_start = record_index * frame_samples
        sample_count = min(frame_samples, total_samples - sample_start)
        payload = read_window(path, sample_start * encoded_sample_bytes, sample_count * encoded_sample_bytes)
        components = np.frombuffer(payload, dtype=parameters['component_dtype']).reshape(-1, parameters['component_count'])
        complex_samples = (components[:, 0].astype(np.float32) + 1j * components[:, 1]) / parameters['normalization_divisor']
        segment_samples = min(parameters['welch_segment_samples'], sample_count)
        frequency_offsets, power_density = welch(complex_samples, fs=sample_rate_hz, window=parameters['window'], nperseg=segment_samples,
                                                 noverlap=int(segment_samples * parameters['overlap_fraction']), return_onesided=False, detrend=False, scaling='density')
        frequencies_hz = np.fft.fftshift(frequency_offsets) + float(fields['CenterFrequency'])
        power_density = np.fft.fftshift(power_density)
        nanoseconds_per_second = settings()['algorithm']['native']['seconds_to_nanoseconds']
        time_ns = int(fields['EpochNanos']) + sample_start * nanoseconds_per_second // int(sample_rate_hz)
        yield {'record_index': record_index, 'record_kind': 'SpectrumFrame', 'time_ns': str(time_ns),
               'end_ns': str(int(fields['EpochNanos']) + (sample_start + sample_count) * nanoseconds_per_second // int(sample_rate_hz)),
               'sample_start': sample_start, 'sample_count': sample_count, 'sample_rate_hz': sample_rate_hz,
               'station_id': 'iq:' + str(fields.get('SerialNumber', 'unknown')),
               'frequency_hz': float(fields['CenterFrequency']), 'if_bandwidth_hz': float(fields['IFBandwidth']),
               'value_unit': 'digital_amplitude_squared/Hz', 'noise_reference_method': 'not_computed_in_input_stage',
               'display_power_db_factor': parameters['power_db_factor'],
               'quality': int(Quality.UNCALIBRATED | Quality.NOISE_UNVERIFIED),
               'arrays': {'frequency_hz': frequencies_hz, 'psd': power_density},
               'metadata_evidence': metadata_evidence,
               'evidence': window_evidence(path, sample_start * encoded_sample_bytes, payload),
               'limitations': ['仅解析所选原始窗口，不代表完整文件或600秒占用结果', 'XML缩放因子尚未建立物理功率标定链'],
               'total_records': total_records}


def wav_container(path: Path) -> dict:
    """检查RIFF块并定位data；仅解析容器，双通道不证明I/Q含义。
    
    依据：docs/workbench_stage1.md 第3节。"""
    payload = read_window(path, 0, struct.calcsize('<4sI4s'))
    magic, declared_bytes, form = struct.unpack('<4sI4s', payload)
    if magic != b'RIFF' or form != b'WAVE':
        raise ValueError('不是受支持的RIFF/WAVE：' + str(path))
    offset_bytes = len(payload)
    information = {'record_index': 0, 'record_kind': 'WaveContainer', 'value_unit': 'encoded_PCM',
                   'quality': int(Quality.UNSUPPORTED | Quality.UNCALIBRATED), 'chunks': [],
                   'limitations': ['容器可读；缺厂家proff元数据解码依据，不认定两通道为I/Q、不猜中心频率或起始UTC'],
                   'evidence': window_evidence(path, 0, payload), 'total_records': 1}
    while offset_bytes + struct.calcsize('<4sI') <= path.stat().st_size:
        chunk = read_window(path, offset_bytes, struct.calcsize('<4sI'))
        chunk_name, length_bytes = struct.unpack('<4sI', chunk)
        payload_offset = offset_bytes + len(chunk)
        if payload_offset + length_bytes > path.stat().st_size:
            raise ValueError('WAV块长度超过文件末尾：' + str(path))
        information['chunks'].append({'name': chunk_name.decode('ascii', errors='replace'), 'byte_offset': payload_offset, 'length_bytes': length_bytes})
        if chunk_name == b'fmt ':
            structure = struct.Struct('<HHIIHH')
            values = structure.unpack(read_window(path, payload_offset, structure.size))
            information.update(zip(('encoding_code', 'channel_count', 'sample_rate_hz', 'byte_rate', 'block_align_bytes', 'bits_per_sample'), values))
        if chunk_name == b'data':
            break
        offset_bytes = payload_offset + length_bytes + length_bytes % 2
    return information


def text_iq_header(path: Path) -> dict:
    """只读有界文本头和样本前缀；缺采样率或配对关系时不编造复IQ。
    
    依据：docs/workbench_stage1.md 第3节。"""
    limits = settings()['algorithm']['resource']
    payload = read_window(path, 0, min(path.stat().st_size, limits['text_probe_bytes']))
    text = payload.decode('utf-8', errors='strict')
    fields = dict(re.findall(r'(\w+)\s*=\s*([^\s]+)', text.split('I_Data')[0]))
    samples = re.search(r'I_Data\s*=\s*([\s\S]*)', text)
    values = samples.group(1).split()[:limits['text_sample_values']] if samples else []
    return {'record_index': 0, 'record_kind': 'TextIQHeader', 'metadata': fields, 'i_sample_prefix': values,
            'quality': int(Quality.UNSUPPORTED | Quality.UNCALIBRATED | Quality.TIME_UNCERTAIN),
            'evidence': window_evidence(path, 0, payload), 'total_records': 1,
            'limitations': ['已识别文本IQ，采样率、时间区及I/Q配对尚未建立；有界读取不会扫描超长整行']}
