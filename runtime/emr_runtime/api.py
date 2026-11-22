from __future__ import annotations
from pathlib import Path
from typing import Any,Literal
import json,shutil,time
import numpy as np
from fastapi import FastAPI,HTTPException,Request,UploadFile,File
from fastapi.responses import JSONResponse,FileResponse,HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field,ConfigDict
from .common import ROOT,BUILD_ID,DEFAULT_ALGORITHM,Quality,quality_names,api_time,clean,read_json,digest,inside,uid,to_ns,write_json
from .store import Store
from .io import import_batch,ObservationStore,ALLOWED
from .frontend_delivery import FrontendFiles, frontend_version

class StrictModel(BaseModel):model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
class ImportBody(StrictModel):path:str;name:str='导入批次'
class RunBody(StrictModel):
    batch_id:str
    task:Literal['occupancy','field','trajectory']
    config:dict=Field(default_factory=dict)
    idempotency_key:str|None=None
class ExportBody(StrictModel):run_id:str;template_version:str='emr-internal-v1'
class EvaluateBody(StrictModel):batch_id:str;run_ids:dict[str,str]
class ReviewBody(StrictModel):
    run_id:str;track_id:str;source_id:str;note:str
    confirmed_event_ids:list[str]=Field(default_factory=list)
    occupancy_run_id:str|None=None

