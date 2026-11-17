import os
"""Current real-import workflow. Temporary fixtures are removed after this run."""
import json,hashlib,struct,zipfile
from pathlib import Path
import numpy as np
import pytest
from fastapi.testclient import TestClient
from emr.store import Store
from emr.collections import Collections,role
from emr.pipeline import run_sync
from emr.common import write_json,read_json
from emr.shr import header,sweep
from emr.noise import estimate

def iq(folder):
    # Known encoding, not a persisted simulation dataset or frontend fake result.
    folder.mkdir(parents=True,exist_ok=True);n=4000;fs=100000;rng=np.random.default_rng(2)
    z=30*(rng.normal(size=n)+1j*rng.normal(size=n))+300*np.exp(2j*np.pi*10000*np.arange(n)/fs)
    (folder/'sample.iq').write_bytes(np.column_stack([z.real,z.imag]).astype('<i2').tobytes())
    (folder/'sample.xml').write_text(f'<IQ><DataType>Complex Short</DataType><SampleRate>{fs}</SampleRate><CenterFrequency>800000000</CenterFrequency><SampleCount>{n}</SampleCount><EpochNanos>1787899993422993664</EpochNanos><SerialNumber>temporary-unit-check</SerialNumber><IFBandwidth>{fs}</IFBandwidth></IQ>')

def register(tmp_path,monkeypatch):
    source=tmp_path/'source';iq(source/'800M');(source/'empty.xml').write_bytes(b'')
    monkeypatch.setenv('EMR_RAW_ROOTS',json.dumps([str(source)]))
    store=Store(tmp_path/'runtime');service=Collections(store);col=service.create('temporary workflow','registered')
    run_sync(store,'raw_scan',config={'session_id':col['session_id'],'root_id':'0','relative_path':''})
    return store,service,col

def test_analysis_without_review_noise_iq_and_export(tmp_path,monkeypatch):
    store,service,col=register(tmp_path,monkeypatch)
    cfg={'collection_id':col['id'],'session_id':col['session_id']}
    job=run_sync(store,'raw_analysis',config=cfg);r=store.result(job['id'])
    assert job['status']=='partial' and len(r['file_issues'])==1
    assert r['capabilities']['field']['status']=='unavailable'
    assert r['capabilities']['trajectory']['status']=='unavailable'
    assert r['raw_counts']['spectrum']==4
    assert not (store.data/'raw_ingestion/prepared'/job['id']).exists()
    group=r['groups'][0];occ=store.result(group['run_id'])
    assert all(d['threshold_db']==3 for d in occ['decisions'])
    assert all(d['quality']&16 for d in occ['decisions'])
    assert (int(group['end_ns'])-int(group['start_ns']))==40_000_000
    exp=run_sync(store,'export',config={'run_id':job['id']})
    with zipfile.ZipFile(Path(exp['result_path'])/'result.zip') as z:
        assert z.testzip() is None
        assert any(n.startswith('tasks/') and n.endswith('/result.json') for n in z.namelist())
        assert 'raw_provenance.json' in z.namelist()
        manifest=json.loads(z.read('manifest.json'))
        for name,sha in manifest['files'].items():
            assert '\\' not in name and hashlib.sha256(z.read(name)).hexdigest()==sha
        exported=json.loads(z.read('result.json'))
        assert isinstance(exported['collection_summaries'][0]['start_ns'],str)
    # Re-running cannot double-count identical files or mutate previous result.
    second=run_sync(store,'raw_analysis',config=cfg);r2=store.result(second['id'])
    assert store.result(r2['groups'][0]['run_id'])['counts']==occ['counts']

def test_noise_constant_floor_with_narrow_tone():
    p=np.ones(2048)*2.;p[1000]=2000
    n,meta=estimate(p,np.ones(2048,bool),1000)
    assert abs(n[1000]-10*np.log10(2))<.05
    assert meta['quality']&16 and meta['quality']&64

def test_noise_missing_region_is_not_zero():
    n,_=estimate(np.ones(200),np.zeros(200,bool),100)
    assert np.isnan(n).all()

