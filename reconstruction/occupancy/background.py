"""任务内SHR背景匹配及IQ同单位参考应用；不以文件存在代替可用性判断。

输入明确选中的背景/采集文件，输出噪声来源与拒绝原因；纯背景信号不自动当纯噪声。
默认优先同设置且不晚于IQ的任务中背景，其次发射前背景。方案第5、8章。
"""
from pathlib import Path, PurePosixPath

import numpy as np

from ..common import Quality
from ..workbench.iq_reader import iq_metadata
from ..workbench.runner import check_run_control
from .background_profiles import build_profile, background_parameters
from .configuration import parameters, nanoseconds_per_second
from .inputs import validate_file
from .background_discovery import excluded_background
from .storage import load_array


def resolve_background_roles(sources: list[dict], explicit: dict[str, str]) -> dict[str, str]:
    """识别所选文件角色，独立上传可显式指定；不扫描共享目录。方案第5、8章。"""
    identifiers = {source['id'] for source in sources}
    if not set(explicit) <= identifiers:
        raise ValueError('背景角色包含本次导入以外的文件')
    roles = {}
    for source in sources:
        if excluded_background(source['relative_path']):
            continue
        parts = PurePosixPath(source['relative_path']).parts
        role = explicit.get(source['id'])
        if source['relative_path'].lower().endswith('.shr'):
            from .background_discovery import BACKGROUND_DIRECTORIES
            directory_role = next((BACKGROUND_DIRECTORIES[name] for name in reversed(parts[:-1]) if name in BACKGROUND_DIRECTORIES), None)
            if role and directory_role and role != directory_role:
                raise ValueError('指定用途与背景采集目录不一致')
            if role in ('pre_background','task_background') and len(parts)>1 and not directory_role:
                raise ValueError('普通扫频文件不能通过用途设置改为背景')
            role = directory_role or role
            if role == 'observation':
                continue
        if role is not None:
            if role not in ('pre_background', 'task_background') or not source['relative_path'].lower().endswith('.shr'):
                raise ValueError('背景角色只接受已支持SHR及发射前/任务中两类用途')
            roles[source['id']] = role
    return roles


def iq_acquisitions(sources: list[dict]) -> list[dict]:
    """读取本次IQ/XML设置，返回Hz、参考dBm和ScaleFactor；不读取IQ大数组。方案第5章。"""
    acquisitions = []
    for source in sources:
        relative = PurePosixPath(source['relative_path'])
        if relative.suffix.lower() != '.iq':
            continue
        matches = [item for item in sources if PurePosixPath(item['relative_path']).with_suffix('').as_posix().casefold() == relative.with_suffix('').as_posix().casefold() and item['relative_path'].lower().endswith('.xml')]
        if len(matches) != 1:
            continue
        metadata, evidence = iq_metadata(validate_file(source), validate_file(matches[0]))
        acquisitions.append({'source_file_id': source['id'], 'metadata': metadata, 'metadata_evidence': evidence})
    return acquisitions


def prepare_backgrounds(store, run: dict) -> dict:
    """解析全部选中背景，错误逐文件保留；状态只含数组引用，运行缓存另存。方案第5、8章。"""
    roles = run['config'].get('background_roles', {})
    state = {'mode': 'measured_background' if roles else 'estimate_without_background', 'files': [], 'profiles': [], 'matches': []}
    if run['config']['task_kind'] != 'occupancy':
        state['mode'] = 'not_applicable'
        return state
    automatic = run["config"].get("automatic_background_candidates", {})
    if automatic:
        state["mode"] = "measured_background"
    if not roles and not automatic:
        return state
    acquisitions = iq_acquisitions(run['config']['sources'])
    seen = set()
    for acquisition in acquisitions:
        metadata = acquisition['metadata']
        for source in run['config']['sources']:
            allowed = automatic.get(acquisition['source_file_id'], roles)
            if source['id'] not in allowed:
                continue
            check_run_control(store, run['id'])
            signature = (source['id'], metadata['CenterFrequency'], metadata['IFBandwidth'])
            if signature in seen:
                continue
            seen.add(signature)
            try:
                profile = build_profile(store, run, source, roles[source['id']], float(metadata['CenterFrequency']), float(metadata['IFBandwidth']))
                state['profiles'].append(profile)
                state['files'].append({'source_file_id': source['id'], 'relative_path': source['relative_path'], 'role': roles[source['id']], 'status': 'parsed', 'profile_id': profile['profile_id'], 'valid_scans': profile['valid_scan_count']})
            except (ValueError, KeyError, OSError) as error:
                state['files'].append({'source_file_id': source['id'], 'relative_path': source['relative_path'], 'role': roles[source['id']], 'status': 'rejected', 'reason': str(error)})
    for acquisition in acquisitions:
        allowed = automatic.get(acquisition['source_file_id'], roles)
        profiles = [profile for profile in state['profiles'] if profile['source_file_id'] in allowed]
        state['matches'].append(select_background(acquisition, profiles))
    return state


