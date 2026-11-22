"""从实测SHR提取有界频率片段及背景噪声底；输出.npy与可恢复证据。

读取发射前/任务中两类原件，按配置统计，不读取评估真值，不将整个环境背景当纯噪声。
单位转换依据Spike噪声标记公式；NBW字段解释及场景平稳性仍标未现场验证。方案第5、8章。
"""
import hashlib
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

from ..common import config_hash, digest, read_json
from ..shr import header, SWEEP
from ..workbench.reader import read_window
from ..workbench.runner import atomic_json, check_run_control
from .configuration import parameters, nanoseconds_per_second
from .inputs import validate_file
from .storage import store_array, load_array


def background_parameters() -> dict:
    """返回SHR统计/资源参数；数值为工程初值，不是已标定现场效果。方案第5章。"""
    return parameters()['background']


def profile_window(metadata: dict, center_hz: float, bandwidth_hz: float) -> tuple[int, int]:
    """以IQ有效带宽加平滑边界选择SHR列，Hz→0起始索引；不外推。方案第5章。"""
    margin_hz = background_parameters()['smoothing_bins'] * metadata['step_hz'] / 2
    low_hz, high_hz = center_hz-bandwidth_hz/2-margin_hz, center_hz+bandwidth_hz/2+margin_hz
    first = max(0, int(np.floor((low_hz-metadata['first_hz'])/metadata['step_hz'])))
    last = min(metadata['bins'], int(np.ceil((high_hz-metadata['first_hz'])/metadata['step_hz']))+1)
    if last-first < background_parameters()['smoothing_bins']:
        raise ValueError('SHR不覆盖IQ及噪声底提取所需频率支撑')
    return first, last


def restore_profile_cursor(folder: Path, values: np.ndarray, signature: str) -> dict:
    """校验已提交扫描行的SHA后恢复游标，未提交行重写；不静默复用损坏值。方案第8章。"""
    checkpoint = folder/'checkpoint.json'
    if not checkpoint.exists():
        return {'signature': signature, 'next_scan': 0, 'chunks': [], 'scan_timestamps': [], 'invalid_scans': []}
    state = read_json(checkpoint)
    if state['signature'] != signature:
        raise ValueError('背景扫描检查点配置/来源不一致')
    for chunk in state['chunks']:
        checksum = hashlib.sha256(values[chunk['start']:chunk['end']].tobytes()).hexdigest()
        if checksum != chunk['sha256']:
            raise ValueError('背景扫描派生行校验失败')
    return state


