"""三大域迁移契约与隔离；测试临时库，不创建正式预测或识别数据。"""
from pathlib import Path
from fastapi.testclient import TestClient
from emr.api import create_app
from emr.common import ROOT, IMPLEMENTATION_HASHES


def test_business_source_files_are_physically_owned_by_domains():
    import emr.calculation.field, emr.calculation.occupancy, emr.calculation.trajectory
    import emr.raw_parsers, emr.worker
    for module,owner in ((emr.calculation.field,'reconstruction/field'),
                         (emr.calculation.occupancy,'reconstruction/occupancy'),
                         (emr.calculation.trajectory,'reconstruction/trajectory'),
                         (emr.raw_parsers,'data/emr_data'),(emr.worker,'runtime/emr_runtime')):
        assert Path(module.__file__).resolve().is_relative_to(ROOT/owner)
    assert 'reconstruction/field/field_gp.py' in {Path(name).as_posix() for name in IMPLEMENTATION_HASHES}


def test_three_domains_have_three_independent_tasks_each(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        catalog=client.get('/api/domains').json()
        assert [domain['id'] for domain in catalog['domains']]==['reconstruction','recognition','prediction']
        for domain in catalog['domains']:
            assert len(domain['tasks'])==3
            for task in domain['tasks']:
                response=client.get(f"/api/{domain['id']}/tasks/{task['id']}")
                assert response.status_code==200
                assert response.json()['owner_path']==task['owner_path']


def test_unimplemented_models_cannot_publish_success(tmp_path):
    application=create_app(tmp_path)
    with TestClient(application) as client:
        for task in ('signal_identification','parameter_measurement','feature_library'):
            assert client.post('/api/recognition/tasks/'+task+'/runs',json={}).status_code==501
        for task in ('occupancy','field','trajectory'):
            assert client.post('/api/prediction/tasks/'+task+'/runs',json={'parent_run_id':'absent'}).status_code==404
    with application.state.store.connect() as connection:
        assert connection.execute('SELECT count(*) FROM runs').fetchone()[0]==0


def test_domain_routes_reject_cross_domain_task_names_and_paths(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        assert client.get('/api/domains/unregistered').status_code==404
        assert client.get('/api/reconstruction/tasks/feature_library').status_code==404
        assert client.get('/api/prediction/tasks/parameter_measurement').status_code==404


def test_field_history_cutoff_accounts_for_future_observations_used_by_reconstruction():
    from emr.prediction.shared import field_available_time_ns
    selected={'time_ns':'1787899545000000000','support_time_offsets_s':[[-2.,9.]]}
    assert field_available_time_ns(selected)==1787899554000000000
    assert field_available_time_ns({**selected,'support_time_offsets_s':[[-2.,-1.]]})==1787899545000000000
