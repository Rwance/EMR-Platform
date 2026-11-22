"""真实Loc场强适配回归。原始观测来自G盘，工程参数仅按用户授权模型使用。"""
from pathlib import Path
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from emr.api import create_app
from emr.pipeline import execute
from emr.workbench.binary_readers import location_records
from emr.calculation.field_receiver import expand_loc_receivers, engineering_calibration, bind_receiver
from emr.calculation.field_planning import slice_plans
from emr.calculation.jobs import verify_export

ROOT = Path('G:/随州电磁态势实验数据')
LOCATIONS = sorted((ROOT/'数据源4').glob('**/10000000026/20260827.LocDetailData'))
pytestmark = pytest.mark.skipif(not LOCATIONS, reason='需G盘真实Loc，不生成替代观测')


def actual_receivers():
    """仅展开真实文件首条，使用接收设备坐标。"""
    record = next(location_records(LOCATIONS[0],0,1))
    return list(expand_loc_receivers({**record,'source_file_id':'real','observation_id':'real-record'}))


def test_loc_uses_receiver_location_time_and_level_instead_of_emitter_position():
    parent = next(location_records(LOCATIONS[0],0,1))
    receiver = actual_receivers()[0]
    assert receiver['longitude_deg'] == parent['receivers'][0]['longitude_deg']
    assert receiver['longitude_deg'] != parent['longitude_deg']
    assert receiver['time_ns'] == parent['receivers'][0]['time_ns']
    assert receiver['value'] == parent['receivers'][0]['received_level_dbuv']
    assert receiver['evidence']['byte_offset'] == 0


def test_engineering_antenna_factor_changes_six_db_when_frequency_doubles():
    first = actual_receivers()[0]
    lower = engineering_calibration(first)
    upper = engineering_calibration({**first,'frequency_hz':2*first['frequency_hz']})
    assert upper['antenna_factor_db_per_m']-lower['antenna_factor_db_per_m'] == pytest.approx(20*np.log10(2))
    assert upper['calibration_id'] != lower['calibration_id']
    converted,_ = bind_receiver(first,{},'engineering')
    assert converted['calibration_basis'] == 'engineering_assumed'
    assert converted['quality'] & 4 and converted['quality'] & 8
    with pytest.raises(ValueError,match='真实校准'):bind_receiver(first,{},'strict')


def test_provided_calibration_is_scoped_and_ambiguous_profiles_are_rejected():
    receiver = actual_receivers()[0]
    # 此处仅验证接口与单位约束，数值不是设备实测校准，不写入平台正式数据
    calibration = {'calibration_id':'contract','station_id':receiver['station_id'],
                   'frequency_low_hz':receiver['frequency_hz']-receiver['bandwidth_hz']/2,
                   'frequency_high_hz':receiver['frequency_hz']+receiver['bandwidth_hz']/2,
                   'valid_start_ns':str(int(receiver['time_ns'])-1),'valid_end_ns':str(int(receiver['time_ns'])+1),
                   'measurement_definition':{'height_m':1.5,'height_datum':'AGL','polarization':'vertical','detector':'RMS',
                       'time_sync_evidence':'contract check only','clock_offset_ns':0,'time_uncertainty_s':.1}}
    converted,_ = bind_receiver(receiver,{'contract':calibration},'strict')
    assert converted['calibration_basis']=='provided_calibration' and converted['quality']==0
    with pytest.raises(ValueError,match='多个校准'):bind_receiver(receiver,{'one':calibration,'two':calibration},'strict')
    with pytest.raises(ValueError,match='真实校准'):
        bind_receiver(receiver,{'wrong':{**calibration,'station_id':'different'}},'strict')


def test_real_loc_engineering_expansion_and_strict_failure_both_publish_truthful_results(tmp_path):
    application = create_app(tmp_path)
    store = application.state.store
    with TestClient(application) as client:
        session = client.post('/api/compute/imports',json={'name':'真实Loc场强接入检查','task_kind':'field','mode':'paths',
                             'relative_paths':[LOCATIONS[0].relative_to(ROOT).as_posix()]}).json()['session_id']
        for mode in ('strict','engineering'):
            response = client.post('/api/compute/runs',json={'session_id':session,'task_kind':'field',
                        'options':{'field_calibration_mode':mode,'field_time_mode':'observed'}})
            assert response.status_code==202,response.text
            run_id=response.json()['id'];execute(store,store.claim())
            run=store.run(run_id);result=store.result(run_id)
            assert run['status']=='partial'
            assert result['readiness']['raw_receiver_count']==90
            if mode=='strict':
                assert result['slices']==[] and result['readiness']['excluded_count']==90
            else:
                assert result['readiness']['accepted_field_count']==90
                assert result['engineering_estimate']
                assert result['scoring']['official_score'] is None
                # 独立说明书7.2允许模型外推，不能再要求GP把所有凸包外结果置空
                assert result['slices'] and all(item['model']['algorithm']=='matern_5_2_residual_gp' for item in result['slices'])
                assert all(item['measurement_supported_fraction']==0 for item in result['slices'])
                assert all(item['model_extrapolated_fraction'] > 0 for item in result['slices'])
                assert all(item['spatial_support_status']=='insufficient_points' for item in result['slices'])
                records=client.get('/api/compute/runs/'+run_id+'/records',params={'kind':'CalibratedFieldObservation','limit':1}).json()
                assert records['total']==90
                entity=records['rows'][0]
                evidence=client.get('/api/compute/runs/'+run_id+'/evidence/'+entity['record_id']).json()
                assert evidence['upstream'][0]['record_kind']=='ReceiverFieldObservation'
                actual_calibration=entity['calibration_evidence']
                expected=entity['value']+actual_calibration['antenna_factor_db_per_m']-120
                assert entity['field_dbv_per_m']==pytest.approx(expected)
                exported=client.post('/api/compute/exports',json={'run_id':run_id}).json()
                execute(store,store.claim())
                archive_path = Path(store.run(exported['id'])['result_path'])/'result.zip'
                verify_export(archive_path)
                from zipfile import ZipFile
                with ZipFile(archive_path) as archive:
                    assert len(archive.read('records/ReceiverFieldObservation.jsonl').splitlines()) == 90
                    assert len(archive.read('records/CalibratedFieldObservation.jsonl').splitlines()) == 90
        assert not list(tmp_path.rglob('*.LocDetailData'))

