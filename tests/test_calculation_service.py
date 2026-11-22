"""使用用户G盘原件验证导入→任务→恢复→结果→导出；不生成观测数据集。"""
from pathlib import Path
import json

from fastapi.testclient import TestClient
import pytest

from emr.api import create_app
from emr.pipeline import execute
from emr.calculation import storage
from emr.calculation import engine
from emr.calculation.jobs import verify_export
from emr.workbench.runner import WorkbenchStopped

RAW_ROOT=Path('G:/随州电磁态势实验数据')
IQ_PATH='数据源1/0828PM-1-2/800M/IQREC-08-28-26-14h53m13s402.iq'
pytestmark=pytest.mark.skipif(not (RAW_ROOT/IQ_PATH).exists(),reason='需要G盘真实原件，不生成替代数据')


def import_actual(client,kind,paths):
    response=client.post('/api/compute/imports',json={'task_kind':kind,'name':'真实文件测试','mode':'paths','relative_paths':paths})
    assert response.status_code==201,response.text
    return response.json()['session_id']


def test_actual_iq_complete_chain_and_export_verified(tmp_path):
    application=create_app(tmp_path);store=application.state.store
    with TestClient(application) as client:
        session=import_actual(client,'occupancy',[IQ_PATH,str(Path(IQ_PATH).with_suffix('.xml')).replace('\\','/')])
        response=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'occupancy','record_limit':2})
        assert response.status_code==202,response.text
        run=response.json();execute(store,store.run(run['id']))
        actual=client.get('/api/compute/runs/'+run['id']).json()
        assert actual['run']['status']=='partial',actual
        assert actual['result']['background_reference']['matches'][0]['status']=='unavailable'
        assert all(item['channel_occupancy_ratio'] is None for item in actual['result']['summaries'])
        assert actual['result']['summaries']
        assert actual['result']['scoring']['score_status']=='unverified_no_reference'
        decisions=client.get('/api/compute/runs/'+run['id']+'/records',params={'kind':'OccupancyDecision'}).json()
        assert decisions['total']==80
        export=client.post('/api/compute/exports',json={'run_id':run['id']}).json();execute(store,store.run(export['id']))
        assert store.run(export['id'])['status']=='succeeded',store.run(export['id'])
        verify_export(Path(store.run(export['id'])['result_path'])/'result.zip')
        assert client.get('/api/compute/exports/'+export['id']+'/download').status_code==200
        assert not list(tmp_path.rglob('*.iq'))


def test_real_location_trajectory_chain_and_uncalibrated_field_limited(tmp_path):
    application=create_app(tmp_path);store=application.state.store
    location=next(RAW_ROOT.glob('数据源4/**/10000000026/20260827.LocDetailData')).relative_to(RAW_ROOT).as_posix()
    with TestClient(application) as client:
        for kind in ('trajectory','field'):
            session=import_actual(client,kind,[location])
            run=client.post('/api/compute/runs',json={'session_id':session,'task_kind':kind}).json()
            execute(store,store.run(run['id']))
            response=client.get('/api/compute/runs/'+run['id']).json()
            if kind=='trajectory':
                assert response['result']['tracks'],response
                assert client.get('/api/compute/runs/'+run['id']+'/records',params={'kind':'TrackPoint'}).json()['total']==45
            else:
                assert response['run']['status']=='partial'
                assert response['result']['slices']==[] and response['result']['excluded']


def test_no_catalog_required_and_fixed_rule_option_rejected(tmp_path):
    application=create_app(tmp_path)
    with TestClient(application) as client:
        session=import_actual(client,'occupancy',[IQ_PATH])
        response=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'occupancy','options':{'threshold_db':0}})
        assert response.status_code==422
        response=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'field'})
        assert response.status_code==422
        with application.state.store.connect() as connection:
            assert connection.execute('SELECT count(*) FROM catalog_files').fetchone()[0]==0


def test_duplicate_submission_with_same_key_reuses_same_task(tmp_path):
    application=create_app(tmp_path)
    with TestClient(application) as client:
        session=import_actual(client,'occupancy',[IQ_PATH])
        request={'session_id':session,'task_kind':'occupancy','idempotency_key':'same-request'}
        first=client.post('/api/compute/runs',json=request).json();second=client.post('/api/compute/runs',json=request).json()
        assert first['id']==second['id']


