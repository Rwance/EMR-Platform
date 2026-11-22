"""帧→信道判决→区间统计→活动事件；输入线性PSD，输出标量与频点计数。

不读取参考答案、不把活动确认成源。依据规范2.2.1(1)、方案第5章。
"""
from collections import defaultdict

import numpy as np

from ..common import Quality, config_hash
from ..noise import estimate
from ..workbench.contracts import OccupancyState
from .configuration import parameters, rules, nanoseconds_per_second


def channel_definitions(lower_hz: float, upper_hz: float) -> list[dict]:
    """按规则半开区间产生完整信道，Hz；1.5—3MHz不擅自套用。
    依据：方案第5章；字段单位见docs/input_format.md。"""
    channels = []
    for specification in rules()['occupancy']['channels']:
        width_hz = specification['width_hz']
        first_hz = specification['lower_hz'] + np.ceil((max(lower_hz, specification['lower_hz']) - specification['lower_hz']) / width_hz) * width_hz
        last_hz = min(upper_hz, specification['upper_hz'])
        for low_hz in np.arange(first_hz, last_hz, width_hz):
            if low_hz + width_hz <= last_hz:
                channels.append({'channel_id': config_hash([float(low_hz), float(low_hz + width_hz)]),
                                 'frequency_low_hz': float(low_hz), 'frequency_high_hz': float(low_hz + width_hz)})
    if len(channels) > parameters()['maximum_channels']:
        raise ValueError('频率范围产生的信道数超过资源配置，请缩小范围')
    return channels


def integrate_channel(signal_linear: np.ndarray, noise_linear: np.ndarray, edges_hz: np.ndarray,
                      valid_mask: np.ndarray, lower_hz: float, upper_hz: float) -> dict:
    """同支撑线性PSD积分，Hz×幅度平方/Hz；等于3dB不占用，缺支撑为无效。
    依据：方案第5章；字段单位见docs/input_format.md。"""
    overlap_hz = np.maximum(0, np.minimum(edges_hz[1:], upper_hz) - np.maximum(edges_hz[:-1], lower_hz))
    usable = valid_mask & np.isfinite(signal_linear) & np.isfinite(noise_linear) & (noise_linear > 0) & (signal_linear >= 0)
    observed_hz = float(overlap_hz[usable].sum())
    if observed_hz == 0:
        state = OccupancyState.INVALID if overlap_hz.sum()>0 else OccupancyState.UNOBSERVED
        return {'state':state, 'signal_power_linear': None, 'noise_power_linear': None, 'covered_hz': 0}
    signal_power = float(np.dot(signal_linear[usable], overlap_hz[usable]))
    noise_power = float(np.dot(noise_linear[usable], overlap_hz[usable]))
    if not np.isclose(observed_hz, upper_hz - lower_hz,rtol=0,atol=parameters()['frequency_support_tolerance_hz']):
        state = OccupancyState.INVALID
    else:
        multiplier = 10 ** (rules()['occupancy']['threshold_db'] / parameters()['logarithmic_power_factor'])
        state = OccupancyState.OCCUPIED if signal_power > noise_power * multiplier else OccupancyState.IDLE
    return {'state': state, 'signal_power_linear': signal_power, 'noise_power_linear': noise_power, 'covered_hz': observed_hz}


