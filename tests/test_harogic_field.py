import os
"""真实源2WAV和源4DP验证：逐包标定、Parseval、接收坐标、工程时轴和质量准入。

不生成测量或仿真场景；解析解/不变量只用于单元断言，不导入平台数据。
"""
from pathlib import Path
import struct

import numpy as np
import pytest

from emr.common import Quality, to_ns
from emr.workbench.harogic_wav import wav_metadata, packet_metadata, riff_chunks
from emr.workbench.harogic_field import voltage_window, voltage_psd, field_spectrum_frames
from emr.workbench.binary_readers import bearing_records
from emr.calculation.field_receiver import expand_dp_receiver, bind_receiver
from emr.calculation.field_assumptions import align_receiver_time, apply_height_assumption
from emr.calculation.field_frequency import received_band_observation
from emr.calculation.api import validate_options

RAW_ROOT = (Path(os.environ.get('EMR_TEST_RAW_ROOT', str(Path(__file__).parent / 'real_data'))))
WAVE_FILES = list((RAW_ROOT / '数据源2').glob('**/0046_20260828_144500.part1.iq.wav'))
DP_FILES = list((RAW_ROOT / '数据源4').glob('**/20260828144504.dp'))
pytestmark = pytest.mark.skipif(not WAVE_FILES or not DP_FILES, reason='缺G盘真实原件，不生成替代数据')


def test_real_wav_has_vendor_chunks_gnss_and_no_measured_antenna_height():
    observation = next(field_spectrum_frames(WAVE_FILES[0], 0, 1))
    assert {'prof', 'trig', 'data'} <= riff_chunks(WAVE_FILES[0]).keys()
    assert observation['longitude_deg'] == pytest.approx(113.507538, abs=0.000002)
    assert observation['latitude_deg'] == pytest.approx(31.849094, abs=0.000002)
    assert observation['raw_altitude_m'] is None
    assert int(observation['time_ns']) == to_ns('2026-08-28T06:45:00Z')
    assert observation['quality'] & Quality.TIME_UNCERTAIN


def test_real_packet_boundary_uses_each_packet_voltage_scale_without_adc_division():
    information = wav_metadata(WAVE_FILES[0])
    packet_samples = information['vendor_profile']['PacketSamples']
    voltage, packets, evidence = voltage_window(WAVE_FILES[0], information, packet_samples - 1, 2)
    with WAVE_FILES[0].open('rb') as stream:
        stream.seek(evidence['byte_offset'])
        quadrature_first, in_phase_first, quadrature_second, in_phase_second = struct.unpack('<hhhh', stream.read(8))
    assert voltage[0] == pytest.approx(complex(in_phase_first, quadrature_first) * packets[0]['scale_to_volt_per_code'])
    assert voltage[1] == pytest.approx(complex(in_phase_second, quadrature_second) * packets[1]['scale_to_volt_per_code'])
    assert [row['packet_index'] for row in packets] == [0, 1]


def test_welch_integral_matches_independent_windowed_voltage_energy_on_actual_samples():
    information = wav_metadata(WAVE_FILES[0])
    voltage, _, _ = voltage_window(WAVE_FILES[0], information, 0, 16384)
    edges, density = voltage_psd(voltage, information['vendor_profile']['IQSampleRate'], 800e6)
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(8192) / 8192)
    segment_energy = [np.sum(np.abs(voltage[start:start + 8192]) ** 2 * window ** 2) / np.sum(window ** 2)
                      for start in (0, 4096, 8192)]
    expected_mw = np.mean(segment_energy) * 1000 / 50
    assert np.dot(density, np.diff(edges)) == pytest.approx(expected_mw, rel=1e-10)


def test_real_wav_band_integration_is_physical_power_and_rejects_outside_if():
    frame = next(field_spectrum_frames(WAVE_FILES[0], 0, 1))
    target = {'frequency_low_hz': 799962500, 'frequency_high_hz': 800037500}
    receiver = received_band_observation(frame, target)
    edges = frame['frequency_edges_hz']
    widths = np.maximum(0, np.minimum(edges[1:], target['frequency_high_hz']) - np.maximum(edges[:-1], target['frequency_low_hz']))
    assert receiver['value'] == pytest.approx(10 * np.log10(np.dot(widths, frame['psd_linear_per_hz'])))
    assert receiver['unit'] == 'dBm'
    with pytest.raises(ValueError, match='覆盖不完整'):
        received_band_observation(frame, {'frequency_low_hz': 785e6, 'frequency_high_hz': 815e6})


def actual_dp_receiver():
    """读取真实DP首条并附正式输入层要求的证据标识。"""
    parent = next(bearing_records(DP_FILES[0], 0, 1))
    return expand_dp_receiver({**parent, 'observation_id': 'real-first', 'source_file_id': 'actual-dp'})


def test_filename_time_alignment_preserves_raw_clock_and_record_offset():
    receiver = actual_dp_receiver()
    aligned = align_receiver_time(receiver, {'field_time_alignment': 'filename_engineering', 'field_calibration_mode': 'engineering'})
    assert aligned['original_raw_time_ns'] == receiver['raw_time_ns']
    assert int(aligned['raw_time_ns']) - int(receiver['raw_time_ns']) == -8 * 3600 * 10**9
    with DP_FILES[0].open('rb') as stream:
        stream.seek(40)
        signal_offset_ms = struct.unpack('<QIhHHHBBBB', stream.read(24))[4]
    assert int(aligned['raw_time_ns']) == to_ns('2026-08-28T06:45:04Z') + signal_offset_ms * 10**6
    assert aligned['time_alignment']['verified'] is False


def test_common_agl_is_explicit_preserves_raw_altitude_and_unknown_spatial_height():
    receiver = actual_dp_receiver()
    converted, _ = bind_receiver(receiver, {}, 'engineering')
    assumed = apply_height_assumption(converted, {'field_height_policy': 'engineering_common_agl', 'field_calibration_mode': 'engineering'})
    assert assumed['raw_altitude_m'] == receiver['raw_altitude_m']
    assert assumed['position_enu_m'][2] is None
    assert assumed['height_datum'] == 'AGL_assumed'
    assert assumed['engineering_height_stratum'] != converted['engineering_height_stratum']


def test_binding_never_clears_invalid_receiver_quality():
    receiver = actual_dp_receiver()
    converted, _ = bind_receiver({**receiver, 'quality': int(Quality.INVALID)}, {}, 'engineering')
    assert converted['quality'] & Quality.INVALID


def test_real_audio_wav_is_rejected_instead_of_assumed_iq():
    audio = next((RAW_ROOT / '数据源1').glob('**/AUDIOREC*.wav'))
    with pytest.raises(ValueError, match='缺少HAROGIC'):
        wav_metadata(audio)


def test_real_inconsistent_packet_count_is_rejected_without_truncation():
    inconsistent = next((RAW_ROOT / '数据源2').glob('**/001c_20260827_192912.part1.iq.wav'))
    with pytest.raises(ValueError, match='实际包.*声明包'):
        wav_metadata(inconsistent)


@pytest.mark.parametrize('option,value', [('field_time_alignment', 'filename_engineering'), ('field_height_policy', 'engineering_common_agl')])
def test_competition_and_strict_modes_reject_engineering_alignment_policies(option, value):
    with pytest.raises(ValueError, match='工程诊断'):
        validate_options({option: value, 'field_calibration_mode': 'strict'})
    with pytest.raises(ValueError, match='工程诊断'):
        validate_options({option: value, 'field_calibration_mode': 'engineering', 'analysis_profile': 'competition'})