def profile_rejections(profile: dict, metadata: dict) -> list[str]:
    """比较有依据的采集设置和时间，未知增益仍在限制中披露；不调平幅度。方案第5章。"""
    actual = profile['metadata']
    limits = background_parameters()
    reasons = []
    if profile['target_center_hz'] != float(metadata['CenterFrequency']) or profile['target_bandwidth_hz'] < float(metadata['IFBandwidth']):
        reasons.append('背景频率片段与IQ接收带宽不匹配')
    for name, expected in (('scale_code', limits['supported_scale_code']), ('detector_code', limits['supported_detector_code']), ('processing_units_code', limits['supported_processing_units_code']), ('decimation_type', limits['supported_decimation_type']), ('decimation_detector', limits['supported_decimation_detector'])):
        if actual[name] != expected:
            reasons.append('不支持的背景设置：' + name)
    if abs(actual['reference_level']-float(metadata['ReferenceLevel'])) > limits['reference_level_tolerance_db']:
        reasons.append('参考电平不一致，不能推定相同接收本底')
    age_s = (int(metadata['EpochNanos'])-int(profile['end_ns']))/nanoseconds_per_second()
    if age_s < 0:
        reasons.append('背景晚于IQ，本策略不使用未来背景')
    if age_s > limits['maximum_age_s']:
        reasons.append('背景超过配置时效上限')
    return reasons


def select_background(acquisition: dict, profiles: list[dict]) -> dict:
    """同设置、先前任务背景优先，其次发射前，随后按时间最近；不读取评估真值。方案第5章。"""
    metadata = acquisition['metadata']
    candidates, comparisons = [], []
    for profile in profiles:
        reasons = profile_rejections(profile, metadata)
        comparisons.append({'profile_id': profile['profile_id'], 'relative_path': profile['relative_path'], 'rejections': reasons})
        if not reasons:
            candidates.append(profile)
    chosen = min(candidates, key=lambda item: (item['role'] != 'task_background', int(metadata['EpochNanos'])-int(item['end_ns']))) if candidates else None
    return {'iq_source_file_id': acquisition['source_file_id'], 'status': 'matched' if chosen else 'unavailable',
            'selected_relative_path': chosen['relative_path'] if chosen else None, 'selected_role': chosen['role'] if chosen else None,
            'profile_id': chosen['profile_id'] if chosen else None, 'comparisons': comparisons,
            'age_s': (int(metadata['EpochNanos'])-int(chosen['end_ns']))/nanoseconds_per_second() if chosen else None,
            'scale_factor': float(metadata['ScaleFactor']), 'reference_level_dbm': float(metadata['ReferenceLevel']),
            'limitations': ['同实验选定背景；SHR未保存设备序列号，不能证明设备身份', '参考电平匹配，实际自动增益未记录', '背景噪声底含平稳性及NBW字段解释假设，未做现场噪声标定']}


def apply_background(store, run: dict, observation: dict) -> None:
    """将IQ数字PSD除ScaleFactor²转mW/Hz，与实测背景提取的密度比较；不改3dB。方案第5章。"""
    state = run.get('_background_state', {})
    if state.get('mode') != 'measured_background' or observation.get('record_kind') != 'SpectrumFrame':
        return
    match = next((item for item in state['matches'] if item['iq_source_file_id'] == observation['source_file_id']), None)
    if match is None and 'arrays' not in observation:
        return
    if match is None or match['status'] != 'matched':
        observation['quality'] |= int(Quality.INVALID | Quality.UNSUPPORTED | Quality.NOISE_UNVERIFIED)
        observation['background_reference'] = match or {'status': 'unavailable'}
        spectrum = observation.get('arrays', {}).get('psd', observation.get('psd_linear_per_hz', []))
        observation['noise_linear_per_hz'] = np.full(len(spectrum), np.nan)
        observation['noise_reference_method_override'] = 'unavailable_measured_background'
        return
    scale = match['scale_factor']
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError('IQ ScaleFactor不合法，不能与背景统一功率单位')
    profile = next(item for item in state['profiles'] if item['profile_id'] == match['profile_id'])
    cache = run.setdefault('_background_arrays', {})
    if profile['profile_id'] not in cache:
        cache[profile['profile_id']] = {name: load_array(reference, store.data) for name, reference in profile['arrays'].items()}
    arrays = cache[profile['profile_id']]
    frequencies = observation['arrays']['frequency_hz']
    observation['arrays']['psd'] = observation['arrays']['psd']/scale**2
    observation['noise_linear_per_hz'] = np.interp(frequencies, arrays['frequency_hz'], arrays['noise_floor_density'], left=np.nan, right=np.nan)
    observation['background_density_linear_per_hz'] = np.interp(frequencies, arrays['frequency_hz'], arrays['background_density'], left=np.nan, right=np.nan)
    observation['value_unit'] = 'mW/Hz'
    observation['quality'] |= int(Quality.NOISE_UNVERIFIED | Quality.ESTIMATED)
    observation['noise_reference_method_override'] = 'measured_shr_background_floor_v1'
    observation['background_reference'] = {'profile_id': profile['profile_id'], 'source_file_id': profile['source_file_id'],
                                           'relative_path': profile['relative_path'], 'role': profile['role'], 'age_s': match['age_s'],
                                           'unit': 'mW/Hz', 'scale_factor': scale, 'noise_bandwidth_hz': profile['noise_bandwidth_hz']}