def test_shr_actual_header_and_frequency_support():
    paths=list((Path(os.environ.get('EMR_TEST_RAW_ROOT', str(Path(__file__).parent / 'real_data'))) / '数据源1/0828PM-1-2/发射前').glob('*14h12m20s.shr'))
    if not paths:pytest.skip('真实SHR路径不可访问')
    h=header(paths[0]);r,v=sweep(paths[0],h,0)
    assert h['sweep_count']==460 and h['bins']==153576
    assert h['rbw_hz']==100000 and h['step_hz']>25000
    assert r['time_ns']=='1787897540597000000' and np.isfinite(v).all()

def test_shr_rejects_zero_header(tmp_path):
    f=tmp_path/'bad.shr';f.write_bytes(bytes(500))
    with pytest.raises(ValueError,match='签名'):header(f)

def test_real_high_resolution_shr_not_rejected_by_arbitrary_bin_cap():
    files=list((Path(os.environ.get('EMR_TEST_RAW_ROOT', str(Path(__file__).parent / 'real_data'))) / '数据源1/0828PM-1-2/3400M').glob('*14h51m27s.shr'))
    if not files:pytest.skip('真实高分辨率SHR不可访问')
    h=header(files[0]);assert h['bins']==2097153 and h['sweep_count']==40
    r,v=sweep(files[0],h,39);assert len(v)==2097153

def test_role_not_identity():
    assert role('0828/发射前/a.shr')=='pre_background'
    assert role('0828/任务中背景信号/a.shr')=='task_background'
    assert role('0828/800M/a.iq')=='measurement'

