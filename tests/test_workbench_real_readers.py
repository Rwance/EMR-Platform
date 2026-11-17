import os
"""第一阶段仅使用G盘实际原始资料；隔离库只保存索引和有限派生，不生成观测。

对应实施依据S4：验证字段、读取边界、独立单位及参考隔离，不代表比赛精度验收。
"""
from pathlib import Path
import hashlib
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from emr.api import create_app
from emr.common import Quality
from emr.store import Store
from emr.workbench.adapters import task_records
from emr.workbench.binary_readers import bearing_records, location_records, spectrum_sweeps
from emr.workbench.catalog import catalog_file, initialize_catalog, register_file
from emr.workbench.contracts import settings
from emr.workbench.iq_reader import iq_spectrum_frames, wav_container
from emr.workbench.reader import read_window, source_identifier, validate_source
from emr.workbench.runner import execute_workbench, verify_manifest
from emr.workbench import runner
from emr.workbench.table_reader import csv_rows, xlsx_rows

RAW_ROOT = (Path(os.environ.get('EMR_TEST_RAW_ROOT', str(Path(__file__).parent / 'real_data'))))
IQ_PATH = RAW_ROOT / '数据源1/0828PM-1-2/800M/IQREC-08-28-26-14h53m13s402.iq'
pytestmark = pytest.mark.skipif(not IQ_PATH.exists(), reason='需要用户G盘真实资料，不生成替代数据')


@pytest.fixture(scope='module')
def actual_files():
    """查找真实来源，只定位目录不复制内容；对应S4。"""
    return {'iq': IQ_PATH, 'loc': next(RAW_ROOT.glob('数据源4/**/10000000026/20260827.LocDetailData')),
            'dp': next(RAW_ROOT.glob('数据源4/**/*.dp')), 'shr': next(RAW_ROOT.glob('数据源1/0828PM-1-2/800M/*.shr')),
            'xlsx': next(RAW_ROOT.glob('数据源4/**/*.xlsx')), 'csv': RAW_ROOT / '数据源3/RTK航迹数据.csv',
            'track': next(RAW_ROOT.glob('数据源4/**/*.TrackData')), 'wav': next(RAW_ROOT.glob('数据源2/**/*.wav'))}


def test_catalog_is_idempotent_when_file_mtime_unchanged(tmp_path):
    store = Store(tmp_path)
    initialize_catalog(store)
    assert register_file(store, '0', RAW_ROOT, IQ_PATH)
    original = catalog_file(store, source_identifier(IQ_PATH))
    assert not register_file(store, '0', RAW_ROOT, IQ_PATH)
    assert catalog_file(store, source_identifier(IQ_PATH)) == original
    assert not list(tmp_path.rglob('*.iq'))


def test_reader_rejects_changed_source_size_without_modifying_original(tmp_path):
    store = Store(tmp_path)
    initialize_catalog(store)
    register_file(store, '0', RAW_ROOT, IQ_PATH)
    source = catalog_file(store, source_identifier(IQ_PATH))
    source['size_bytes'] += 1
    with pytest.raises(ValueError, match='已变化'):
        validate_source(source)


def test_reader_rejects_out_of_bounds_and_over_budget_windows():
    with pytest.raises(ValueError, match='末尾'):
        read_window(IQ_PATH, IQ_PATH.stat().st_size, 1)
    with pytest.raises(ValueError, match='限制'):
        read_window(IQ_PATH, 0, settings()['algorithm']['resource']['single_read_max_bytes'] + 1)


def test_iq_real_psd_integral_agrees_with_direct_time_domain_power():
    observation = next(iq_spectrum_frames(IQ_PATH, 0, 1))
    native = np.frombuffer(read_window(IQ_PATH, 0, observation['sample_count'] * 4), dtype='<i2').reshape(-1, 2).astype(float)
    average_power = np.mean(np.sum(native**2, axis=1)) / settings()['algorithm']['iq']['normalization_divisor']**2
    frequencies = observation['arrays']['frequency_hz']
    integrated_power = np.sum(observation['arrays']['psd']) * (frequencies[1] - frequencies[0])
    assert integrated_power == pytest.approx(average_power, rel=0.02)
    assert observation['time_ns'] == '1787899993422993664'
    assert int(observation['end_ns']) - int(observation['time_ns']) == 10_000_000
    assert observation['quality'] & Quality.UNCALIBRATED
    assert observation['value_unit'] != 'dBm/Hz'