def test_committed_real_iq_chunk_survives_process_interruption_without_duplicate_decisions(tmp_path,monkeypatch):
    application=create_app(tmp_path);store=application.state.store
    with TestClient(application) as client:
        session=import_actual(client,'occupancy',[IQ_PATH,str(Path(IQ_PATH).with_suffix('.xml')).replace('\\','/')])
        run=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'occupancy','record_limit':32}).json()
        original=engine.commit_chunk
        def commit_then_interrupt(*arguments):
            original(*arguments)
            raise KeyboardInterrupt('模拟进程在真实片段提交后中断，不生成替代数据')
        monkeypatch.setattr(engine,'commit_chunk',commit_then_interrupt)
        with pytest.raises(KeyboardInterrupt):execute(store,store.claim())
        from emr.store import Store
        recovered=Store(tmp_path);recovered.recover()
        assert recovered.run(run['id'])['status']=='interrupted'
        monkeypatch.setattr(engine,'commit_chunk',original)
        response=client.post('/api/compute/runs/'+run['id']+'/actions',json={'action':'resume'})
        assert response.status_code==200
        execute(recovered,recovered.claim())
        assert recovered.run(run['id'])['status']=='partial'
        assert recovered.result(run['id'])['background_reference']['matches'][0]['status']=='unavailable'
        with recovered.connect() as connection:
            assert connection.execute("SELECT count(*) FROM calculation_rows WHERE run_id=? AND record_kind='OccupancyDecision'",(run['id'],)).fetchone()[0]==32*40
            assert connection.execute('SELECT count(*) FROM calculation_frames WHERE run_id=?',(run['id'],)).fetchone()[0]==32


def test_export_refuses_changed_derived_array_and_does_not_repackage_as_valid(tmp_path):
    application=create_app(tmp_path);store=application.state.store
    with TestClient(application) as client:
        session=import_actual(client,'occupancy',[IQ_PATH,str(Path(IQ_PATH).with_suffix('.xml')).replace('\\','/')])
        run=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'occupancy','record_limit':1}).json()
        execute(store,store.claim())
        parent=store.result(run['id']);reference=parent['point_statistics'][0]['array_references']['valid_counts']
        path=Path(reference['uri'])
        with path.open('r+b') as stream:stream.seek(-1,2);value=stream.read(1);stream.seek(-1,2);stream.write(bytes([value[0]^1]))
        exported=client.post('/api/compute/exports',json={'run_id':run['id']}).json();execute(store,store.claim())
        assert store.run(exported['id'])['status']=='failed'
        assert client.get('/api/compute/exports/'+exported['id']+'/download').status_code==422


def test_export_contains_portable_array_uris_and_no_raw_iq(tmp_path):
    import zipfile
    application=create_app(tmp_path);store=application.state.store
    with TestClient(application) as client:
        session=import_actual(client,'occupancy',[IQ_PATH,str(Path(IQ_PATH).with_suffix('.xml')).replace('\\','/')])
        run=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'occupancy','record_limit':1}).json();execute(store,store.claim())
        exported=client.post('/api/compute/exports',json={'run_id':run['id']}).json();execute(store,store.claim())
        with zipfile.ZipFile(Path(store.run(exported['id'])['result_path'])/'result.zip') as archive:
            result=json.loads(archive.read('result.json'))
            for reference in result['point_statistics'][0]['array_references'].values():assert reference['uri'] in archive.namelist()
            assert not any(name.endswith('.iq') for name in archive.namelist())


def test_real_location_identity_revision_preserves_old_version_and_evidence(tmp_path):
    application = create_app(tmp_path)
    store = application.state.store
    location = next(RAW_ROOT.glob('数据源4/**/10000000026/20260827.LocDetailData')).relative_to(RAW_ROOT).as_posix()
    with TestClient(application) as client:
        session = import_actual(client,'trajectory',[location])
        run = client.post('/api/compute/runs',json={'session_id':session,'task_kind':'trajectory'}).json()
        execute(store,store.claim())
        before = store.result(run['id'])
        point = before['points'][0]
        evidence = client.get('/api/compute/runs/'+run['id']+'/evidence/'+point['record_id'])
        assert evidence.status_code == 200 and evidence.json()['upstream']
        revised = client.post('/api/compute/runs/'+run['id']+'/identity-revisions',json={
            'mappings':[{'observation_id':point['location_fix_id'],'source_id':'human_declared'}],
            'reason':'验证明确用户修订的版本隔离，不宣称实物身份已查实'}).json()
        execute(store,store.claim())
        after = store.result(revised['id'])
        assert store.result(run['id']) == before
        assert store.run(run['id'])['stale'] == 1 and store.run(revised['id'])['parent_id'] == run['id']
        assert after['points'][0]['source_id'] == 'human_declared'
        assert after['points'][0]['fix_identity_state'] == 'external_confirmed'
        assert after['points'][1]['fix_identity_state'] == 'candidate'


def test_queued_pause_resume_cancel_and_double_resume_are_explicit(tmp_path):
    application = create_app(tmp_path)
    with TestClient(application) as client:
        session = import_actual(client,'occupancy',[IQ_PATH])
        run = client.post('/api/compute/runs',json={'session_id':session,'task_kind':'occupancy'}).json()
        control = '/api/compute/runs/'+run['id']+'/actions'
        assert client.post(control,json={'action':'pause'}).json()['status'] == 'paused'
        assert client.post(control,json={'action':'resume'}).json()['status'] == 'queued'
        assert client.post(control,json={'action':'resume'}).status_code == 422
        assert client.post(control,json={'action':'cancel'}).json()['status'] == 'cancelled'
        assert client.post(control,json={'action':'resume'}).status_code == 422