def test_calibration_clock_correction_precedes_validity_range_check():
    receiver = actual_receivers()[0]
    offset_ns = 8*3600*10**9
    calibration = {'calibration_id':'time-contract','station_id':receiver['station_id'],
        'frequency_low_hz':receiver['frequency_hz']-receiver['bandwidth_hz']/2,
        'frequency_high_hz':receiver['frequency_hz']+receiver['bandwidth_hz']/2,
        'valid_start_ns':str(int(receiver['time_ns'])+offset_ns-1),
        'valid_end_ns':str(int(receiver['time_ns'])+offset_ns+1),
        'measurement_definition':{'clock_offset_ns':offset_ns,'time_sync_evidence':'contract check only','time_uncertainty_s':.1}}
    converted,_ = bind_receiver(receiver,{'one':calibration},'strict')
    assert int(converted['time_ns'])-int(receiver['raw_time_ns'])==offset_ns


def test_slice_planner_keeps_distinct_measurement_definitions_separate():
    rows = [{'frequency_hz':1.,'bandwidth_hz':1.,'height_m':0.,'height_datum':'local',
             'polarization':'vertical','detector':detector,'time_ns':'123456789','position_m':[0.,0.]}
            for detector in ('RMS','peak')]
    plans = slice_plans(rows,{'field_time_mode':'observed','time_tolerance_s':.5})
    assert len(plans)==2
    assert {plan[3]['detector'] for plan in plans}=={'RMS','peak'}
    assert plans[0][3]['bounds_m']==[-10.,-10.,10.,10.]

def test_loc_resume_keeps_all_receivers_when_parent_records_have_multiple_devices(tmp_path,monkeypatch):
    """检查点按原始Loc记录推进，提交后中断不能丢失同一记录中的接收设备。"""
    from emr.calculation import engine
    from emr.workbench.runner import WorkbenchStopped
    app=create_app(tmp_path);store=app.state.store
    with TestClient(app) as client:
        session=client.post('/api/compute/imports',json={'name':'真实Loc恢复','task_kind':'field','mode':'paths',
                    'relative_paths':[LOCATIONS[0].relative_to(ROOT).as_posix()]}).json()['session_id']
        run=client.post('/api/compute/runs',json={'session_id':session,'task_kind':'field',
                    'options':{'field_calibration_mode':'engineering','field_time_mode':'observed'}}).json()
        original=engine.commit_chunk
        def stop_after_commit(*arguments):
            original(*arguments)
            raise WorkbenchStopped('pause')
        monkeypatch.setattr(engine,'commit_chunk',stop_after_commit)
        execute(store,store.claim())
        assert store.run(run['id'])['status']=='paused'
        monkeypatch.setattr(engine,'commit_chunk',original)
        client.post('/api/compute/runs/'+run['id']+'/actions',json={'action':'resume'})
        execute(store,store.claim())
        result=store.result(run['id'])
        assert result['readiness']['raw_receiver_count']==90
        with store.connect() as connection:
            assert connection.execute("select count(*) from calculation_rows where run_id=? and record_kind='ReceiverFieldObservation'",(run['id'],)).fetchone()[0]==90


def test_unresolved_receiver_clock_is_not_filtered_before_calibration_can_correct_it(tmp_path):
    receiver = actual_receivers()[0]
    start_ns = int(receiver['raw_time_ns']) + 8*3600*10**9
    app = create_app(tmp_path)
    with TestClient(app) as client:
        imported = client.post('/api/compute/imports', json={'name':'时钟顺序检查','task_kind':'field',
            'mode':'paths','relative_paths':[LOCATIONS[0].relative_to(ROOT).as_posix()]}).json()
        run = client.post('/api/compute/runs', json={'session_id':imported['session_id'],'task_kind':'field',
            'options':{'field_calibration_mode':'strict','start_ns':str(start_ns),'end_ns':str(start_ns+600*10**9)}}).json()
        execute(app.state.store,app.state.store.claim())
        result = app.state.store.result(run['id'])
        assert result['readiness']['raw_receiver_count']==90
        assert result['readiness']['accepted_field_count']==0
        assert result['readiness']['excluded_count']==90