def test_iq_record_window_does_not_read_entire_five_second_file():
    observations = list(iq_spectrum_frames(IQ_PATH, 1, 2))
    assert [row['record_index'] for row in observations] == [1, 2]
    assert sum(row['evidence']['length_bytes'] for row in observations) < IQ_PATH.stat().st_size
    for observation in observations:
        evidence = observation['evidence']
        assert hashlib.sha256(read_window(IQ_PATH, evidence['byte_offset'], evidence['length_bytes'])).hexdigest() == evidence['window_sha256']


def test_field_loc_parser_retains_receiver_level_without_inventing_field_strength(actual_files):
    observation = next(task_records(actual_files['loc'], 'field', 0, 1))
    assert observation['record_kind'] == 'ReceiverLevelBundle'
    assert observation['quality'] & Quality.UNCALIBRATED
    assert observation['receivers']
    assert all('received_level_dbuv' in receiver for receiver in observation['receivers'])
    assert 'field_dbv_per_m' not in json.dumps(observation)


def test_trajectory_loc_parser_preserves_identity_uncertainty_and_record_stride(actual_files):
    observations = list(location_records(actual_files['loc'], 0, 2))
    assert observations[1]['evidence']['byte_offset'] - observations[0]['evidence']['byte_offset'] == 272
    assert all(row['quality'] & Quality.IDENTITY_UNCERTAIN for row in observations)
    assert all(row['source_identity'] is None for row in observations)


def test_dp_layout_conflict_is_explicit_and_device_occupancy_is_not_recomputed(actual_files):
    observation = next(bearing_records(actual_files['dp'], 0, 1))
    assert observation['quality'] & Quality.UNSUPPORTED
    assert any('double' in reason for reason in observation['limitations'])
    assert 'device_occupancy_percent' in observation
    assert 'channel_occupancy_ratio' not in observation


def test_shr_reader_preserves_native_scale_and_does_not_invent_bin_dwell(actual_files):
    observation = next(spectrum_sweeps(actual_files['shr'], 0, 1))
    assert observation['value_unit'] == 'SHR_native_scale'
    assert observation['quality'] & Quality.UNCALIBRATED
    assert len(observation['frequency_sample_hz']) <= settings()['algorithm']['resource']['plot_maximum_points']
    assert 'dwell_s' not in observation


def test_rtk_reference_is_not_a_location_fix_input(actual_files):
    observation = next(csv_rows(actual_files['csv'], 0, 1))
    assert observation['record_kind'] == 'ReferencePosition'
    assert observation['reference_only'] is True
    assert observation['time_ns'] is None
    assert observation['quality'] & Quality.TIME_UNCERTAIN


def test_xlsx_preserves_measured_dbuv_header_and_raw_time(actual_files):
    observation = next(xlsx_rows(actual_files['xlsx'], 0, 1))
    assert '幅度(dBμV)' in observation['raw_fields']
    assert observation['quality'] & Quality.UNCALIBRATED
    assert 'time_ns' not in observation


def test_unknown_trackdata_does_not_return_guessed_coordinates(actual_files):
    observation = next(task_records(actual_files['track'], 'trajectory', 0, 1))
    assert observation['quality'] & Quality.UNSUPPORTED
    assert 'longitude_deg' not in observation
    assert 'position' not in observation


def test_two_channel_wav_is_not_automatically_treated_as_iq(actual_files):
    observation = wav_container(actual_files['wav'])
    assert observation['channel_count'] == 2
    assert observation['record_kind'] == 'WaveContainer'
    assert observation['quality'] & Quality.UNSUPPORTED
    assert any(chunk['name'] == 'data' for chunk in observation['chunks'])


def test_task_api_rejects_trajectory_file_in_occupancy_workspace(tmp_path, actual_files):
    application = create_app(tmp_path)
    store = application.state.store
    register_file(store, '0', RAW_ROOT, actual_files['loc'])
    with TestClient(application) as client:
        response = client.post('/api/workbench/parses', json={'task_kind':'occupancy', 'catalog_file_ids':[source_identifier(actual_files['loc'])]})
    assert response.status_code == 422


