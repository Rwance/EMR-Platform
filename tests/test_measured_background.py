"""实测SHR背景接入检查；使用G盘原件及数学断言，不生成仿真信号/场景。"""
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from emr.api import create_app
from emr.pipeline import execute
from emr.shr import header, sweep
from emr.calculation.background import resolve_background_roles, profile_rejections
from emr.calculation.background_profiles import build_profile
from emr.calculation.jobs import verify_export
from emr.workbench.runner import WorkbenchStopped
from emr.workbench.iq_reader import iq_metadata

ROOT = Path('G:/随州电磁态势实验数据')
EXPERIMENT = ROOT/'数据源1/0828PM-1-2'
IQ = '数据源1/0828PM-1-2/2400M/IQREC-08-28-26-16h08m55s264.iq'
TASK_BACKGROUND = EXPERIMENT/'任务中背景信号/SWEEP_REC_2026-08-28 15h04m34s.shr'
pytestmark = pytest.mark.skipif(not TASK_BACKGROUND.is_file(), reason='需真实背景原件，不制造替代数据')


def import_sources(client, paths):
    """在临时运行库只读引用真实原件，不复制IQ/SHR。"""
    response = client.post('/api/compute/imports', json={'task_kind':'occupancy','name':'实测背景接入检查','mode':'paths','relative_paths':paths})
    assert response.status_code == 201, response.text
    return client.get('/api/compute/imports/'+response.json()['session_id']).json()


def test_roles_are_inferred_only_from_selected_experiment_paths():
    sources = [{'id':'pre','relative_path':'发射前/b.shr'},{'id':'task','relative_path':'任务中背景信号/b.shr'},{'id':'iq','relative_path':'capture.iq'}]
    assert resolve_background_roles(sources,{}) == {'pre':'pre_background','task':'task_background'}
    with pytest.raises(ValueError):resolve_background_roles(sources,{'pre':'observation'})
    sweep = [{'id':'s','relative_path':'数据源1/0828PM-1-2/2400M/record.shr'}]
    assert resolve_background_roles(sweep,{}) == {}
    with pytest.raises(ValueError):resolve_background_roles(sweep,{'s':'task_background'})
    with pytest.raises(ValueError):resolve_background_roles(sources,{'iq':'task_background'})
    with pytest.raises(ValueError):resolve_background_roles(sources,{'outside':'task_background'})


def test_reference_level_mismatch_and_future_background_are_rejected():
    measured = header(TASK_BACKGROUND)
    _, _ = sweep(TASK_BACKGROUND, measured, 0)
    profile = {'metadata':measured,'target_center_hz':2400e6,'target_bandwidth_hz':27e6,'end_ns':'1787900730532000000'}
    metadata = {'CenterFrequency':'2400000000','IFBandwidth':'27000000','ReferenceLevel':'-30','EpochNanos':'1787904535284993536'}
    assert profile_rejections(profile,metadata) == []
    assert any('参考电平' in reason for reason in profile_rejections(profile,{**metadata,'ReferenceLevel':'-20'}))
    assert any('未来' in reason for reason in profile_rejections({**profile,'end_ns':'1787905376215000000'},metadata))


def test_real_background_profile_converts_power_and_resumes_committed_scans(tmp_path,monkeypatch):
    from emr.calculation import background_profiles
    application = create_app(tmp_path)
    store = application.state.store
    with TestClient(application) as client:
        imported = import_sources(client,[TASK_BACKGROUND.relative_to(ROOT).as_posix()])
        queued = client.post('/api/compute/runs',json={'task_kind':'occupancy','session_id':imported['session_id']}).json()
        run = store.run(queued['id']);source = run['config']['sources'][0]
        original = background_profiles.check_run_control
        calls = []
        def interrupt_after_checkpoint(*arguments):
            calls.append(1)
            if len(calls) == 34:
                raise WorkbenchStopped('pause')
            return original(*arguments)
        monkeypatch.setattr(background_profiles,'check_run_control',interrupt_after_checkpoint)
        with pytest.raises(WorkbenchStopped):build_profile(store,run,source,'task_background',2400e6,27e6)
        checkpoint = next((tmp_path/'derived'/run['id']).rglob('checkpoint.json'))
        assert json.loads(checkpoint.read_text())['next_scan'] == 32
        monkeypatch.setattr(background_profiles,'check_run_control',original)
        profile = build_profile(store,run,source,'task_background',2400e6,27e6)
        assert profile['scan_count'] == 254 and profile['valid_scan_count'] > 0
        values = np.load(checkpoint.parent/'sweeps.npy')
        metadata = header(TASK_BACKGROUND);_,trace = sweep(TASK_BACKGROUND,metadata,0)
        first = profile['raw_frequency_columns'][0]
        expected = 10**(float(trace[first])/10)/(metadata['step_hz']*metadata['window_bandwidth_bins'])
        assert values[0,0] == pytest.approx(expected)
        assert build_profile(store,run,source,'task_background',2400e6,27e6)['arrays'] == profile['arrays']