def frame_arrays(observation: dict) -> tuple:
    """提取线性PSD和边界；提供噪声优先，否则显式未核验估计；不修改固定门限。
    依据：方案第5章；字段单位见docs/input_format.md。"""
    if 'arrays' in observation:
        centers_hz = observation['arrays']['frequency_hz']
        if len(centers_hz)<2:
            raise ValueError('不足两个频率采样点，不能建立频率单元边界')
        signal_linear = observation['arrays']['psd']
        spacing_hz = centers_hz[1] - centers_hz[0]
        edges_hz = np.r_[centers_hz - spacing_hz / 2, centers_hz[-1] + spacing_hz / 2]
    else:
        if observation.get('psd_unit') not in ('digital_amplitude_squared/Hz','W/Hz','mW/Hz') or observation.get('noise_unit',observation.get('psd_unit'))!=observation.get('psd_unit'):
            raise ValueError('规范频谱需显式同单位线性PSD，不接受将dB数组冒充线性值')
        edges_hz = np.asarray(observation['frequency_edges_hz'], float)
        signal_linear = np.asarray(observation['psd_linear_per_hz'], float)
        centers_hz = (edges_hz[:-1] + edges_hz[1:]) / 2
    if len(edges_hz) != len(signal_linear) + 1 or np.any(np.diff(edges_hz) <= 0):
        raise ValueError('频谱边界长度或顺序非法')
    valid_mask = np.isfinite(signal_linear) & (signal_linear >= 0)
    if 'valid_mask' in observation:
        declared_mask = np.asarray(observation['valid_mask'], bool)
        if declared_mask.shape != signal_linear.shape:
            raise ValueError('valid_mask与频谱长度不一致')
        valid_mask &= declared_mask
    if observation.get('if_bandwidth_hz'):
        valid_mask &= (edges_hz[:-1] >= observation['frequency_hz'] - observation['if_bandwidth_hz'] / 2)
        valid_mask &= (edges_hz[1:] <= observation['frequency_hz'] + observation['if_bandwidth_hz'] / 2)
    if 'noise_linear_per_hz' in observation:
        noise_linear = np.asarray(observation['noise_linear_per_hz'], float)
        method = observation.get('noise_reference_method_override', 'provided_same_unit_reference')
    else:
        noise_db, model = estimate(signal_linear, valid_mask, max(1, observation.get('sample_count', 1) / settings_segment()), parameters()['noise'])
        noise_linear = 10 ** (noise_db / parameters()['logarithmic_power_factor'])
        method = model['method']
    if len(noise_linear) != len(signal_linear):
        raise ValueError('信号和噪声频率支撑维度不一致')
    return edges_hz, signal_linear, noise_linear, valid_mask, method


def settings_segment() -> int:
    """返回已配置Welch段长，samples，用于估计有效平均次数。
    依据：方案第5章；字段单位见docs/input_format.md。"""
    from ..workbench.contracts import settings
    return settings()['algorithm']['iq']['welch_segment_samples']


def analysis_frequency_bounds(observation: dict, options: dict, edges_hz: np.ndarray) -> tuple[float, float]:
    """默认1MHz在粗信道段按完整信道对齐；显式频率范围不擅自扩大。
    依据：方案第5章，单位Hz；频率分辨率/IF支撑仍另行检查。
    """
    center_hz = observation.get('frequency_hz', (edges_hz[0]+edges_hz[-1])/2)
    width_hz = options['default_bandwidth_hz']
    lower_hz = options.get('frequency_low_hz', max(edges_hz[0], center_hz-width_hz/2))
    upper_hz = options.get('frequency_high_hz', min(edges_hz[-1], center_hz+width_hz/2))
    if 'frequency_low_hz' not in options and 'frequency_high_hz' not in options:
        for specification in rules()['occupancy']['channels']:
            if specification['lower_hz'] <= center_hz < specification['upper_hz'] and specification['width_hz'] >= width_hz:
                lower_hz = specification['lower_hz'] + np.floor((center_hz-specification['lower_hz'])/specification['width_hz'])*specification['width_hz']
                upper_hz = lower_hz + specification['width_hz']
                break
    return lower_hz, upper_hz


