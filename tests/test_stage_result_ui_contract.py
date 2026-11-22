"""隔离临时库验证新页面数据契约与解析不变量；不向正式库生成监测数据。"""
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from emr.api import create_app
from emr.prediction.trajectory.model import forecast as trajectory_forecast
from emr.prediction.occupancy.model import forecast as occupancy_forecast, union_duration
from emr.prediction.field.model import forecast as field_forecast
from emr.recognition.results import EventResult

CONFIGURATION = json.loads((Path(__file__).parents[1]/'prediction/config.json').read_text())


def event(**changes):
    return {'event_id':'actual-id','iq_file':'capture.iq','start_ns':'1787899993422993664',
            'end_ns':'1787899993432993664',**changes}


def test_uninferred_classification_remains_null_not_sql_label():
    parsed = EventResult(**event(sql_modulation_code='QPSK'))
    assert parsed.modulation is None
    assert parsed.classification_state == 'not_inferred'


def test_unknown_requires_actual_model_provenance():
    with pytest.raises(ValidationError):
        EventResult(**event(modulation='unknown',classification_state='unknown'))
    parsed = EventResult(**event(modulation='unknown',classification_state='unknown',modulation_model={'family':'xcit','version':'v1'}))
    assert parsed.modulation == 'unknown'


def test_signal_type_cannot_be_imported_as_sql_prediction():
    with pytest.raises(ValidationError):
        EventResult(**event(signal_type='radio',classification_state='inferred',signal_type_model={'family':'SQL','version':'1'}))


def test_prediction_label_cannot_coexist_with_not_inferred_state():
    with pytest.raises(ValidationError,match='not_inferred'):
        EventResult(**event(modulation='QPSK',modulation_model={'family':'xcit','version':'v1'}))


