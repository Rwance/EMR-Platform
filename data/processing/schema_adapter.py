"""方案示意频谱格式到计算格式的显式适配：dB PSD转同单位线性PSD。

仅处理方案第8章已定义的字段，不猜设备私有格式或未声明单位，不读取评分参考。
"""
import numpy as np

from .configuration import parameters


def adapt_spectrum_schema(record: dict, kind: str | None) -> dict:
    """接受SpectrumFrame的start/end/freq_edges_hz/psd别名；输出Hz/ns及线性PSD。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if (record.get('record_kind') or kind) != 'SpectrumFrame':
        return record
    adapted = dict(record)
    aliases = {'frame_id': 'observation_id', 'start': 'time_ns', 'start_ns': 'time_ns', 'end': 'end_ns', 'freq_edges_hz': 'frequency_edges_hz'}
    for original, canonical in aliases.items():
        if original in record and canonical not in adapted:
            adapted[canonical] = record[original]
    if 'psd' not in record:
        return adapted
    units = {'dBm/Hz': 'mW/Hz', 'dBW/Hz': 'W/Hz', 'dB(digital_amplitude_squared/Hz)': 'digital_amplitude_squared/Hz'}
    if record.get('unit') not in units:
        raise ValueError('方案psd字段需声明dB PSD单位；线性输入使用psd_linear_per_hz及psd_unit')
    adapted['psd_unit'] = units[record['unit']]
    factor = parameters()['logarithmic_power_factor']
    adapted['psd_linear_per_hz'] = (10 ** (np.asarray(record['psd'], float) / factor)).tolist()
    if 'noise_psd' in record:
        if record.get('noise_unit', record['unit']) != record['unit']:
            raise ValueError('信号与噪声dB PSD单位不同，不能直接判决')
        adapted['noise_linear_per_hz'] = (10 ** (np.asarray(record['noise_psd'], float) / factor)).tolist()
        adapted['noise_unit'] = adapted['psd_unit']
    return adapted