def test_real_iq_job_publishes_only_derived_arrays_and_rejects_corruption(tmp_path):
    store = Store(tmp_path)
    initialize_catalog(store)
    register_file(store, '0', RAW_ROOT, IQ_PATH)
    identifier = source_identifier(IQ_PATH)
    run = store.queue('raw_task_input', config={'task_kind':'occupancy', 'catalog_file_ids':[identifier],
                      'start_record':0, 'record_limit':1, 'effective_settings':settings()})
    result = execute_workbench(store, run)
    assert result['files'][0]['record_count'] == 1
    assert not list(tmp_path.rglob('*.iq'))
    folder = (tmp_path / result['files'][0]['manifest_uri']).parent
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    array_file = folder / manifest['records'][0]['array_references']['psd']['uri']
    with array_file.open('r+b') as stream:
        stream.seek(-1, 2)
        original = stream.read(1)
        stream.seek(-1, 2)
        stream.write(bytes([original[0] ^ 1]))
    with pytest.raises(ValueError, match='校验失败'):
        verify_manifest(folder, manifest)


def test_real_iq_pause_then_restart_resumes_next_record_without_duplicates(tmp_path, monkeypatch):
    store = Store(tmp_path)
    initialize_catalog(store)
    register_file(store, '0', RAW_ROOT, IQ_PATH)
    identifier = source_identifier(IQ_PATH)
    run = store.queue('raw_task_input', config={'task_kind':'occupancy', 'catalog_file_ids':[identifier],
                      'start_record':0, 'record_limit':3, 'effective_settings':settings()})
    original_save = runner.save_record
    def save_first_and_pause(folder, observation):
        saved = original_save(folder, observation)
        with store.connect() as connection:
            connection.execute('INSERT OR REPLACE INTO workbench_controls VALUES(?,?)', (run['id'], 'pause'))
        return saved
    monkeypatch.setattr(runner, 'save_record', save_first_and_pause)
    execute_workbench(store, run)
    assert store.run(run['id'])['status'] == 'paused'
    folder = tmp_path / 'derived' / run['id'] / 'input_0'
    first_manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    assert len(first_manifest['records']) == 1
    checksum_before = hashlib.sha256((folder / first_manifest['records'][0]['array_references']['psd']['uri']).read_bytes()).hexdigest()
    monkeypatch.setattr(runner, 'save_record', original_save)
    restarted_store = Store(tmp_path)
    with restarted_store.connect() as connection:
        connection.execute('DELETE FROM workbench_controls WHERE run_id=?', (run['id'],))
    execute_workbench(restarted_store, restarted_store.run(run['id']))
    finished = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    assert [row['record_index'] for row in finished['records']] == [0, 1, 2]
    assert finished['complete']
    assert hashlib.sha256((folder / finished['records'][0]['array_references']['psd']['uri']).read_bytes()).hexdigest() == checksum_before


def test_missing_xml_isolated_from_successful_real_iq_in_same_task(tmp_path):
    store = Store(tmp_path)
    initialize_catalog(store)
    bad_xml = RAW_ROOT / '数据源1/0828PM-1-2/3460M/IQREC-08-28-26-14h47m32s31.xml'
    for path in (IQ_PATH, bad_xml):
        register_file(store, '0', RAW_ROOT, path)
    run = store.queue('raw_task_input', config={'task_kind':'occupancy',
                      'catalog_file_ids':[source_identifier(bad_xml), source_identifier(IQ_PATH)],
                      'start_record':0, 'record_limit':1, 'effective_settings':settings()})
    result = execute_workbench(store, run)
    assert store.run(run['id'])['status'] == 'partial'
    assert len(result['files']) == 1 and len(result['data_quality']) == 1
    assert result['files'][0]['catalog_file_id'] == source_identifier(IQ_PATH)


def test_first_stage_api_rejects_raw_path_escape_and_preserves_nanosecond_strings(tmp_path):
    application = create_app(tmp_path)
    store = application.state.store
    register_file(store, '0', RAW_ROOT, IQ_PATH)
    with TestClient(application) as client:
        response = client.post('/api/workbench/catalog/scans', json={'relative_path':'../'})
        assert response.status_code == 422
        response = client.get('/api/workbench/catalog/files', params={'task_kind':'occupancy'})
        source = response.json()['rows'][0]
        assert isinstance(source['mtime_ns'], str)
        assert int(source['mtime_ns']) == IQ_PATH.stat().st_mtime_ns


def test_bearing_input_rejected_by_occupancy_parser_instead_of_guessing_spectrum(actual_files):
    with pytest.raises(ValueError, match='不接收'):
        next(task_records(actual_files['dp'], 'occupancy', 0, 1))
