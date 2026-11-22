"""只读真实IQ的背景敏感性诊断。输入冻结运行，输出平滑/参考/噪声扰动下的占用变化。

审查S02/S03；固定3dB规则，不调整已发布判决、不创建监测数据，不输出噪声认证结论。
"""
from collections import defaultdict
import time
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

from ..common import BUILD_ID, Quality, digest
from ..workbench.contracts import OccupancyState, settings
from ..workbench.runner import atomic_json
from .background import apply_background
from .configuration import parameters, rules
from .inputs import source_observations, source_record_range
from .occupancy import frame_arrays, integrate_channel, interval_summary
from .storage import load_array


def reference_variants(store, profile: dict, diagnostic: dict) -> list[dict]:
    """产生有标记的噪声模型扰动，mW/Hz；±dB是工程压力测试，不是已标定不确定度。"""
    frequencies = load_array(profile['arrays']['frequency_hz'], store.data)
    measured = load_array(profile['arrays']['background_density'], store.data)
    variants = []
    for smoothing_bins in diagnostic['sensitivity_smoothing_bins']:
        density = median_filter(measured, size=smoothing_bins, mode='nearest')
        for offset_db in diagnostic['sensitivity_noise_offsets_db']:
            variants.append({'key': f"{profile['profile_id']}:{smoothing_bins}:{offset_db}",
                'profile_id': profile['profile_id'], 'relative_path': profile['relative_path'],
                'smoothing_bins': smoothing_bins, 'noise_offset_db': offset_db,
                'smoothing_nominal_width_hz': smoothing_bins * profile['metadata']['step_hz'],
                'frequency_hz': frequencies,
                'density': density * 10 ** (offset_db / parameters()['logarithmic_power_factor'])})
    return variants


def background_stability(store, profile: dict, diagnostic: dict) -> dict:
    """扫描带均值的dB分位数与相邻变化；仅描述混合环境背景，不认证纯噪声或平稳性。"""
    path = Path(profile['arrays']['background_density']['uri']).parent/'sweeps.npy'
    if digest(path) != profile['raw_sweeps_sha256']:
        raise ValueError('背景扫描SHA不一致，拒绝稳定性诊断')
    scans = np.load(path, mmap_mode='r', allow_pickle=False)
    valid_rows = np.isfinite(scans).all(axis=1)
    levels_db = parameters()['logarithmic_power_factor'] * np.log10(np.mean(scans[valid_rows], axis=1))
    scans._mmap.close()
    quantiles = diagnostic['stability_quantiles']
    return {'profile_id': profile['profile_id'], 'scan_count': profile['scan_count'],
        'valid_scan_count': int(valid_rows.sum()), 'invalid_scan_count': int((~valid_rows).sum()),
        'band_mean_density_unit': 'dB(mW/Hz)', 'quantile_probabilities': quantiles,
        'band_mean_density_quantiles_db': np.quantile(levels_db, quantiles).tolist(),
        'first_last_band_mean_difference_db': float(levels_db[-1]-levels_db[0]),
        'adjacent_valid_scan_maximum_change_db': float(np.max(np.abs(np.diff(levels_db)))) if len(levels_db)>1 else None,
        'stability_verdict': 'unverified_environment_contains_signals_and_invalid_scan_gaps'}


def _collect_variant_decisions(store, run: dict, channels: dict, variants_by_source: dict) -> tuple[dict, int]:
    """逐帧读取同单位PSD并收集有界判决；只保留区间和状态，不保存全部IQ/PSD。"""
    configuration = run['config']
    decisions = defaultdict(list)
    frame_count = decision_count = 0
    for source in configuration['sources']:
        if source['id'] not in variants_by_source:
            continue
        first, count = source_record_range(source, configuration['sources'], configuration)
        for observation in source_observations(source, configuration['sources'], configuration, first, count):
            apply_background(store, run, observation)
            edges, signal, _, valid, _ = frame_arrays(observation)
            station = observation['station_id']
            centers = (edges[:-1] + edges[1:]) / 2
            frame_count += 1
            for variant in variants_by_source[source['id']]:
                noise = np.interp(centers, variant['frequency_hz'], variant['density'], left=np.nan, right=np.nan)
                for (station_id, channel_id), channel in channels.items():
                    if station_id != station:
                        continue
                    answer = integrate_channel(signal, noise, edges, valid, channel['frequency_low_hz'], channel['frequency_high_hz'])
                    # 与原帧准入一致：时间不确定/无效不参与有效分母
                    if observation.get('quality', 0) & int(Quality.MISSING | Quality.INVALID | Quality.TIME_UNCERTAIN):
                        answer['state'] = OccupancyState.INVALID
                    if np.max(np.diff(edges)) > channel['frequency_high_hz']-channel['frequency_low_hz']:
                        answer['state'] = OccupancyState.INVALID
                    decisions[(variant['key'], station, channel_id)].append({
                        'start_ns': observation['time_ns'], 'end_ns': observation['end_ns'], 'state': answer['state']})
                    decision_count += 1
                    if decision_count > parameters()['maximum_decisions']:
                        raise ValueError('敏感性诊断超过判决资源上限，请缩小原任务范围')
    return decisions, frame_count


