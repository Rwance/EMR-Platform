"""评分摘要的手算与缺失状态检查；不生成监测数据、发射计划或评分真值集。"""
import copy

import pytest

from emr.calculation.api import calculation_result
from emr.calculation.occupancy_scorecard import build_occupancy_scorecard
from emr.calculation.scoring import occupancy_score, combined_occupancy_credit
from emr.workbench.contracts import settings


def published_result(window_s: int = 600) -> dict:
    """仅建立摘要所需元数据，秒/纳秒因子取冻结配置，不伪造频谱。"""
    configuration = copy.deepcopy(settings())
    unit_factor = configuration['algorithm']['native']['seconds_to_nanoseconds']
    return {
        'metadata': {'configuration': {'effective_settings': configuration}},
        'window_start_ns': '0', 'window_end_ns': str(window_s * unit_factor),
        'scoring': {'score_status': 'unverified_no_reference', 'official_score': None},
    }


def cards_by_key(result: dict) -> dict:
    return {card['key']: card for card in build_occupancy_scorecard(result)['cards']}


def numerical_score() -> dict:
    """独立手算：误差0.02/0.04/0.08对应1/0.5/0.3，合计1.8；M/N为4/5。"""
    ratios = [.22, .24, .28]
    summaries = [
        {'source_id': f'identity-{index}', 'full_window_occupancy_ratio': ratio, 'window_s': 600}
        for index, ratio in enumerate(ratios)
    ]
    reference = {'records': [
        {'source_id': row['source_id'], 'channel_occupancy_ratio': .2} for row in summaries
    ]}
    scored = occupancy_score(summaries, reference)
    scored['frequency_points'] = {
        'frequency_band_credit': .8, 'valid_count': 4, 'denominator': 5,
        'official_window_supported': True,
    }
    scored['combined'] = combined_occupancy_credit(scored, scored['frequency_points'])
    return scored


def test_missing_actual_reference_keeps_all_three_cards_visible_without_zero_scores():
    result = published_result(5)
    summary = build_occupancy_scorecard(result)
    assert len(summary['cards']) == 3
    assert all(card['value'] is None for card in summary['cards'])
    assert summary['observed_window_s'] == 5
    assert summary['scoring_window_s'] == 600
    assert summary['rules_origin'] == 'run_snapshot'
    assert summary['valid_frequency_count'] is None
    assert summary['frequency_reference_count'] is None
    assert '实际占用度基准' in summary['reference_notice']


def test_scored_summary_matches_independent_arithmetic_and_preserves_raw_band_precision():
    result = published_result()
    result['scoring'] = numerical_score()
    cards = cards_by_key(result)
    assert cards['channel']['value'] == pytest.approx(1.8)
    assert cards['band']['value'] == .8
    assert cards['combined']['value'] == pytest.approx(1.3)
    assert all(card['status'] == 'calculated' for card in cards.values())
    assert result['scoring']['official_score'] is None


def test_real_zero_credit_is_displayed_as_zero_when_reference_comparison_fails():
    result = published_result()
    scoring = numerical_score()
    for row in scoring['rows']:
        row['credit'] = 0
    scoring['credit_sum'] = 0
    scoring['frequency_points'].update(frequency_band_credit=0, valid_count=0)
    scoring['combined'] = combined_occupancy_credit(scoring, scoring['frequency_points'])
    result['scoring'] = scoring
    cards = cards_by_key(result)
    assert all(card['value'] == 0 for card in cards.values())
    assert all(card['status'] == 'calculated' for card in cards.values())


def test_station_comparison_does_not_become_source_channel_score():
    result = published_result()
    scored = numerical_score()
    for row in scored['rows']:
        row.pop('source_id')
        row['station_id'] = 'receiver'
    result['scoring'] = scored
    cards = cards_by_key(result)
    assert cards['channel']['value'] is None
    assert cards['channel']['status'] == 'diagnostic_only'
    assert cards['combined']['value'] is None
    assert build_occupancy_scorecard(result)['source_reference_count'] == 0


def test_short_window_is_labeled_partial_even_if_score_payload_has_a_combined_value():
    result = published_result(5)
    result['scoring'] = numerical_score()
    cards = cards_by_key(result)
    assert cards['channel']['status'] == 'partial'
    assert cards['combined']['value'] is None


def test_missing_prediction_retains_zero_credit_and_blocks_complete_combined_score():
    result = published_result()
    scored = numerical_score()
    scored['rows'][0].update(predicted=None, credit=0)
    scored['credit_sum'] = .8
    scored['combined'] = combined_occupancy_credit(scored, scored['frequency_points'])
    result['scoring'] = scored
    cards = cards_by_key(result)
    assert cards['channel']['value'] == .8
    assert cards['channel']['status'] == 'partial'
    assert cards['combined']['value'] is None


def test_invalid_reference_is_explained_on_every_score_card():
    result = published_result()
    result['scoring'] = {'score_status': 'invalid_reference', 'reason': '参考窗口不一致'}
    cards = cards_by_key(result)
    assert all(card['value'] is None and card['status'] == 'invalid_reference' for card in cards.values())
    assert all(card['explanation'] == '参考窗口不一致' for card in cards.values())


def test_rule_labels_use_frozen_run_settings_instead_of_current_configuration():
    result = published_result()
    frozen_rules = result['metadata']['configuration']['effective_settings']['rules']
    frozen_rules['version'] = 'unit-contract-frozen-version'
    frozen_rules['occupancy']['threshold_db'] = 4
    summary = build_occupancy_scorecard(result)
    assert summary['rule_version'] == 'unit-contract-frozen-version'
    assert summary['rule_details']['threshold_db'] == 4
    assert settings()['rules']['occupancy']['threshold_db'] == 3


def test_legacy_missing_rule_snapshot_is_explicit_not_silently_current():
    result = published_result()
    result['metadata']['configuration'].pop('effective_settings')
    assert build_occupancy_scorecard(result)['rules_origin'] == 'current_config_missing_snapshot'


def test_result_query_adds_summary_without_mutating_published_result():
    result = published_result(5)
    original = copy.deepcopy(result)

    class PublishedStore:
        def run(self, run_id):
            return {'id': run_id, 'task': 'raw_compute', 'status': 'succeeded',
                    'config': {'task_kind': 'occupancy'}}

        def result(self, run_id):
            return result

    response = calculation_result('read-only-contract', store=PublishedStore())
    assert len(response['result']['occupancy_scorecard']['cards']) == 3
    assert result == original