def test_import_is_idempotent_versioned_and_preserves_nanosecond_time(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        bundle = {'dataset_id':'contract-fixture','experiment_version':'v1','events':[event()]}
        encoded = json.dumps(bundle).encode()
        imported = client.post('/api/recognition/results/import',files={'file':('output.json',encoded,'application/json')})
        assert imported.status_code == 201
        identifier = imported.json()['id']
        repeated = client.post('/api/recognition/results/import',files={'file':('output.json',encoded,'application/json')})
        assert repeated.json() == {'id':identifier,'reused':True}
        row = client.get(f'/api/recognition/results/{identifier}/events').json()['items'][0]
        assert row['start_ns'] == bundle['events'][0]['start_ns']
        assert json.loads(row['event_key']) == ['contract-fixture','v1','actual-id']
        bundle['events'][0]['end_ns'] = '1787899993442993664'
        conflict = client.post('/api/recognition/results/import',files={'file':('output.json',json.dumps(bundle).encode(),'application/json')})
        assert conflict.status_code == 409


def test_sql_self_labels_never_produce_accuracy(tmp_path):
    bundle = {'dataset_id':'contract-fixture','experiment_version':'v1','events':[],
              'evaluation':{'independent_truth':True,'accuracy':1,'truth_source_sha256':'fake-declaration',
                            'denominator':20,'label_origin':'sql_match'}}
    with TestClient(create_app(tmp_path)) as client:
        identifier = client.post('/api/recognition/results/import',files={'file':('results.json',json.dumps(bundle).encode())}).json()['id']
        evaluation = client.get(f'/api/recognition/results/{identifier}').json()['evaluation']
        assert evaluation['accuracy'] is None
        assert evaluation['reason'] == '暂无独立身份真值，准确率不可计算'


def test_import_rejects_duplicate_actual_event_ids(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        response = client.post('/api/recognition/results/import',files={'file':('results.json',json.dumps({
            'dataset_id':'fixture','experiment_version':'v1','events':[event(),event()]}).encode())})
        assert response.status_code == 422


def test_trajectory_constant_velocity_uses_elapsed_seconds_and_does_not_invent_up():
    points = [{'record_id':str(index),'track_id':'track','segment_id':'segment','time_ns':str(index*10**9),
               'position_m':[2*index,3*index]} for index in (0,10)]
    result = trajectory_forecast({'points':points},10*10**9,CONFIGURATION)
    assert result['predictions'][0]['position_m'] == pytest.approx([140,210])
    assert result['predictions'][-1]['position_m'] == pytest.approx([620,930])
    assert result['predictions'][0]['position_uncertainty_m'] is None
    assert len(result['predictions'][0]['position_m']) == 2


def test_trajectory_does_not_join_old_segment_to_estimate_velocity():
    points = [{'record_id':str(index),'track_id':'track','segment_id':str(index),'time_ns':str(index*10**9),
               'position_m':[index,index]} for index in (0,10)]
    result = trajectory_forecast({'points':points},10*10**9,CONFIGURATION)
    assert not result['predictions']
    assert len(result['failures']) == 1


def test_occupancy_union_is_independent_of_overlap_duplicates():
    assert union_duration([(0,10),(0,10),(5,15),(20,25)]) == 20


def test_occupancy_preserves_partial_coverage_and_does_not_include_future():
    decision = {'state':'OCCUPIED','station_id':'station','channel_id':'channel',
                'start_ns':'0','end_ns':str(10*10**9),'frequency_low_hz':100,'frequency_high_hz':200}
    idle = {**decision,'state':'IDLE','start_ns':str(10*10**9),'end_ns':str(20*10**9)}
    future = {**decision,'start_ns':str(100*10**9),'end_ns':str(110*10**9)}
    result = occupancy_forecast([decision,decision,idle,future],20*10**9,CONFIGURATION)
    assert result['predictions'][0]['occupancy_ratio'] == .5
    assert result['predictions'][0]['history_coverage_ratio'] == pytest.approx(1/3)
    assert result['backtest']['mae'] is None
    assert len(result['predictions']) == 5


def test_field_preserves_exact_arrays_masks_and_unknown_height():
    selected = {'slice_id':'original','time_ns':'0','support_time_offsets_s':[[0]],
                'supported_fraction':.5,'frequency_hz':800e6,'unit':'dBV/m','height_m':1.5,
                'layer_z_m':None,'array_references':{'values':{'uri':'not-loaded-by-model','sha256':'hash'}}}
    future = {**selected,'time_ns':str(100*10**9),'slice_id':'future-leak'}
    result = field_forecast({'slices':[selected,future]},10*10**9,CONFIGURATION)
    assert len(result['predictions']) == 5
    for predicted in result['predictions']:
        assert predicted['array_references'] == selected['array_references']
        assert predicted['layer_z_m'] is None
        assert predicted['history_slice_id'] == 'original'
    assert result['predictions'][0]['data_age_s'] == 70
    assert result['predictions'][0]['support_time_offsets_s'] == [[-70]]


def test_prediction_wrong_history_task_rejected_before_enqueue(tmp_path):
    application = create_app(tmp_path)
    store = application.state.store
    historical = store.queue('raw_compute',config={'task_kind':'field'})
    with TestClient(application) as client:
        response = client.post('/api/prediction/tasks/trajectory/runs',json={'parent_run_id':historical['id'],
            'model':CONFIGURATION['trajectory_model']})
        assert response.status_code == 422
    assert len(store.runs()) == 1


def test_adc_amplitude_cannot_be_declared_dbm_without_calibration():
    with pytest.raises(ValidationError):
        EventResult(**event(amplitude_value=-20,amplitude_unit='dBm',absolute_amplitude_calibration_state='uncalibrated'))
    parsed = EventResult(**event(amplitude_value=.25,amplitude_unit='normalized ADC RMS',absolute_amplitude_calibration_state='uncalibrated'))
    assert parsed.amplitude_value == .25


def test_invalid_spectrum_is_rejected_instead_of_drawing_mismatched_arrays():
    with pytest.raises(ValidationError):
        EventResult(**event(spectrum={'frequency_hz':[100,200],'psd':[1],'unit':'digital_amplitude_squared/Hz'}))


def test_event_api_paginates_beyond_two_hundred_without_losing_identifiers(tmp_path):
    events = [event(event_id=f'record-{index}') for index in range(205)]
    with TestClient(create_app(tmp_path)) as client:
        response = client.post('/api/recognition/results/import',files={'file':('results.json',json.dumps({
            'dataset_id':'contract-fixture','experiment_version':'v1','events':events}).encode())})
        identifier = response.json()['id']
        first = client.get(f'/api/recognition/results/{identifier}/events?offset=0&limit=200').json()
        last = client.get(f'/api/recognition/results/{identifier}/events?offset=200&limit=200').json()
        assert first['total'] == last['total'] == 205
        assert [row['event_id'] for row in first['items']+last['items']] == [row['event_id'] for row in events]


def test_prediction_publication_recovers_after_files_committed_before_database(tmp_path):
    from emr.store import Store
    from emr.common import write_json
    from emr.prediction.jobs import execute_prediction
    store = Store(tmp_path)
    parent = store.queue('raw_compute',config={'task_kind':'trajectory'})
    folder = tmp_path/'runs'/parent['id']
    folder.mkdir()
    points = [{'record_id':str(index),'track_id':'track','segment_id':'segment',
               'time_ns':str(index*10**9),'position_m':[index,0]} for index in (0,10)]
    write_json(folder/'result.json',{'points':points})
    store.update(parent['id'],status='succeeded',result_path=str(folder))
    run = store.queue('prediction',config={'task_kind':'trajectory','parent_run_id':parent['id'],
        'cutoff_ns':str(10*10**9),'configuration':CONFIGURATION,'model':CONFIGURATION['trajectory_model']})
    execute_prediction(store,run)
    assert store.result(run['id'])['predictions'][0]['position_m'] == [70,0]
    store.update(run['id'],status='running',result_path=None)
    store.recover()
    assert store.run(run['id'])['status'] == 'succeeded'
    import zipfile
    with zipfile.ZipFile(Path(store.run(run['id'])['result_path'])/'result.zip') as archive:
        assert archive.testzip() is None
        import hashlib
        checksums = json.loads(archive.read('manifest.json'))['files']
        assert all(hashlib.sha256(archive.read(name)).hexdigest()==checksum for name,checksum in checksums.items())
        assert json.loads(archive.read('result.json'))['metadata']['parent_run_id'] == parent['id']
