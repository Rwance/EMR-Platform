"""占用结果的可解释边界。输入冻结统计与背景元数据，输出覆盖界限和参考质量摘要。

专家审查S01–S04；不重算历史判决，不将背景设置匹配解释成噪声认证。
"""
def window_occupancy_bounds(summary: dict) -> dict:
    """以秒为输入，返回未观测任意占用时的确定性上下界；不是抽样置信区间。"""
    window_s = summary['window_s']
    if window_s <= 0:
        return {'window_occupancy_lower_bound': None, 'window_occupancy_upper_bound': None}
    occupied_s = summary['occupied_s']
    unknown_s = max(0, window_s - summary['valid_s'])
    return {'window_occupancy_lower_bound': occupied_s / window_s,
            'window_occupancy_upper_bound': min(1, (occupied_s + unknown_s) / window_s)}


def build_observation_scope(result: dict, configuration: dict) -> dict:
    """返回Hz频带/测站范围及逐背景扫描质量；缺失设备链证据保持未验证。审查S01–S04。"""
    background = result.get('background_reference', {})
    profiles = {row['profile_id']: row for row in background.get('profiles', [])}
    matches = []
    frozen_background = configuration.get('effective_settings', {}).get('algorithm', {}).get('calculation', {}).get('background', {})
    smoothing_bins = frozen_background.get('smoothing_bins')
    for match in background.get('matches', []):
        profile = profiles.get(match.get('profile_id'), {})
        metadata = profile.get('metadata', {})
        matches.append({**match, 'settings_match_status': match['status'],
            'noise_comparability_status': 'unverified',
            'valid_scan_count': profile.get('valid_scan_count'),
            'invalid_scan_count': profile.get('invalid_scan_count'),
            'scan_count': profile.get('scan_count'), 'step_hz': metadata.get('step_hz'),
            'rbw_hz': metadata.get('rbw_hz'), 'smoothing_bins': smoothing_bins,
            'smoothing_nominal_width_hz': metadata['step_hz'] * smoothing_bins if metadata.get('step_hz') and smoothing_bins else None,
            'receiver_bandwidth_hz': profile.get('target_bandwidth_hz')})
    summaries = result.get('summaries', [])
    return {'station_ids': sorted({row['station_id'] for row in summaries}),
        'analysis_frequency_low_hz': min((row['frequency_low_hz'] for row in summaries), default=None),
        'analysis_frequency_high_hz': max((row['frequency_high_hz'] for row in summaries), default=None),
        'receiver_bandwidths_hz': sorted({row['receiver_bandwidth_hz'] for row in matches if row['receiver_bandwidth_hz']}),
        'receiver_frequency_ranges': [{'profile_id': row['profile_id'],
            'frequency_low_hz': row['target_center_hz']-row['target_bandwidth_hz']/2,
            'frequency_high_hz': row['target_center_hz']+row['target_bandwidth_hz']/2,
            'basis': 'instrument_IFBandwidth_declaration_not_passband_calibration'}
            for row in profiles.values() if row['profile_id'] in {match.get('profile_id') for match in matches}],
        'valid_passband': '需按原始帧IFBandwidth及有效掩码核查；接收带宽不等于全带有效',
        'formal_evaluation_band': {key: configuration.get('options', {}).get(key) for key in ('frequency_low_hz', 'frequency_high_hz')},
        'formal_evaluation_status': '未由独立源级基准验证',
        'backgrounds': matches,
        'bounds_definition': '在有效观测判决正确的条件下，未观测和不可判时段允许任意占用；确定性界限，不是置信区间',
        'statistic_scope': '所列测站与已定义信道；不代表接收全带、区域或辐射源总体'}