def _compare_channels(channels: dict, all_variants: dict, decisions: dict, result: dict, frozen: dict, diagnostic: dict) -> list[dict]:
    """按真实区间去重，并要求原配置精确复现基线；返回每信道的模型敏感性而非准确率。"""
    output_channels = []
    for (station, channel_id), original in channels.items():
        comparisons = []
        for variant_key, variant in all_variants.items():
            summary, _ = interval_summary(decisions[(variant_key, station, channel_id)], int(result['window_start_ns']), int(result['window_end_ns']))
            if summary['valid_s']:
                comparisons.append({**{key: value for key, value in variant.items() if key not in ('frequency_hz', 'density')}, **summary})
        ratios = [row['channel_occupancy_ratio'] for row in comparisons]
        span = max(ratios) - min(ratios) if ratios else None
        selected_profiles = {match['profile_id'] for match in result['background_reference']['matches'] if match.get('profile_id')}
        baselines = [row for row in comparisons if row['profile_id'] in selected_profiles and row['smoothing_bins']==frozen['algorithm']['calculation']['background']['smoothing_bins'] and row['noise_offset_db']==0]
        if len(baselines) != 1 or abs(baselines[0]['channel_occupancy_ratio']-original['channel_occupancy_ratio']) > diagnostic['sensitivity_ratio_tolerance']:
            raise ValueError('原背景配置重算未复现历史判决，不能发布敏感性结论：'+channel_id)
        sensitivity_state = 'unavailable'
        if span is not None:
            sensitivity_state = 'stable_under_tested_models'
            if span > diagnostic['sensitivity_ratio_tolerance']:
                sensitivity_state = 'sensitive'
        smoothing_ratios = [row['channel_occupancy_ratio'] for row in comparisons if row['noise_offset_db']==0]
        output_channels.append({**{key:original[key] for key in ('station_id','channel_id','frequency_low_hz','frequency_high_hz','channel_occupancy_ratio')},
            'minimum_ratio': min(ratios) if ratios else None, 'maximum_ratio': max(ratios) if ratios else None,
            'smoothing_only_ratio_span': max(smoothing_ratios)-min(smoothing_ratios) if smoothing_ratios else None,
            'sensitivity_state': sensitivity_state,
            'comparisons': comparisons})
    return output_channels


def calculate_sensitivity(store, run_id: str) -> dict:
    """按块重读原IQ，重复/重叠仍按区间求并集。输出JSON诊断路径，不覆盖原运行。"""
    run = store.run(run_id)
    if run['status'] not in ('succeeded', 'partial') or run['config']['task_kind'] != 'occupancy':
        raise ValueError('敏感性诊断仅适用于已发布占用版本')
    configuration = run['config']
    frozen = configuration['effective_settings']
    if frozen['algorithm']['iq'] != settings()['algorithm']['iq'] or frozen['rules']['occupancy'] != rules()['occupancy']:
        raise ValueError('IQ或占用规则与冻结版本不同，须使用原依赖版本诊断')
    result = store.result(run_id)
    if len(result['background_reference']['matches']) != 1 or len({row['station_id'] for row in result['summaries']}) != 1:
        raise ValueError('此诊断入口一次支持单IQ、单测站；多文件须逐输入建立独立版本，避免不同参考模型覆盖混用')
    started = time.perf_counter()
    diagnostic = parameters()['background']
    run['_background_state'] = result['background_reference']
    channels = {(row['station_id'], row['channel_id']): row for row in result['summaries']}
    profiles = {row['profile_id']: row for row in result['background_reference']['profiles']}
    variants_by_source = {}
    all_variants = {}
    for match in result['background_reference']['matches']:
        eligible = [row['profile_id'] for row in match['comparisons'] if not row['rejections']]
        variants = [variant for identifier in eligible for variant in reference_variants(store, profiles[identifier], diagnostic)]
        variants_by_source[match['iq_source_file_id']] = variants
        all_variants.update({variant['key']: variant for variant in variants})
    if not all_variants:
        raise ValueError('没有符合原匹配条件的背景；不得使用已拒绝或未来背景完成诊断')
    decisions, frame_count = _collect_variant_decisions(store, run, channels, variants_by_source)
    output_channels = _compare_channels(channels, all_variants, decisions, result, frozen, diagnostic)
    report = {'run_id': run_id, 'build_id': BUILD_ID, 'parent_result_sha256': digest(Path(run['result_path'])/'result.json'),
        'frame_count': frame_count, 'threshold_db': rules()['occupancy']['threshold_db'], 'diagnostic_configuration': diagnostic,
        'eligible_profile_count': len({variant['profile_id'] for variant in all_variants.values()}),
        'variant_count': len(all_variants), 'wall_time_s': time.perf_counter()-started,
        'sensitive_channel_count': sum(row['sensitivity_state']=='sensitive' for row in output_channels),
        'channel_count': len(output_channels), 'channels': output_channels,
        'smoothing_sensitive_channel_count': sum((row['smoothing_only_ratio_span'] or 0)>diagnostic['sensitivity_ratio_tolerance'] for row in output_channels),
        'background_stability': [background_stability(store, profiles[identifier], diagnostic) for identifier in sorted({variant['profile_id'] for variant in all_variants.values()})],
        'interpretation': '仅所测模型下的判决稳定性；不是准确率、纯噪声认证或已标定置信界限。只有一个合格背景时不能进行跨合格文件对照。'}
    target = store.data/'reports'/'occupancy_sensitivity'/(run_id+'.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(target, report)
    return report