@pytest.mark.parametrize('frequency',[678e6,800e6,2400e6,3300e6,3400e6,3460e6])
def test_default_window_contains_complete_channel(frequency):
    from emr.algorithms.occupancy import channel_bounds,channel_width
    from emr.collections import _channels
    w=channel_width(frequency);n=max(1,int(np.ceil(1e6/w)));left=channel_bounds(frequency)[0]-(n//2)*w
    bands=_channels(left,left+n*w)
    assert bands and any(b['low_hz']<=frequency<b['high_hz'] for b in bands)

def test_upload_browser_contract_and_path_guard(tmp_path,monkeypatch):
    monkeypatch.setenv('EMR_DATA_DIR',str(tmp_path/'api'))
    from emr.api import create_app
    app=create_app(tmp_path/'api');client=TestClient(app)
    c=client.post('/api/collections',json={'name':'upload check','mode':'upload'}).json()
    sid=c['session_id'];data=b'raw-file-example'
    a=client.post(f'/api/raw-imports/{sid}/assets',json={'relative_path':'自由文件夹/样例.bin','size':len(data)}).json()
    r=client.put(f'/api/raw-assets/{a["id"]}/parts/0',headers={'X-SHA256':hashlib.sha256(data).hexdigest()},content=data)
    assert r.status_code==200
    j=client.post(f'/api/raw-assets/{a["id"]}/complete',json={}).json()
    run_sync_state=app.state.store;run_sync_state.update(j['id'],status='running')
    from emr.pipeline import execute
    execute(run_sync_state,run_sync_state.run(j['id']))
    assert client.get(f'/api/raw-assets/{a["id"]}/upload-state').json()['asset']['state']=='ready'
    assert client.post(f'/api/raw-imports/{sid}/assets',json={'relative_path':'../escape','size':1}).status_code==422
    assert '/api/scenarios' not in app.openapi()['paths']
    assert '/api/collections/{ident}/analyses' in app.openapi()['paths']
    documentation=client.get('/docs');assert documentation.status_code==200
    assert 'cdn.jsdelivr.net' not in documentation.text and '<script src=' not in documentation.text

def test_source_tree_traversal_rejected(tmp_path,monkeypatch):
    root=tmp_path/'mounted';root.mkdir();(root/'子目录').mkdir()
    monkeypatch.setenv('EMR_RAW_ROOTS',json.dumps([str(root)]));monkeypatch.setenv('EMR_DATA_DIR',str(tmp_path/'api'))
    from emr.api import create_app
    client=TestClient(create_app(tmp_path/'api'))
    assert client.get('/api/source-tree',params={'root_id':'0'}).json()['entries'][0]['name']=='子目录'
    assert client.get('/api/source-tree',params={'root_id':'0','relative_path':'..'}).status_code==422

def test_failed_parent_recovery_uses_parse_checkpoint(tmp_path,monkeypatch):
    store,service,col=register(tmp_path,monkeypatch)
    original=__import__('emr.collections',fromlist=['_backgrounds'])._backgrounds
    def fail(*args):raise RuntimeError('intentional interrupt after parse')
    monkeypatch.setattr('emr.collections._backgrounds',fail)
    with pytest.raises(RuntimeError):run_sync(store,'raw_analysis',config={'collection_id':col['id'],'session_id':col['session_id']})
    parent=next(r for r in store.runs() if r['task']=='raw_analysis');parse_id=service.step(parent['id'],'parse')['id']
    monkeypatch.setattr('emr.collections._backgrounds',original)
    service.raw.action(parent['id'],'resume');r=store.claim()
    from emr.pipeline import execute
    execute(store,r)
    assert store.run(parent['id'])['status']=='partial'
    assert store.result(parent['id'])['parse_run_id']==parse_id

def test_normalized_locations_through_same_collection(tmp_path,monkeypatch):
    source=tmp_path/'normalized';source.mkdir()
    t=1787899993000000000
    write_json(source/'public.json',{'schema_version':'1.0','start_ns':str(t),'end_ns':str(t+20_000_000_001),'duration_s':20,'step_s':10,'bands':[{'id':'b','low_hz':800e6,'high_hz':800025000}],'bounds_m':[-10,-10,50,50]})
    write_json(source/'locations.json',[{'id':str(i),'time_ns':str(t+i*10**10),'x_m':i,'y_m':2*i,'band_id':'b','coordinate_frame':'ENU','quality':128} for i in range(3)])
    monkeypatch.setenv('EMR_RAW_ROOTS',json.dumps([str(source)]));s=Store(tmp_path/'runtime');service=Collections(s);c=service.create('normalized','registered')
    run_sync(s,'raw_scan',config={'session_id':c['session_id'],'root_id':'0'})
    j=run_sync(s,'raw_analysis',config={'collection_id':c['id'],'session_id':c['session_id']});r=s.result(j['id'])
    assert j['status']=='succeeded' and r['capabilities']['trajectory']['status']=='available'
    tr=s.result(r['groups'][0]['run_id']);assert len(tr['fixes'])==3
    assert all(p['source_id'] is None for p in tr['points'])

def test_normalized_field_requires_calibration_and_keeps_null_holes(tmp_path,monkeypatch):
    source=tmp_path/'field';source.mkdir();t='1787899993000000000'
    write_json(source/'public.json',{'schema_version':'1.0','task_view':'field','start_ns':t,'end_ns':str(int(t)+1),'duration_s':1e-9,'step_s':60,'bands':[{'id':'b','low_hz':800e6,'high_hz':800025000}],'bounds_m':[-10,-10,40,40],'grid_m':10,'height_m':10,'field_definition':{'height_datum':'local','polarization':'vertical','detector':'RMS'}})
    write_json(source/'calibrations.json',[{'id':'c','verified':True,'kind':'field','provenance':'temporary_analytic_check'}])
    poses=[];fields=[]
    for i,(x,y) in enumerate([(0,0),(20,0),(0,20)]):
        poses.append({'id':str(i),'station_id':str(i),'time_ns':t,'x_m':x,'y_m':y,'z_m':10,'heading_deg':0})
        fields.append({'id':'f'+str(i),'station_id':str(i),'time_ns':t,'pose_id':str(i),'band_id':'b','value':-60,'unit':'dBV/m','height_m':10,'height_datum':'local','polarization':'vertical','detector':'RMS','bandwidth_hz':25000,'calibration_id':'c','quality':0})
    write_json(source/'poses.json',poses);write_json(source/'field.json',fields)
    monkeypatch.setenv('EMR_RAW_ROOTS',json.dumps([str(source)]));s=Store(tmp_path/'runtime');c=Collections(s).create('field','registered')
    run_sync(s,'raw_scan',config={'session_id':c['session_id'],'root_id':'0'})
    j=run_sync(s,'raw_analysis',config={'collection_id':c['id'],'session_id':c['session_id'],'idw_radius_m':30});r=s.result(j['id']);g=r['groups'][0]
    f=s.result(g['run_id']);sl=f['slices'][0];v=np.load(Path(s.run(g['run_id'])['result_path'])/sl['arrays']['values'])
    assert np.isfinite(v).any() and np.isnan(v).any()
    assert np.allclose(v[np.isfinite(v)],-60)

@pytest.mark.parametrize('corrupt',[False,True])
def test_recovery_does_not_publish_unverified_file_rename(tmp_path,corrupt):
    from emr.common import digest
    s=Store(tmp_path/'runtime');r=s.queue('spectrum',initial_status='running');d=s.data/'runs'/r['id'];d.mkdir()
    write_json(d/'result.json',{'metadata':{'run_id':r['id']},'diagnostic_only':True})
    write_json(d/'artifact_manifest.json',{'request_hash':r['config_hash'],'publish_status':'succeeded','files':{'result.json':digest(d/'result.json')}})
    if corrupt:(d/'result.json').write_text('{}')
    s.recover();assert s.run(r['id'])['status']==('failed' if corrupt else 'succeeded')

def test_collection_window_uses_interval_union_not_average_percentages():
    from emr.collection_stats import aggregate
    band={'id':'b','low_hz':800e6,'high_hz':800025000}
    data={
      'a':{'summaries':[{'id':'s1','station_id':'S','band_id':'b','quality':16}],'point_statistics':[{}],'regional':[{'band_id':'b','cells':[{'start_ns':0,'end_ns':10**10,'state':'OCCUPIED'},{'start_ns':10**10,'end_ns':2*10**10,'state':'IDLE'}]}]},
      'b':{'summaries':[{'id':'s2','station_id':'S','band_id':'b','quality':16}],'point_statistics':[{}],'regional':[{'band_id':'b','cells':[{'start_ns':5*10**9,'end_ns':15*10**9,'state':'OCCUPIED'}]}]}}
    class Reader:
        def result(self,key):return data[key]
    groups=[{'task':'occupancy','run_id':k,'start_ns':'0','end_ns':'20000000000','bands':[band]} for k in data]
    r=aggregate(Reader(),groups,{'start':'0','end':str(600*10**9)})['collection_summaries'][0]
    assert r['occupied_s']==15 and r['valid_s']==20
    assert r['occ_ratio']==.75 and r['coverage_ratio']==20/600

def test_query_views_compress_support_without_mutating_results(tmp_path):
    from emr.result_views import get_view,occupancy_view,compress
    from emr.common import digest
    s=Store(tmp_path/'runtime');r=s.queue('raw_analysis',initial_status='running');d=s.data/'runs'/r['id'];d.mkdir()
    cells=[{'start_ns':0,'end_ns':10,'state':'IDLE','stations':['S'],'evidence_ids':['s'],'conflict':False},{'start_ns':10,'end_ns':20,'state':'IDLE','stations':['S'],'evidence_ids':['s'],'conflict':False},{'start_ns':20,'end_ns':30,'state':'UNOBSERVED','stations':[],'evidence_ids':[],'conflict':False}]
    write_json(d/'result.json',{'metadata':{'run_id':r['id']},'collection_id':'c','collection_summaries':[{'id':'s','band_id':'b'}],'collection_regional':[{'band_id':'b','cells':cells}],'collection_events':[]})
    s.update(r['id'],status='succeeded',result_path=str(d));before=digest(d/'result.json')
    summary,_=get_view(s,r['id']);assert 'collection_regional' not in summary
    view=occupancy_view(s,r['id'],'b');assert len(view['regional'][0]['cells'])==2
    assert view['regional'][0]['cells'][0]['end_ns']==20
    assert view['regional'][0]['cells'][1]['state']=='UNOBSERVED'
    assert digest(d/'result.json')==before
