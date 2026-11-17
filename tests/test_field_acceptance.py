"""正式场强准入的手算契约检查，不生成监测数据，不向正式数据库写入记录。"""
from copy import deepcopy
import importlib.util
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest

from emr.calculation.field_acceptance import audit_field_acceptance
from emr.calculation.field_vertical import spatial_grid_definition, cell_query_position
from emr.calculation.scoring import field_score
from emr.common import digest, write_json


def acceptance_contract_case():
    """50个代数常量用于计分边界，不表示真实校准、官方指定格或现场参考。"""
    options = {
        'analysis_profile': 'competition', 'field_calibration_mode': 'strict',
        'start_ns': '0', 'end_ns': '600000000000', 'origin_lon_lat_alt': [113., 31., 100.],
        'bounds_m': [0., 0., 1000., 1000.], 'polarization': 'vertical', 'detector': 'RMS',
        'bandwidth_hz': 25000., 'field_frequency_hz': 800000000.,
        'vertical_definition': {
            'origin_height_datum': 'WGS84_ELLIPSOIDAL', 'origin_height_evidence': 'unit algebra only',
            'region_z_min_m': 0., 'region_height_m': 200., 'layer_policy': 'explicit_layers',
            'layer_heights_m': [12.], 'definition_basis': 'official',
            'definition_evidence': 'unit contract only; not a real official announcement',
        },
        'evaluation_cells': [{'cell_id': f'unit-cell-{east}', 'grid_i': east, 'grid_j': 0,
                              'z_m': 12., 'value_method': 'cell_center'} for east in range(5)],
    }
    definition = spatial_grid_definition(options, options['origin_lon_lat_alt'])
    profiles = [{'status': 'valid', 'evidence_description': 'unit contract only',
                 'measurement_definition': {'time_sync_evidence': 'unit algebra only',
                                            'clock_offset_ns': '0', 'time_uncertainty_s': 0.}}]
    slices = [{'time_ns': str(minute * 60000000000), 'frequency_hz': options['field_frequency_hz'],
               'shape': [100, 100], 'x_min_m': 0., 'y_min_m': 0., 'grid_size_m': 10.,
               'polarization': 'vertical', 'detector': 'RMS', 'bandwidth_hz': 25000.,
               'layer_z_m': 12., 'height_reference': 'ENU_UP', 'spatial_height_verified': True,
               'calibration_basis': 'provided_calibration', 'calibration_profiles': deepcopy(profiles),
               'temporal_basis': 'instantaneous', 'quality': 0} for minute in range(10)]
    records = []
    for field_slice in slices:
        for cell in options['evaluation_cells']:
            east_m, north_m, up_m = cell_query_position(cell, definition)
            records.append({**cell, 'time_ns': field_slice['time_ns'], 'frequency_hz': options['field_frequency_hz'],
                            'x_m': east_m, 'y_m': north_m, 'z_m': up_m, 'height_reference': 'ENU_UP',
                            'value_dbv_per_m': -50.})
    reference = {'reference_source_description': 'independent constant algebra; not measured truth',
                 'origin_lon_lat_alt': options['origin_lon_lat_alt'], 'grid_definition': definition,
                 'records': [{**row, 'reference_value_dbv_per_m': -50.} for row in records]}
    result = {'slices': slices, 'engineering_estimate': False,
              'competition_submission': {'grid_definition': definition, 'records': records},
              'scoring': field_score(slices, reference, lambda _: np.full((100, 100), -50.))}
    configuration = {'options': options, 'reference_file_ids': ['unit-reference']}
    return result, configuration


def test_formal_check_does_not_modify_frozen_options_or_result():
    result, configuration = acceptance_contract_case()
    before = deepcopy((result, configuration))
    report = audit_field_acceptance(result, configuration)
    assert (result, configuration) == before
    assert report['ready_for_formal_evaluation'] is True
    assert report['score_out_of_ten'] == pytest.approx(10.)
    assert report['full_credit_achieved'] is True
    assert report['official_acceptance_passed'] is None


def test_engineering_calibration_cannot_become_formal_even_with_fifty_perfect_rows():
    result, configuration = acceptance_contract_case()
    result['engineering_estimate'] = True
    report = audit_field_acceptance(result, configuration)
    assert 'measured_receiver_calibration' in report['blocking_check_ids']
    assert report['score_out_of_ten'] is None
    assert report['full_credit_achieved'] is None


