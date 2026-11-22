from pathlib import Path
import json
import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,model_validator
from typing import Literal
from .collections import Collections,role
from .common import api_time,read_json,inside,digest

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
class Create(Strict):name:str=Field(default='新实验',min_length=1,max_length=150);mode:Literal['upload','registered']='upload'
class Analysis(Strict):
    mode:Literal['full','preview']='full'
    force_reparse:bool=False
    asset_ids:list[str]=Field(default_factory=list)
    frame_ms:float=Field(default=10,ge=.1,le=1000)
    nperseg:int=Field(default=8192,ge=32,le=65536)
    preview_samples:int=Field(default=4_000_000,ge=32)
    frequency_mode:Literal['center_1mhz','all','custom']='center_1mhz'
    frequency_low_hz:float|None=None
    frequency_high_hz:float|None=None
    start:str|None=None
    end:str|None=None
    idw_radius_m:float|None=Field(default=None,gt=0,le=2000)
    field_step_s:float=Field(default=60,gt=0)
    trajectory:dict=Field(default_factory=dict)
    @model_validator(mode='after')
    def valid(self):
        if self.frequency_mode=='custom' and (self.frequency_low_hz is None or self.frequency_high_hz is None or self.frequency_high_hz<=self.frequency_low_hz):raise ValueError('请填写有效的起止频率')
        allowed={'speed_limit_mps','position_margin_m','max_gap_s','confirm_hits'}
        if set(self.trajectory)-allowed or any(not isinstance(v,(int,float)) or v<=0 for v in self.trajectory.values()):raise ValueError('轨迹配置须为正数的速度/余量/间隔/确认次数')
        return self

def mount_collections(app,store):
    service=Collections(store)
    @app.post('/api/collections',status_code=201)
    def create(body:Create):return service.create(body.name,body.mode)
    @app.get('/api/collections')
    def list_collections():return service.list()
    @app.get('/api/collections/{ident}')
    def info(ident:str):return api_time(service.get(ident))
    @app.get('/api/collections/{ident}/files')
    def files(ident:str,offset:int=0,limit:int=100):
        col=service.get(ident);page=service.raw.assets(col['session_id'],limit,offset)
        parse=col.get('latest',{}).get('parse_run_id')
        for r in page['rows']:
            r['role']=role(r['relative_path'])
            if parse:
                with store.connect() as c:w=c.execute('SELECT state,error FROM raw_work WHERE run_id=? AND asset_id=?',(parse,r['id'])).fetchone()
                if w:r['parse_state']=w['state'];r['parse_error']=w['error']
        return api_time(page)
    @app.post('/api/collections/{ident}/analyses',status_code=202)
    def analyze(ident:str,body:Analysis):
        col=service.get(ident);sid=col['session_id'];n=sum(r['n'] for r in col['session']['assets_by_state'])
        if not n:raise ValueError('请先选择并导入文件')
        total_bytes=sum(r.get('bytes') or 0 for r in col['session']['assets_by_state'])
        if n>5000 or total_bytes>50*1024**3:raise ValueError('本次资料超过单实验5000文件/50GiB处理上限，请按实验目录分批选择；尚未启动计算')
        if any(r['state']=='uploading' for r in col['session']['assets_by_state']):raise ValueError('还有文件未完成上传，先完成上传或选择其他实验')
        with store.connect() as c:
            active=c.execute("SELECT id FROM runs WHERE task='raw_analysis' AND json_extract(config,'$.collection_id')=? AND status IN ('queued','running')",(ident,)).fetchone()
        if active:return store.run(active['id'])
        return api_time(store.queue('raw_analysis',config={'collection_id':ident,'session_id':sid,**body.model_dump(exclude_none=True)}))
    @app.get('/api/collections/{ident}/analyses')
    def analyses(ident:str):return service.get(ident)['analyses']
    @app.get('/api/source-tree')
    def browse(root_id:str,relative_path:str='',offset:int=0,limit:int=100):
        path=service.raw.source(root_id,relative_path)
        if not path.is_dir():raise ValueError('请选择目录进行浏览')
        root=service.raw.source(root_id,'');items=sorted(path.iterdir(),key=lambda p:(not p.is_dir(),p.name.lower()))
        items=[p for p in items if p.resolve().is_relative_to(root.resolve())]
        return {'relative_path':path.relative_to(root).as_posix(),'parent':path.parent.relative_to(root).as_posix() if path!=root else None,'total':len(items),'entries':[{'name':p.name,'relative_path':p.relative_to(root).as_posix(),'directory':p.is_dir(),'bytes':p.stat().st_size if p.is_file() else None} for p in items[max(0,offset):max(0,offset)+min(500,max(1,limit))]]}
    @app.get('/api/background-comparisons')
    def backgrounds(run_id:str):
        run=store.run(run_id)
        if run['task']!='raw_analysis':raise ValueError('不是实验分析版本')
        from .result_views import get_view
        result=get_view(store,run_id)[0];rows=[]
        for b in result.get('backgrounds',[]):
            row=dict(b)
            h=b.get('settings',{})
            from .common import config_hash
            keys=['first_hz','step_hz','bins','rbw_hz','vbw_hz','reference_level','scale_code','window_code','attenuation_code','gain_code','detector_code','processing_units_code','decimation_type','decimation_detector','decimation_count','channelized','channel_output_units','channel_center_hz','channel_width_hz']
            row['comparison_group']=config_hash({k:h.get(k) for k in keys})[:12]
            if b.get('array'):
                path=inside(Path(run['result_path']),b['array'])
                if digest(path)!=b['sha256']:raise HTTPException(409,'背景统计文件校验失败')
                with np.load(path,allow_pickle=False) as z:
                    h=b['settings'];step=max(1,int(np.ceil(h['bins']/2000)))
                    row['frequencies_hz']=(h['first_hz']+np.arange(h['bins'])[::step]*h['step_hz']).tolist();row['mean_native']=z['mean_native'][::step].tolist()
            rows.append(row)
        grouped={}
        for row in rows:grouped.setdefault(row['comparison_group'],[]).append(row)
        for items in grouped.values():
            pre=[r for r in items if r.get('role')=='pre_background' and r.get('array')]
            if not pre:continue
            # Only common axes and complete acquisition settings are grouped.
            sums=count=None
            for b in pre:
                with np.load(inside(Path(run['result_path']),b['array']),allow_pickle=False) as z:
                    n=z['count'];p=10**(z['mean_native']/10)
                    sums=np.where(n>0,p*n,0.) if sums is None else sums+np.where(n>0,p*n,0.)
                    count=n.copy() if count is None else count+n
            base=10*np.log10(np.divide(sums,count,out=np.full_like(sums,np.nan),where=count>0))
            for b in items:
                if b.get('role')=='pre_background' or not b.get('array'):continue
                with np.load(inside(Path(run['result_path']),b['array']),allow_pickle=False) as z:delta=z['mean_native']-base
                step=max(1,int(np.ceil(len(delta)/2000)));b['change_from_pre_db']=delta[::step].tolist();b['change_note']='同设置原生功率读数相对发射前的变化，不是总占用；物理设备及校准一致性未独立确认'
        from .common import clean
        return clean({'rows':rows,'interpretation':'环境参照；设置不一致分别展示；未将原生SHR读数转换为IQ噪声PSD'})
    @app.get('/api/collections/{ident}/observations')
    def observations(ident:str,kind:str='sweep',offset:int=0,limit:int=50):
        col=service.get(ident);process=col.get('latest',{}).get('parse_run_id')
        if not process:return {'rows':[],'total':0}
        return service.raw.records(process,kind,limit=limit,cursor=offset)
