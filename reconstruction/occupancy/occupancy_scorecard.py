"""将占用评分结果整理为固定三项摘要，回答当前版本得了多少分、缺少什么。

输入为已发布结果及其中冻结的规则；输出仅供API和导出展示的标量摘要。
不重新判决、不生成实际占用度基准、不修改旧版本，也不换算未明确的10分制。
依据：《比测规范整理(1)》第2.2.1节，方案第5、8、9章。
"""
from typing import TypedDict

from .configuration import rules, nanoseconds_per_second


class ScoreCard(TypedDict):
    """value为评分器原始分值或null；status不是数据质量位或概率。"""

    key: str
    title: str
    value: float | None
    status: str
    explanation: str


def _card(key: str, title: str, value: float | None, status: str, explanation: str) -> ScoreCard:
    return {
        'key': key, 'title': title, 'value': value,
        'status': status, 'explanation': explanation,
    }


def _channel_card(scoring: dict, window_complete: bool) -> ScoreCard:
    rows = scoring.get('rows', [])
    if not rows:
        return _card('channel', '信道占用度得分', None, 'pending_reference',
                     '待基准对照：需要各辐射源的实际占用度基准。')
    if any(not row.get('source_id') for row in rows):
        return _card('channel', '信道占用度得分', None, 'diagnostic_only',
                     '当前仅有测站信道对照，不能替代规范要求的辐射源得分。')
    missing_count = sum(row.get('predicted') is None for row in rows)
    if missing_count or not window_complete:
        return _card('channel', '信道占用度得分', scoring.get('credit_sum'), 'partial',
                     f'已按基准累计原始得分；{missing_count}个源缺少有效预测，评估窗口及观测支持须核对。')
    return _card('channel', '信道占用度得分', scoring.get('credit_sum'), 'calculated',
                 '按全部参考辐射源累计；各源误差与得分见下方基准对照。')


def _band_card(scoring: dict) -> ScoreCard:
    frequency = scoring.get('frequency_points', {})
    denominator = frequency.get('denominator', 0)
    if not denominator:
        return _card('band', '频段占用度得分', None, 'pending_reference',
                     '待基准对照：需要预定评估频点及其实际占用度，才能确定M和N。')
    complete = frequency.get('official_window_supported', False)
    return _card('band', '频段占用度得分', frequency.get('frequency_band_credit'),
                 'calculated' if complete else 'partial',
                 f"M/N = {frequency['valid_count']}/{denominator}；"
                 + ('已满足评估窗口支持。' if complete else '当前窗口或观测覆盖不足，仅为受限对照。'))


def _combined_card(scoring: dict, channel: ScoreCard, band: ScoreCard) -> ScoreCard:
    value = scoring.get('combined', {}).get('stated_formula_unscaled')
    if value is not None and channel['status'] == band['status'] == 'calculated':
        return _card('combined', '频谱占用度分析结果', value, 'calculated',
                     '按规范原式计算；尚未换算为未明确的10分制。')
    return _card('combined', '频谱占用度分析结果', None, 'pending_conditions',
                 '待两项得分及完整评估条件具备后，按规范原式计算。')


def _rule_description(occupancy_rules: dict) -> dict:
    thresholds = occupancy_rules['error_limits']
    credits = occupancy_rules['channel_credits']
    return {
        'threshold_db': occupancy_rules['threshold_db'],
        'comparison': occupancy_rules['comparison'],
        'channel_error_steps': [
            {'error_limit': limit, 'credit': credit, 'label': f'误差 < {limit:.0%}：{credit:g}分'}
            for limit, credit in zip(thresholds, credits)
        ],
        'band_valid_error_limit': thresholds[0],
        'band_rule': f'频点误差 < {thresholds[0]:.0%}计入M，频段得分=M/N，保留两位小数',
        'channel_widths': occupancy_rules['channels'],
        'boundary_status': occupancy_rules['boundary_status'],
        'error_interpretation': '当前按占用率绝对差（百分点）比较；规范未明确相对误差口径。',
    }


def build_occupancy_scorecard(result: dict) -> dict:
    """整理三项分值、规则及缺口，不重算物理量或覆盖文件（规范2.2.1）。

    参数result为已发布占用结果，时间为UTC纳秒字符串；返回分值不带百分号，
    observed_window_s单位秒。缺基准分值为null，已有基准但未达门限的0分保留。
    结果原有quality位不变；摘要状态不代替NOISE_UNVERIFIED等质量标记。
    """
    configuration = result.get('metadata', {}).get('configuration', {})
    snapshot = configuration.get('effective_settings', {})
    frozen_rules = snapshot.get('rules')
    rule_configuration = frozen_rules if frozen_rules else rules()
    occupancy_rules = rule_configuration['occupancy']
    unit_factor = snapshot.get('algorithm', {}).get('native', {}).get('seconds_to_nanoseconds')
    if unit_factor is None:
        unit_factor = nanoseconds_per_second()
    start_ns, end_ns = result.get('window_start_ns'), result.get('window_end_ns')
    window_s = (int(end_ns) - int(start_ns)) / unit_factor if start_ns is not None and end_ns is not None else None
    scoring = result.get('scoring', {})
    channel = _channel_card(scoring, window_s == occupancy_rules['scoring_window_s'])
    band = _band_card(scoring)
    combined = _combined_card(scoring, channel, band)
    score_status = scoring.get('score_status')
    if score_status == 'invalid_reference':
        for card in (channel, band, combined):
            card.update(value=None, status='invalid_reference', explanation=scoring['reason'])
    return {
        'cards': [channel, band, combined],
        'rule_source': rule_configuration['source'],
        'rule_version': rule_configuration['version'],
        'rules_origin': 'run_snapshot' if frozen_rules else 'current_config_missing_snapshot',
        'scoring_window_s': occupancy_rules['scoring_window_s'],
        'observed_window_s': window_s,
        'source_reference_count': sum(bool(row.get('source_id')) for row in scoring.get('rows', [])),
        'frequency_reference_count': scoring.get('frequency_points', {}).get('denominator'),
        'valid_frequency_count': scoring.get('frequency_points', {}).get('valid_count'),
        'formula': f"频谱占用度分析结果 =（信道占用度得分 + 频段占用度得分）/ {occupancy_rules['stated_aggregation_divisor']:g}",
        'reference_notice': '评分规则已加载；实际占用度基准用于计算误差，不由评分门限或实测背景文件代替。',
        'score_status': score_status,
        'rule_details': _rule_description(occupancy_rules),
    }
