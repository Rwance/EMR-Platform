"""Transport and progress API shared by browser uploads and mounted sources."""
from fastapi import Request
from pydantic import BaseModel,ConfigDict,Field
from .raw_ingest import RawStore
from .common import clean,api_time

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
class NewImport(Strict):name:str;mode:str='upload'
class Scan(Strict):root_id:str;relative_path:str=''
class Asset(Strict):relative_path:str;size:int=Field(ge=0)
class Complete(Strict):sha256:str|None=None
class Process(Strict):
    asset_ids:list[str]=Field(default_factory=list)
    frame_ms:float=Field(default=10,gt=0,le=1000)
    nperseg:int=Field(default=8192,ge=32,le=65536)
    start_sample:int=Field(default=0,ge=0)
    max_samples:int|None=Field(default=None,gt=0)
class Action(Strict):action:str

def mount_raw(app,store):
    raw=RawStore(store)
    @app.get('/api/source-roots')
    def roots():return raw.roots()
    @app.get('/api/raw-imports')
    def imports():return raw.sessions()
    @app.post('/api/raw-imports',status_code=201)
    def create(body:NewImport):return raw.create(body.name,body.mode)
    @app.get('/api/raw-imports/{sid}')
    def info(sid:str):return raw.session(sid)
    @app.get('/api/raw-imports/{sid}/assets')
    def assets(sid:str,limit:int=100,offset:int=0):return api_time(raw.assets(sid,limit,offset))
    @app.post('/api/raw-imports/{sid}/scan',status_code=202)
    def scan(sid:str,body:Scan):
        if raw.session(sid)['mode']!='registered':raise ValueError('远程客户端请上传文件，不能读取本机盘符')
        raw.source(body.root_id,body.relative_path)
        return store.queue('raw_scan',config={'session_id':sid,**body.model_dump()})
    @app.post('/api/raw-imports/{sid}/assets',status_code=201)
    def declare(sid:str,body:Asset):return api_time(raw.declare_upload(sid,body.relative_path,body.size))
    @app.get('/api/raw-assets/{aid}/upload-state')
    def state(aid:str):return api_time(raw.upload_state(aid))
    @app.put('/api/raw-assets/{aid}/parts/{n}')
    async def part(aid:str,n:int,request:Request):
        expected=request.headers.get('X-SHA256')
        if not expected:raise ValueError('缺少块SHA256')
        return await raw.part(aid,n,request,expected)
    @app.post('/api/raw-assets/{aid}/complete',status_code=202)
    def complete(aid:str,body:Complete):
        a=raw.asset(aid);return store.queue('raw_seal',config={'session_id':a['session_id'],'asset_id':aid,'sha256':body.sha256})
    @app.post('/api/raw-imports/{sid}/process',status_code=202)
    def process(sid:str,body:Process):
        raw.session(sid);return store.queue('raw_process',config={'session_id':sid,**body.model_dump()})
    @app.get('/api/processing-jobs/{id}')
    def job(id:str):return {'run':store.run(id),**raw.summary(id)}
    @app.post('/api/processing-jobs/{id}/actions')
    def action(id:str,body:Action):return raw.action(id,body.action)
    @app.get('/api/processing-jobs/{id}/records')
    def records(id:str,kind:str|None=None,frequency_hz:float|None=None,limit:int=100,cursor:int=0):return raw.records(id,kind,frequency_hz,limit,cursor)