def decide_frame(observation: dict, options: dict) -> tuple[list[dict], dict]:
    """从一个频谱帧产生逐信道判决与频点计数，不进行身份确认。
    参数：observation含UTC纳秒支持区间、Hz边界、线性PSD及同单位噪声；options指定Hz分析范围。
    返回：四态判决列表及频点有效/占用次数，时间为ns字符串；quality为Quality位掩码。
    噪声估计标记NOISE_UNVERIFIED/ESTIMATED，绝对幅度未标定不改标dBm。
    依据：方案第5章。"""
    edges_hz, signal_linear, noise_linear, valid_mask, method = frame_arrays(observation)
    centers_hz=(edges_hz[:-1]+edges_hz[1:])/2
    if int(observation['end_ns']) <= int(observation['time_ns']):
        raise ValueError('频谱帧必须声明正长度真实支持区间[time_ns,end_ns)')
    lower_hz, upper_hz = analysis_frequency_bounds(observation, options, edges_hz)
    quality = int(observation.get('quality', 0))
    if method != 'provided_same_unit_reference':
        quality |= int(Quality.NOISE_UNVERIFIED | Quality.ESTIMATED)
    elif not observation.get('noise_reference_evidence'):
        quality |= int(Quality.NOISE_UNVERIFIED)
    invalid_bits = int(Quality.MISSING | Quality.INVALID | Quality.TIME_UNCERTAIN)
    if quality & invalid_bits:
        valid_mask[:] = False
    frame_id = config_hash([observation.get('evidence', {}).get('window_sha256') or config_hash([signal_linear.tolist(),noise_linear.tolist()]),
                            observation.get('station_id'),observation['time_ns'],observation['end_ns'],edges_hz.tolist(),
                            observation.get('value_unit',observation.get('psd_unit')),(observation.get('background_reference') or {}).get('scale_factor')])
    decisions = []
    for channel in channel_definitions(lower_hz, upper_hz):
        channel_quality = quality
        result = integrate_channel(signal_linear, noise_linear, edges_hz, valid_mask, channel['frequency_low_hz'], channel['frequency_high_hz'])
        if np.max(np.diff(edges_hz))>channel['frequency_high_hz']-channel['frequency_low_hz']:
            result['state']=OccupancyState.INVALID
            result['reason']='真实频率分辨率不足，不以补零伪造独立信道'
            channel_quality |= int(Quality.UNSUPPORTED)
        if quality & int(Quality.MISSING):
            result['state']=OccupancyState.UNOBSERVED
        decisions.append({**channel, **result, 'record_kind': 'OccupancyDecision', 'record_id': config_hash([frame_id, channel['channel_id']]),
                          'frame_id': frame_id, 'start_ns': str(observation['time_ns']), 'end_ns': str(observation['end_ns']),
                          'station_id': observation.get('station_id', observation['source_file_id']), 'quality': channel_quality,
                          'noise_reference_method': method, 'input_evidence': observation.get('evidence', {'source_file_id': observation['source_file_id']}),
                          'background_reference': observation.get('background_reference'),
                          'psd_unit': observation.get('value_unit', observation.get('psd_unit')),
                          'metadata_evidence': observation.get('metadata_evidence'), 'normalized_record_sha256': observation.get('normalized_record_sha256')})
    multiplier = 10 ** (rules()['occupancy']['threshold_db'] / parameters()['logarithmic_power_factor'])
    count_mask = valid_mask & np.isfinite(noise_linear) & (noise_linear > 0) & (centers_hz >= lower_hz) & (centers_hz < upper_hz)
    return decisions, {'frame_id': frame_id, 'station_id': observation.get('station_id', observation['source_file_id']),
                       'time_ns': observation['time_ns'], 'end_ns': observation['end_ns'],
                       'preview_arrays': {'frequency_hz': (edges_hz[:-1]+edges_hz[1:])/2, 'psd': signal_linear,
                                          'noise_psd': noise_linear, 'threshold_psd': noise_linear*multiplier,
                                          **({'background_psd': observation['background_density_linear_per_hz']} if 'background_density_linear_per_hz' in observation else {})},
                       'frequency_edges_hz': edges_hz, 'analysis_frequency_low_hz':lower_hz,'analysis_frequency_high_hz':upper_hz,
                       'valid_counts': count_mask.astype('int64'),
                       'occupied_counts': (count_mask & (signal_linear > noise_linear * multiplier)).astype('int64')}