def create_app(data=None):
    store=Store(data);app=FastAPI(title='电磁态势融合重建数据平台',version='2.0.0',description='真实原始资料接入与自动分析；精度及官方模板兼容性按实际证据说明',docs_url=None,redoc_url=None);app.state.store=store
    @app.get('/docs',response_class=HTMLResponse,include_in_schema=False)
    def local_documentation():
        from html import escape
        schema=app.openapi();rows=[]
        for path,methods in schema['paths'].items():
            for method,operation in methods.items():
                rows.append('<details><summary>'+escape(method.upper()+' '+path)+'</summary><pre>'+escape(json.dumps(operation,ensure_ascii=False,indent=2))+'</pre></details>')
        models=escape(json.dumps(schema.get('components',{}),ensure_ascii=False,indent=2))
        return '<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><title>离线API文档</title><style>body{font:15px sans-serif;max-width:1100px;margin:35px auto;padding:20px;color:#17464d}details{margin:12px 0;padding:12px;border:1px solid #dce5e7}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>本地API与OpenAPI契约</h1><p>本页无需CDN或外网。<a href="/openapi.json">读取完整OpenAPI JSON</a> · <a href="/">返回平台</a></p><h2>可直接执行的只读调用</h2><pre>curl.exe http://127.0.0.1:8768/api/health</pre><h2>业务接口</h2>'+''.join(rows)+'<h2>请求与响应结构</h2><pre>'+models+'</pre></html>'
    from .domain_api import mount_domains
    mount_domains(app,store)
    from .collection_api import mount_collections
    mount_collections(app,store)
    from .raw_api import mount_raw
    mount_raw(app,store)
    from .workbench.api import mount_workbench
    mount_workbench(app,store)
    from .calculation.api import mount_calculations
    mount_calculations(app,store)
    from .workspaces import mount_workspaces
    mount_workspaces(app,store)
    @app.exception_handler(KeyError)
    async def missing(req,e):return JSONResponse(status_code=404,content={'detail':str(e)})
    @app.exception_handler(ValueError)
    async def invalid(req,e):return JSONResponse(status_code=422,content={'detail':str(e)})
    @app.exception_handler(PermissionError)
    async def denied(req,e):return JSONResponse(status_code=403,content={'detail':str(e)})
    @app.exception_handler(FileNotFoundError)
    async def absent(req,e):return JSONResponse(status_code=422,content={'detail':'缺少规范内部格式所需文件：'+str(e)})
    @app.get('/api/health')
    def health():
        p=store.data/'worker_heartbeat.json';hb=read_json(p) if p.exists() else None
        return {'status':'ok','build_id':BUILD_ID,'frontend':frontend_version(ROOT/'ui'/'dist'),'worker':hb,'worker_alive':bool(p.exists() and time.time()-p.stat().st_mtime<15),'worker_build_matches':bool(hb and hb.get('build_id')==BUILD_ID),'runtime_contract_version':1,'data_dir':str(store.data),'database':'sqlite','offline':True}
    @app.get('/api/config')
    def configuration():return {'algorithm':DEFAULT_ALGORITHM,'quality_flags':{q.name:q.value for q in Quality},'extensions':{'enabled':False,'reason':'需要独立数据验证及必要物理参数'},'units':{'frequency':'Hz','distance':'m','angle':'degree','api_time':'ISO8601或十进制纳秒字符串'}}
    @app.get('/api/datasets')
    def datasets():return store.datasets()
    @app.get('/api/datasets/{id}')
    def dataset(id:str):return api_time(store.dataset(id))
    @app.post('/api/imports',status_code=201)
    def imports(body:ImportBody):return api_time(import_batch(store,Path(body.path),body.name))
    @app.post('/api/import-files',status_code=201)
    async def import_files(files:list[UploadFile]=File(...)):
        folder=store.data/'tmp'/uid('upload-');folder.mkdir()
        try:
            for f in files:
                name=Path(f.filename or '').name
                if name!=f.filename:raise ValueError('文件名包含目录')
                # Store unknown formats too so importer explicitly quarantines them.
                with (folder/name).open('wb') as out:
                    while chunk:=await f.read(1024*1024):out.write(chunk)
            return api_time(import_batch(store,folder,'上传批次'))
        finally:shutil.rmtree(folder)
    @app.get('/api/runs')
    def runs():return store.runs()
    @app.post('/api/runs',status_code=202)
    def run(body:RunBody):
        cfg={**DEFAULT_ALGORITHM,**body.config}
        from .real_gate import check_real_task
        check_real_task(ObservationStore(Path(store.dataset(body.batch_id)['path'])/'observations').select(cfg),body.task,cfg)
        if cfg['threshold_db']!=3 or cfg['idw_max_neighbors']!=8 or cfg['idw_power']!=2:raise ValueError('基础规则3dB、最多8点、p=2固定')
        if not 0<cfg['idw_radius_m']<=2000 or cfg['max_combinations']>256:raise ValueError('算法参数超出CPU资源范围')
        if any(cfg['extensions'].values()):raise ValueError('条件性扩展当前关闭，所需真实验证未满足')
        return api_time(store.queue(body.task,body.batch_id,cfg,body.idempotency_key))
    @app.get('/api/runs/{id}')
    def status(id:str):return api_time(store.run(id))
    @app.get('/api/runs/{id}/result')
    def result(id:str,detail:bool=False):
        if not detail and store.run(id)['task']=='raw_analysis':
            from .result_views import get_view
            return api_time(get_view(store,id)[0])
        return api_time(store.result(id))
    def task_result(id,task):
        r=store.run(id)
        if task=='occupancy' and r['task']=='raw_analysis':
            result=store.result(id)
            return {'metadata':{**result['metadata'],'statistics_window':result.get('statistics_window')},'summaries':result.get('collection_summaries',[]),'regional':result.get('collection_regional',[]),'events':result.get('collection_events',[]),'decisions':[],'point_statistics':[],'source_statistics':[],'counts':{'scope':'collection_window'}}
        if r['task']!=task and not (task=='trajectory' and r['task']=='review'):raise ValueError('任务类型与结果接口不一致')
        return store.result(id)
    @app.get('/api/occupancy')
    def occupancy(run_id:str,station_id:str|None=None,band_id:str|None=None,cursor:int=0,limit:int=200,start:str|None=None,end:str|None=None):
        if store.run(run_id)['task']=='raw_analysis':
            from .result_views import occupancy_view
            r=occupancy_view(store,run_id,band_id)
        else:r=task_result(run_id,'occupancy')
        ds=[d for d in r['decisions'] if (not station_id or d['station_id']==station_id) and (not band_id or d['band_id']==band_id) and (not start or int(d['end_ns'])>to_ns(start)) and (not end or int(d['start_ns'])<to_ns(end))]
        from .algorithms.occupancy import support_metrics
        # Add support context to legacy immutable results without rewriting their saved values.
        summaries=[{**s,**support_metrics(s['occupied_s'],s['valid_s'],(int(s['end_ns'])-int(s['start_ns']))/1e9,s.get('invalid_s',0))} for s in r['summaries'] if (not station_id or s['station_id']==station_id) and (not band_id or s['band_id']==band_id)]
        size=max(1,min(limit,2000));cursor=max(cursor,0)
        return api_time({'metadata':r['metadata'],'summaries':summaries,'summary_scope':'saved_run_window; start/end filter decision rows only','events':[e for e in r['events'] if not band_id or e['band_id']==band_id],'decisions':ds[cursor:cursor+size],'next_cursor':cursor+size if cursor+size<len(ds) else None,'total':len(ds),'regional':[v for v in r['regional'] if not band_id or v['band_id']==band_id],'point_statistics':r['point_statistics'],'source_statistics':r['source_statistics'],'iq_validation':r.get('iq_validation'),'counts':r['counts']})
    @app.get('/api/field')
    def field(run_id:str,time_ns:str|None=None,band_id:str|None=None,height_m:float|None=None,grid_i:int|None=None,grid_j:int|None=None,stride:int=1):
        r=task_result(run_id,'field');ss=[s for s in r['slices'] if (not band_id or s['band_id']==band_id) and (height_m is None or abs(s['height_m']-height_m)<.1)]
        if time_ns is None:return api_time({'slices':[{k:v for k,v in s.items() if k not in ('samples','excluded')} for s in ss],'issues':r['issues'],'raw_receiver_values':r['raw_receiver_values']})
        target=to_ns(time_ns);sl=next((s for s in ss if int(s['time_ns'])==target),None)
        if sl is None:return {'slice':None,'reason':'该时刻/频段/高度无有效切片'}
        base=Path(store.run(run_id)['result_path']);arrays={k:np.load(inside(base,v),mmap_mode='r') for k,v in sl['arrays'].items()}
        if grid_i is not None and grid_j is not None:
            if not 0<=grid_i<sl['shape'][1] or not 0<=grid_j<sl['shape'][0]:raise ValueError('网格索引越界')
            ix=arrays['used_indices'][grid_j,grid_i];samples=[sl['samples'][int(i)] for i in ix if i>=0]
            return api_time({'slice':sl,'grid_i':grid_i,'grid_j':grid_j,'value':arrays['values'][grid_j,grid_i],'support_count':arrays['support_count'][grid_j,grid_i],'nearest_m':arrays['nearest_m'][grid_j,grid_i],'reason':int(arrays['reason'][grid_j,grid_i]),'samples':samples,'evidence_ids':[id for s in samples for id in s['evidence_ids']]})
        stride=max(1,min(stride,20));return api_time({'slice':sl,'values':arrays['values'][::stride,::stride],'support_count':arrays['support_count'][::stride,::stride],'nearest_m':arrays['nearest_m'][::stride,::stride],'mask':np.isfinite(arrays['values'][::stride,::stride]),'reason':arrays['reason'][::stride,::stride],'stride':stride})
    @app.get('/api/tracks')
    def tracks(run_id:str,source_id:str|None=None,start:str|None=None,end:str|None=None):
        r=task_result(run_id,'trajectory');points=[p for p in r['points'] if (not source_id or p['source_id']==source_id) and (not start or int(p['time_ns'])>=to_ns(start)) and (not end or int(p['time_ns'])<to_ns(end))]
        return api_time({**r,'points':points,'auxiliary_decisions':[]})
    @app.get('/api/spectrum')
    def spectrum(batch_id:str,time_ns:str,station_id:str|None=None):
        obs=ObservationStore(Path(store.dataset(batch_id)['path'])/'observations');target=to_ns(time_ns);rows=[r for r in obs.rows('spectrum') if r['start_ns']<=target<r['end_ns'] and (not station_id or r['station_id']==station_id)]
        if not rows:return {'frame':None,'reason':'该时刻未观测，不表示空闲'}
        r=rows[0];index=r['array_index'];valid=obs.array('valid.npy')[index] if obs.path('valid.npy').exists() else np.isfinite(obs.array('psd.npy')[index])
        return api_time({'frame':r,'freq_edges_hz':obs.public['freq_edges_hz'],'psd':obs.array('psd.npy')[index],'noise':obs.array('noise.npy')[index],'valid':valid})
    @app.get('/api/evidence/{id}')
    def evidence(id:str,batch_id:str|None=None,run_id:str|None=None):
        if id.startswith('asset-'):
            from .raw_ingest import RawStore
            asset=RawStore(store).asset(id)
            if not asset['sha256'] or digest(Path(asset['path']))!=asset['sha256']:raise HTTPException(409,'原始资料未校验或内容已变化')
            return api_time({'records':[{'record':{**asset,'kind':'RawSourceFile','checksum_verified':True}}]})
        if id.startswith('decision-'):
            with store.connect() as c:row=c.execute('SELECT * FROM raw_decision WHERE id=?',(id,)).fetchone()
            if row is None:raise KeyError('审核版本不存在')
            return {'records':[{'record':{'id':id,'kind':'RawReviewDecision','created':row['created'],**json.loads(row['payload'])}}]}
        if id.startswith('r-'):
            run=store.run(id);return api_time({'run':run,'artifact_manifest':read_json(Path(run['result_path'])/'artifact_manifest.json') if run['result_path'] else None})
        try:records=store.evidence(id,batch_id,run_id)
        except KeyError:
            with store.connect() as c:raw_record=c.execute("SELECT payload FROM raw_record WHERE json_extract(payload,'$.id')=? LIMIT 1",(id,)).fetchone()
            if not raw_record:raise
            r=json.loads(raw_record[0]);r['evidence_ids']=[r['asset_id']]
            return api_time({'records':[{'record':r}]})
        for entry in records:
            r=entry['record']
            if r['kind']=='RawFile':
                p=Path(store.dataset(entry['batch_id'])['path'])/'observations'/r['filename']
                if digest(p)!=r['sha256']:raise HTTPException(409,'原始文件校验和不符')
                r['checksum_verified']=True
        return api_time({'records':records})
    @app.post('/api/exports',status_code=202)
    def exports(body:ExportBody):
        if body.template_version!='emr-internal-v1':raise ValueError('正式模板未提供，只支持规范内部格式')
        r=store.run(body.run_id);store.result(r['id']);return api_time(store.queue('export',r['batch_id'],{'run_id':r['id'],'template_version':body.template_version},parent_id=r['id']))
    @app.get('/api/exports/{id}')
    def export_state(id:str):
        r=store.run(id);return {'run':api_time(r),'result':api_time(store.result(id)) if r['status'] in ('succeeded','partial') else None,'download_url':f'/api/exports/{id}/download' if r['status']=='succeeded' else None}
    @app.get('/api/exports/{id}/download')
    def download(id:str):
        r=store.run(id)
        if r['task']!='export' or r['status']!='succeeded':raise ValueError('导出尚未成功')
        return FileResponse(Path(r['result_path'])/'result.zip',filename=f'emr-{id}.zip')
    @app.post('/api/evaluations',status_code=202)
    def evaluate(body:EvaluateBody):return api_time(store.queue('evaluate',body.batch_id,{'run_ids':body.run_ids}))
    @app.get('/api/evaluations/{id}')
    def evaluation(id:str):
        r=store.run(id)
        if r['task']!='evaluate':raise ValueError('非评估任务')
        return api_time(store.result(id))
    @app.post('/api/reviews',status_code=202)
    def review(body:ReviewBody):
        base=store.run(body.run_id)
        if base['task'] not in ('trajectory','review'):raise ValueError('仅轨迹身份可复核')
        if not body.note.strip() or not body.source_id.strip():raise ValueError('必须填写身份与复核依据')
        return api_time(store.queue('review',base['batch_id'],body.model_dump(),parent_id=base['id']))
    dist=ROOT/'ui'/'dist'
    if dist.exists():app.mount('/',FrontendFiles(directory=dist,html=True),name='frontend')
    return app

app=create_app()