@pytest.mark.parametrize('change,expected_gate', [
    ({'spatial_height_verified': False}, 'receiver_spatial_height'),
    ({'temporal_basis': 'engineering_window_quasi_static'}, 'measurement_time_basis'),
    ({'quality': 8}, 'measurement_time_basis'),
    ({'calibration_profiles': []}, 'measured_receiver_calibration'),
])
def test_unknown_height_or_time_or_calibration_blocks_formal_assessment(change, expected_gate):
    result, configuration = acceptance_contract_case()
    result['slices'][0].update(change)
    assert expected_gate in audit_field_acceptance(result, configuration)['blocking_check_ids']


def test_display_height_or_wrong_minute_cannot_replace_frozen_scoring_contract():
    result, configuration = acceptance_contract_case()
    result['competition_submission']['records'][0]['time_ns'] = '1'
    report = audit_field_acceptance(result, configuration)
    assert 'frozen_fifty_point_submission' in report['blocking_check_ids']
    assert 'independent_fifty_point_reference' in report['blocking_check_ids']


def test_missing_predictions_stay_in_fifty_point_denominator_and_cannot_reach_full_credit():
    result, configuration = acceptance_contract_case()
    scoring = result['scoring']
    scoring['rows'][0].update(predicted_dbv_per_m=None, absolute_error_db=None, credit=0)
    scoring['official_score'] = sum(row['credit'] for row in scoring['rows'])
    scoring['missing_count'] = 1
    report = audit_field_acceptance(result, configuration)
    assert report['ready_for_formal_evaluation'] is True
    assert report['provided_reference_count'] == 50
    assert report['score_out_of_ten'] == pytest.approx(9.8)
    assert report['full_credit_achieved'] is False


def test_fixed_reference_status_alone_cannot_prove_independent_reference_or_valid_score():
    result, configuration = acceptance_contract_case()
    result['scoring']['rows'][0]['credit'] = 1.
    report = audit_field_acceptance(result, configuration)
    assert 'independent_fifty_point_reference' in report['blocking_check_ids']
    assert report['score_out_of_ten'] is None
    result, configuration = acceptance_contract_case()
    configuration['reference_file_ids'] = []
    assert audit_field_acceptance(result, configuration)['ready_for_formal_evaluation'] is False


def test_empty_or_legacy_result_reports_missing_conditions_without_inventing_zero_score():
    report = audit_field_acceptance({})
    assert report['assessment_status'] == 'blocked_required_evidence'
    assert report['score_out_of_ten'] is None
    assert report['provided_reference_count'] == 0
    assert len(report['blocking_check_ids']) == 7


def test_api_check_is_read_only_and_published_audit_does_not_turn_empty_grid_into_pass(tmp_path):
    from fastapi.testclient import TestClient
    from emr.api import create_app
    from emr.calculation.jobs import publish_result

    app = create_app(tmp_path)
    with TestClient(app) as client:
        queued = app.state.store.queue('raw_compute', config={'task_kind': 'field', 'options': {}, 'sources': []})
        running = app.state.store.claim()
        assert running['id'] == queued['id']
        publish_result(app.state.store, running, {'slices': [], 'quality': 32}, perf_counter())
        frozen = tmp_path / 'runs' / queued['id'] / 'result.json'
        checksum_before = digest(frozen)
        response = client.get('/api/compute/runs/' + queued['id'])
        assert response.status_code == 200
        audit = response.json()['result']['formal_acceptance']
        assert audit['ready_for_formal_evaluation'] is False
        assert audit['official_acceptance_passed'] is None
        assert response.json()['run']['status'] == 'partial'
        assert digest(frozen) == checksum_before


def test_artifact_audit_detects_changed_result_and_rejects_missing_lock(tmp_path):
    script = Path(__file__).resolve().parents[1] / 'scripts' / 'audit_formal_field_acceptance.py'
    specification = importlib.util.spec_from_file_location('formal_field_audit_cli', script)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    folder = tmp_path / 'runs' / 'unit-lock'
    write_json(folder / 'result.json', {'unit_contract_only': True})
    assert module.verify_frozen_artifacts(folder)['verified'] is False
    write_json(folder / 'artifact_manifest.json', {'files': {'result.json': digest(folder / 'result.json')}})
    assert module.verify_frozen_artifacts(folder)['verified'] is True
    write_json(folder / 'result.json', {'unit_contract_only': False})
    report = module.verify_frozen_artifacts(folder)
    assert report['verified'] is False
    assert report['failures'][0]['reason'] == 'SHA256不一致'