def interval_summary(decisions: list[dict], window_start_ns: int, window_end_ns: int) -> tuple[dict, list[dict]]:
    """按真实支持区间去重，输出时间占用和覆盖，不将未观测补成空闲。
    参数：decisions为四态判决，window_start_ns/window_end_ns为UTC int64纳秒半开窗口。
    返回：occupied_s、valid_s、invalid_s、window_s及比例/时间单元；零分母返回None。
    各站同时占用只计一次；冲突保留标记，quality沿输入位集合传播。
    依据：方案第5章。"""
    boundaries = defaultdict(list)
    for index, decision in enumerate(decisions):
        start_ns = max(window_start_ns, int(decision['start_ns']))
        end_ns = min(window_end_ns, int(decision['end_ns']))
        if end_ns > start_ns:
            boundaries[start_ns].append((index, True))
            boundaries[end_ns].append((index, False))
    active = {}
    occupied_ns = valid_ns = invalid_ns = 0
    cells = []
    edges = sorted({window_start_ns, window_end_ns, *boundaries})
    for start_ns, end_ns in zip(edges, edges[1:]):
        for index, entering in boundaries[start_ns]:
            if entering:
                active[index] = decisions[index]
            else:
                active.pop(index, None)
        states = {record['state'] for record in active.values()}
        state = OccupancyState.UNOBSERVED
        if OccupancyState.OCCUPIED in states or OccupancyState.IDLE in states:
            state = OccupancyState.OCCUPIED if OccupancyState.OCCUPIED in states else OccupancyState.IDLE
            valid_ns += end_ns - start_ns
            occupied_ns += (end_ns - start_ns) * (state == OccupancyState.OCCUPIED)
        elif OccupancyState.INVALID in states:
            state = OccupancyState.INVALID
            invalid_ns += end_ns - start_ns
        cells.append({'start_ns': str(start_ns), 'end_ns': str(end_ns), 'state': state,
                      'station_ids':sorted({record.get('station_id','') for record in active.values() if record['state'] in (OccupancyState.OCCUPIED, OccupancyState.IDLE)}),
                      'quality': int(np.bitwise_or.reduce([record.get('quality', 0) for record in active.values()])) if active else int(Quality.MISSING),
                      'conflicting_observations': OccupancyState.OCCUPIED in states and OccupancyState.IDLE in states})
    window_ns = window_end_ns - window_start_ns
    return {'occupied_s': occupied_ns / nanoseconds_per_second(), 'valid_s': valid_ns / nanoseconds_per_second(),
            'invalid_s': invalid_ns / nanoseconds_per_second(), 'window_s': window_ns / nanoseconds_per_second(),
            'channel_occupancy_ratio': occupied_ns / valid_ns if valid_ns else None,
            'observation_coverage_ratio': valid_ns / window_ns if window_ns else None,
            'full_window_occupancy_ratio': occupied_ns / window_ns if window_ns and valid_ns == window_ns else None}, cells


def activity_events(cells: list[dict], station_id: str, channel: dict) -> list[dict]:
    """连续占用区间生成SignalEvent；source_id始终未确认，不因频率相同归源。
    依据：方案第5章；字段单位见docs/input_format.md。"""
    events = []
    for cell in cells:
        if cell['state'] != OccupancyState.OCCUPIED:
            continue
        if events and events[-1]['end_ns'] == cell['start_ns']:
            events[-1]['end_ns'] = cell['end_ns']
            events[-1]['quality'] |= int(cell.get('quality', 0))
        else:
            events.append({**channel, 'record_kind': 'SignalEvent', 'record_id': config_hash([station_id, channel['channel_id'], cell['start_ns']]),
                           'station_id': station_id, 'start_ns': cell['start_ns'], 'end_ns': cell['end_ns'], 'source_id': None,
                           'quality': int(Quality.IDENTITY_UNCERTAIN) | int(cell.get('quality', 0))})
    return events
