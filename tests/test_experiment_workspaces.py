"""实验引用契约测试，临时SQLite只含引用元数据，不生成监测数据或预测结果。"""
from fastapi.testclient import TestClient
from emr.api import create_app


def reference(store,task,session):
    run=store.queue('raw_compute',config={'task_kind':task,'session_id':session,'name':'引用契约'})
    store.update(run['id'],status='partial')
    return run['id']


def test_empty_install_can_bind_first_queued_run_without_fabricated_observations(tmp_path):
    app=create_app(tmp_path)
    first=app.state.store.queue('raw_compute',config={'task_kind':'occupancy','session_id':'first','name':'首次任务'})
    with TestClient(app) as client:
        assert client.get('/api/workspaces').json()==[]
        created=client.post('/api/workspaces',json={'name':'首次任务','runs':{'occupancy':first['id']}})
        assert created.status_code==201
        assert created.json()['versions']['occupancy']['status']=='queued'
        assert client.get('/api/workspaces').json()[0]['runs']=={'occupancy':first['id']}
    assert app.state.store.run(first['id'])['status']=='queued'


def test_import_session_candidates_do_not_join_different_sessions(tmp_path):
    app=create_app(tmp_path)
    reference(app.state.store,'field','one')
    reference(app.state.store,'occupancy','two')
    with TestClient(app) as client:
        rows=client.get('/api/workspaces').json()
    assert len(rows)==2
    assert all(len(row['runs'])==1 for row in rows)
    assert all(not row['saved'] for row in rows)


def test_explicit_cross_session_workspace_remains_unverified_and_does_not_run_jobs(tmp_path):
    app=create_app(tmp_path)
    field=reference(app.state.store,'field','one')
    occupancy=reference(app.state.store,'occupancy','two')
    with TestClient(app) as client:
        response=client.post('/api/workspaces',json={'name':'显式引用','runs':{'field':field,'occupancy':occupancy}})
        assert response.status_code==201
        workspace=response.json()
        assert workspace['association_state']=='manual_unverified'
        assert workspace['runs']=={'field':field,'occupancy':occupancy}
        assert client.get('/api/workspaces').json()[0]['id']==workspace['id']
    with app.state.store.connect() as connection:
        assert connection.execute('SELECT count(*) FROM runs').fetchone()[0]==2


def test_workspace_rejects_task_mismatch_and_empty_references(tmp_path):
    app=create_app(tmp_path)
    field=reference(app.state.store,'field','one')
    with TestClient(app) as client:
        assert client.post('/api/workspaces',json={'name':'不匹配','runs':{'occupancy':field}}).status_code==422
        assert client.post('/api/workspaces',json={'name':'空引用','runs':{}}).status_code==422


def test_updating_workspace_changes_only_explicit_reference_not_original_run(tmp_path):
    app=create_app(tmp_path)
    first=reference(app.state.store,'field','one')
    second=reference(app.state.store,'field','two')
    with TestClient(app) as client:
        workspace=client.post('/api/workspaces',json={'name':'版本选择','runs':{'field':first}}).json()
        changed=client.put('/api/workspaces/'+workspace['id'],json={'name':'版本选择','runs':{'field':second}})
        assert changed.status_code==200
        assert changed.json()['runs']['field']==second
        assert app.state.store.run(first)['config']['session_id']=='one'


def test_removed_run_invalidates_workspace_without_selecting_other_latest_result(tmp_path):
    app=create_app(tmp_path)
    selected=reference(app.state.store,'field','one')
    reference(app.state.store,'field','two')
    with TestClient(app) as client:
        workspace=client.post('/api/workspaces',json={'name':'原引用','runs':{'field':selected}}).json()
        assert client.delete('/api/compute/runs/'+selected).status_code==200
        saved=next(row for row in client.get('/api/workspaces').json() if row['id']==workspace['id'])
        assert saved['association_state']=='invalid_reference'
        assert saved['runs']=={}