def read_profile_rows(store, run: dict, source: dict, metadata: dict, first: int, last: int, folder: Path) -> tuple[np.ndarray, dict]:
    """原地逐扫描读取目标频率列，保存mW/Hz矩阵及每段SHA；内存受YAML预算限制。方案第5、8章。"""
    shape = (metadata['sweep_count'], last-first)
    if np.prod(shape)*np.dtype('float64').itemsize > background_parameters()['maximum_matrix_bytes']:
        raise ValueError('背景参考矩阵超过单机预算，请缩小频率范围或分批')
    signature = config_hash([run['config_hash'], source['id'], first, last])
    path = folder/'sweeps.npy'
    folder.mkdir(parents=True, exist_ok=True)
    values = np.lib.format.open_memmap(path, mode='r+' if path.exists() else 'w+', dtype='float64', shape=shape)
    state = restore_profile_cursor(folder, values, signature)
    pending_start = state['next_scan']
    raw_hasher = hashlib.sha256()
    noise_bandwidth_hz = metadata['step_hz']*metadata['window_bandwidth_bins']
    if not np.isfinite(noise_bandwidth_hz) or noise_bandwidth_hz <= 0:
        raise ValueError('SHR缺有效等效噪声带宽字段')
    for scan_index in range(state['next_scan'], metadata['sweep_count']):
        check_run_control(store, run['id'])
        offset = metadata['data_offset']+scan_index*metadata['sweep_bytes']
        raw_header = read_window(Path(source['path']), offset, SWEEP.size)
        time_ms, _, _, _, overflow, _ = SWEEP.unpack(raw_header)
        raw_values = read_window(Path(source['path']), offset+SWEEP.size+first*np.dtype('<f4').itemsize, (last-first)*np.dtype('<f4').itemsize)
        raw_hasher.update(raw_header)
        raw_hasher.update(raw_values)
        measured_dbm = np.frombuffer(raw_values, dtype='<f4').astype(float)
        invalid = bool(overflow) or not np.isfinite(measured_dbm).all()
        values[scan_index] = np.nan if invalid else 10**(measured_dbm/parameters()['logarithmic_power_factor'])/noise_bandwidth_hz
        state['scan_timestamps'].append(str(time_ms*nanoseconds_per_second()//1000))
        if invalid:
            state['invalid_scans'].append(scan_index)
        state['next_scan'] = scan_index+1
        if state['next_scan'] % background_parameters()['checkpoint_scans'] == 0 or state['next_scan'] == metadata['sweep_count']:
            values.flush()
            state['chunks'].append({'start': pending_start, 'end': state['next_scan'], 'sha256': hashlib.sha256(values[pending_start:state['next_scan']].tobytes()).hexdigest(), 'raw_selected_windows_sha256': raw_hasher.hexdigest()})
            atomic_json(folder/'checkpoint.json', state)
            pending_start = state['next_scan']
            raw_hasher = hashlib.sha256()
    validate_file(source)
    return values, state


def build_profile(store, run: dict, source: dict, role: str, center_hz: float, bandwidth_hz: float) -> dict:
    """背景实测样本→时间分位/频率中值噪声底，保留原始背景曲线以免混淆已有信号。方案第5章。"""
    metadata = header(validate_file(source))
    for name, key in (('scale_code', 'supported_scale_code'), ('detector_code', 'supported_detector_code'), ('processing_units_code', 'supported_processing_units_code'), ('decimation_type', 'supported_decimation_type'), ('decimation_detector', 'supported_decimation_detector')):
        if metadata[name] != background_parameters()[key]:
            raise ValueError('SHR噪声转换不支持此检波/单位/抽取设置：' + name)
    first, last = profile_window(metadata, center_hz, bandwidth_hz)
    key = config_hash([source['id'], first, last])[:parameters()['artifact_key_characters']]
    folder = store.data/'derived'/run['id']/'background'/key
    saved = folder/'profile.json'
    if saved.exists():
        profile = read_json(saved)
        if profile['configuration_hash'] != run['config_hash']:
            raise ValueError('背景参考版本不一致')
        for reference in profile['arrays'].values():
            load_array(reference, store.data)
        if digest(folder/'sweeps.npy') != profile['raw_sweeps_sha256']:
            raise ValueError('背景实测扫描派生矩阵校验失败')
        return profile
    values, state = read_profile_rows(store, run, source, metadata, first, last, folder)
    usable = np.flatnonzero(np.isfinite(values).all(axis=1))
    if not len(usable):
        raise ValueError('背景扫描全部溢出或无效')
    measured_density = np.quantile(values[usable], background_parameters()['time_quantile'], axis=0)
    floor_density = median_filter(measured_density, size=background_parameters()['smoothing_bins'], mode='nearest')
    # 此处独占该映射，派生统计已复制，显式关闭以免Windows恢复/导出占用文件
    values._mmap.close()
    frequencies_hz = metadata['first_hz']+np.arange(first, last)*metadata['step_hz']
    profile = {'profile_id': key, 'source_file_id': source['id'], 'relative_path': source['relative_path'], 'role': role,
               'target_center_hz': center_hz, 'target_bandwidth_hz': bandwidth_hz,
               'metadata': metadata, 'configuration_hash': run['config_hash'], 'scan_count': metadata['sweep_count'],
               'valid_scan_count': len(usable), 'invalid_scan_count': len(state['invalid_scans']),
               'start_ns': min(state['scan_timestamps']), 'end_ns': max(state['scan_timestamps']), 'unit': 'mW/Hz',
               'noise_bandwidth_hz': metadata['step_hz']*metadata['window_bandwidth_bins'],
               'arrays': {name: store_array(folder, name, array) for name, array in {'frequency_hz': frequencies_hz, 'background_density': measured_density, 'noise_floor_density': floor_density}.items()},
               'raw_sweeps_sha256': digest(folder/'sweeps.npy'), 'raw_frequency_columns': [first, last],
               'interpretation': '实测背景提取噪声底；时间统计与频率平滑含模型假设，不是纯噪声实测或现场认证'}
    atomic_json(saved, profile)
    return profile