def test_all_selected_backgrounds_enter_real_iq_chain_with_source_evidence_and_export(tmp_path):
    application = create_app(tmp_path);store = application.state.store
    backgrounds = [path.relative_to(ROOT).as_posix() for directory in ('发射前','任务中背景信号') for path in (EXPERIMENT/directory).glob('*.shr')]
    with TestClient(application) as client:
        imported = import_sources(client,[IQ,str(Path(IQ).with_suffix('.xml')).replace('\\','/'),*backgrounds])
        created = client.post('/api/compute/runs',json={'task_kind':'occupancy','session_id':imported['session_id'],'record_limit':2,'options':{'frequency_low_hz':2401950000,'frequency_high_hz':2402050000}})
        assert created.status_code == 202, created.text
        run = created.json();execute(store,store.claim());published = store.run(run['id'])
        assert published['status'] == 'succeeded', published
        result = store.result(run['id']);reference = result['background_reference']
        assert len(reference['files']) == 5 and len(reference['profiles']) == 5
        assert sum(item['status']=='rejected' for item in reference['files']) == 0
        assert not result['input_failures']
        assert reference['matches'][0]['status'] == 'matched'
        assert '15h04m34s' in reference['matches'][0]['selected_relative_path']
        decisions = client.get('/api/compute/runs/'+run['id']+'/records',params={'kind':'OccupancyDecision'}).json()['rows']
        assert len(decisions) == 8
        assert all(item['noise_reference_method']=='measured_shr_background_floor_v1' for item in decisions)
        assert all(item['psd_unit']=='mW/Hz' and item['background_reference']['source_file_id'] for item in decisions)
        preview = client.get('/api/compute/runs/'+run['id']+'/records',params={'kind':'SpectrumPreview'}).json()['rows'][0]
        assert {'background_psd','noise_psd','threshold_psd'} <= set(preview['array_references'])
        # Parseval从原始时域加窗能量核对尺度，不再调用被测Welch作为期望值
        configuration = published['config']['effective_settings']['algorithm']['iq']
        segment_samples = configuration['welch_segment_samples']
        frame_samples = configuration['window_samples']
        components = np.fromfile(ROOT/IQ, dtype=configuration['component_dtype'], count=frame_samples*2).reshape(-1, 2)
        metadata = iq_metadata(ROOT/IQ)[0]
        voltage = (components[:,0].astype(float)+1j*components[:,1])/configuration['normalization_divisor']/float(metadata['ScaleFactor'])
        window = .5-.5*np.cos(2*np.pi*np.arange(segment_samples)/segment_samples)
        step_samples = int(segment_samples*(1-configuration['overlap_fraction']))
        expected_power_mw = np.mean([np.dot(abs(voltage[start:start+segment_samples])**2, window**2)/np.dot(window,window)
                                     for start in range(0,len(voltage)-segment_samples+1,step_samples)])
        spectrum = np.load(preview['array_references']['psd']['uri'])
        assert spectrum.sum()*float(metadata['SampleRate'])/len(spectrum) == pytest.approx(expected_power_mw,rel=1e-6)
        exported = client.post('/api/compute/exports',json={'run_id':run['id']}).json();execute(store,store.claim())
        assert store.run(exported['id'])['status']=='succeeded'
        verify_export(Path(store.run(exported['id'])['result_path'])/'result.zip')
        assert not list(tmp_path.rglob('*.shr')) and not list(tmp_path.rglob('*.iq'))


def test_unmatched_selected_background_does_not_silently_fall_back_to_iq_estimate(tmp_path):
    application = create_app(tmp_path);store = application.state.store
    pre = next((EXPERIMENT/'发射前').glob('*14h12m20s.shr')).relative_to(ROOT).as_posix()
    with TestClient(application) as client:
        imported = import_sources(client,[IQ,str(Path(IQ).with_suffix('.xml')).replace('\\','/'),pre])
        run = client.post('/api/compute/runs',json={'task_kind':'occupancy','session_id':imported['session_id'],'record_limit':1}).json()
        execute(store,store.claim());result = store.result(run['id'])
        assert result['background_reference']['matches'][0]['status']=='unavailable'
        assert all(summary['channel_occupancy_ratio'] is None and summary['valid_s']==0 for summary in result['summaries'])
        decisions = client.get('/api/compute/runs/'+run['id']+'/records',params={'kind':'OccupancyDecision'}).json()['rows']
        assert all(item['noise_reference_method']=='unavailable_measured_background' for item in decisions)

def test_automatic_background_for_two_bands_and_removal_of_completed_records(tmp_path):
    """同实验跨频段只导入IQ/XML，逐份判决、拒绝和版本/导出移除均走真实API。"""
    early_iq = '数据源1/0828PM-1-2/800M/IQREC-08-28-26-14h53m13s402.iq'
    paths = [item for iq in (early_iq, IQ) for item in (iq, iq[:-3]+'.xml')]
    application = create_app(tmp_path)
    store = application.state.store
    with TestClient(application) as client:
        session = import_sources(client, paths)
        run = client.post('/api/compute/runs', json={'task_kind':'occupancy','session_id':session['session_id'],'record_limit':1}).json()
        endpoint = '/api/compute/runs/'+run['id']
        assert client.delete(endpoint).status_code >= 400
        execute(store,store.claim())
        reference = store.result(run['id'])['background_reference']
        assert sorted(item['status'] for item in reference['matches']) == ['matched','unavailable']
        decisions = client.get(endpoint+'/records',params={'kind':'OccupancyDecision','limit':200}).json()['rows']
        assert {'measured_shr_background_floor_v1','unavailable_measured_background'} == {item['noise_reference_method'] for item in decisions}
        exported = client.post('/api/compute/exports',json={'run_id':run['id']}).json()
        execute(store,store.claim())
        assert set(client.delete(endpoint).json()['removed_ids']) == {run['id'],exported['id']}
        assert not client.get('/api/compute/runs').json()
        assert len(client.get('/api/compute/imports/'+session['session_id']).json()['files']) == 4
