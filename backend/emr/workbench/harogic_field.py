"""HAROGIC便携接收机：逐包电压IQ→Welch物理PSD，保留接收GNSS与名义时轴。

输入已核对prof/trig/data WAV和帧范围，输出SpectrumFrame供场图频带积分。
不提供天线标定、不猜AbsoluteTimeStamp纪元、不把普通双声道音频视为IQ。说明书4.1—4.3。
"""
from pathlib import Path
from typing import Iterator

import numpy as np
from scipy.signal import welch

from ..common import Quality
from .contracts import settings
from .harogic_wav import format_configuration, wav_metadata, packet_metadata, filename_start_ns
from .reader import read_window, window_evidence


def voltage_window(path: Path, information: dict, sample_start: int, sample_count: int) -> tuple[np.ndarray, list[dict], dict]:
    """有界读取样本，逐包应用V/code；返回复电压V、各包缩放证据、IQ字节证据。

    样本编号从0开始；末包只读声明有效样本。设备电压缩放不能再次除以32768。
    """
    configuration = format_configuration()
    profile = information['vendor_profile']
    if sample_start < 0 or sample_count <= 0 or sample_start + sample_count > profile['StreamSamples']:
        raise ValueError('HAROGIC有效样本范围越界')
    start_bytes = information['chunks']['data']['offset_bytes'] + sample_start * information['encoded_sample_bytes']
    payload = read_window(path, start_bytes, sample_count * information['encoded_sample_bytes'])
    components = np.frombuffer(payload, dtype=information['component_dtype']).reshape(-1, configuration['component_count'])
    voltage = (components[:, configuration['in_phase_component_index']].astype(float)
               + 1j * components[:, configuration['quadrature_component_index']])
    first_packet = sample_start // profile['PacketSamples']
    last_packet = (sample_start + sample_count - 1) // profile['PacketSamples']
    packet_records = []
    for packet_index in range(first_packet, last_packet + 1):
        metadata = packet_metadata(path, information, packet_index)
        lower = max(sample_start, packet_index * profile['PacketSamples']) - sample_start
        upper = min(sample_start + sample_count, (packet_index + 1) * profile['PacketSamples']) - sample_start
        voltage[lower:upper] *= metadata['scale_to_volt_per_code']
        packet_records.append(metadata)
    return voltage, packet_records, window_evidence(path, start_bytes, payload)


def voltage_psd(voltage_v: np.ndarray, sample_rate_hz: float, center_frequency_hz: float) -> tuple[np.ndarray, np.ndarray]:
    """Hann/50% Welch密度V²/Hz→mW/Hz，50Ω及复IQ功率约定来自厂商示例。

    返回升序谱单元边界Hz和线性PSD；不含天线因子，不使用厂商FFT的窗口修正常数。
    """
    parameters = settings()['algorithm']['iq']
    segment_samples = min(parameters['welch_segment_samples'], len(voltage_v))
    offsets, density = welch(voltage_v, fs=sample_rate_hz, window=parameters['window'],
        nperseg=segment_samples, noverlap=int(segment_samples * parameters['overlap_fraction']),
        return_onesided=False, detrend=False, scaling='density')
    centers_hz = np.fft.fftshift(offsets) + center_frequency_hz
    width_hz = sample_rate_hz / segment_samples
    edges_hz = np.append(centers_hz - width_hz / 2, centers_hz[-1] + width_hz / 2)
    mw_per_watt = format_configuration()['milliwatts_per_watt']
    return edges_hz, np.fft.fftshift(density) * mw_per_watt / format_configuration()['impedance_ohm']


def field_spectrum_frames(path: Path, start_record: int, record_limit: int) -> Iterator[dict]:
    """逐帧输出端口功率谱、接收位置及证据；Hz、UTC ns字符串、mW/Hz。

    TIME_UNCERTAIN表示文件名秒级工程时轴，UNCALIBRATED表示缺接收天线链校准。
    任何包溢出为INVALID，GNSS缺失为MISSING；本函数不生成场强或补造高度。
    """
    information = wav_metadata(path)
    profile = information['vendor_profile']
    frame_samples = settings()['algorithm']['iq']['window_samples']
    total_records = (profile['StreamSamples'] + frame_samples - 1) // frame_samples
    start_ns = filename_start_ns(path, information['device_uid_hex'])
    nanoseconds = settings()['algorithm']['native']['seconds_to_nanoseconds']
    for record_index in range(start_record, min(start_record + record_limit, total_records)):
        sample_start = record_index * frame_samples
        sample_count = min(frame_samples, profile['StreamSamples'] - sample_start)
        voltage, packets, evidence = voltage_window(path, information, sample_start, sample_count)
        edges_hz, density = voltage_psd(voltage, profile['IQSampleRate'], profile['CenterFreq_Hz'])
        valid_mask = (edges_hz[:-1] >= profile['CenterFreq_Hz'] - profile['Bandwidth'] / 2) & (edges_hz[1:] <= profile['CenterFreq_Hz'] + profile['Bandwidth'] / 2)
        position = packets[len(packets) // 2]
        quality = Quality.UNCALIBRATED | Quality.TIME_UNCERTAIN
        if any(item['if_overflow'] for item in packets):
            quality |= Quality.INVALID
        if not valid_gnss(position):
            quality |= Quality.MISSING
        yield {'record_kind': 'SpectrumFrame', 'record_index': record_index, 'total_records': total_records,
            'station_id': 'harogic:' + information['device_uid_hex'], 'time_ns': str(start_ns + sample_start * nanoseconds // int(profile['IQSampleRate'])),
            'end_ns': str(start_ns + (sample_start + sample_count) * nanoseconds // int(profile['IQSampleRate'])),
            'sample_start': sample_start, 'sample_count': sample_count, 'sample_rate_hz': profile['IQSampleRate'],
            'frequency_hz': profile['CenterFreq_Hz'], 'frequency_edges_hz': edges_hz, 'psd_linear_per_hz': density,
            'psd_unit': 'mW/Hz', 'valid_mask': valid_mask, 'quality': int(quality), 'longitude_deg': position['longitude_deg'],
            'latitude_deg': position['latitude_deg'], 'geodetic_datum': 'WGS84',
            'geodetic_datum_basis': 'GNSS_WGS84_engineering_convention_not_survey_verified',
            'height_resolution_state': 'unresolved', 'raw_altitude_m': None, 'altitude_datum': 'UNSPECIFIED',
            'physical_power_basis': 'vendor_IQS_ScaleToV_per_packet_voltage_squared_over_50ohm',
            'measurement_detector': 'welch_mean_power', 'time_basis': 'filename_Asia_Shanghai_engineering',
            'time_uncertainty_s': format_configuration()['file_start_time_uncertainty_s'],
            'evidence': evidence, 'metadata_evidence': information['profile_evidence'],
            'receiver_packet_evidence': packets, 'parser_version': format_configuration()['version']}


def valid_gnss(position: dict) -> bool:
    """厂商DeviceState纬经度范围检查；零零坐标视为无定位，不赋予高度。说明书4.1。"""
    latitude = position['latitude_deg']
    longitude = position['longitude_deg']
    limits = format_configuration()
    return bool(np.isfinite([latitude, longitude]).all()
        and abs(latitude) <= limits['maximum_gnss_latitude_deg']
        and abs(longitude) <= limits['maximum_gnss_longitude_deg']
        and (latitude != 0 or longitude != 0))
