"""Whitelist-only observation reader. Does not expose a dataset/truth accessor."""
from __future__ import annotations
from pathlib import Path
import numpy as np
import json,shutil,math
from .common import csv_read,read_json,write_json,digest,uid,inside,to_ns
from .store import Store

ALLOWED={'public.json','calibrations.json','spectrum.csv','field.csv','bearings.csv','poses.csv','locations.csv','psd.npy','noise.npy','valid.npy','sample.iq','iq_meta.json','spectrum.json','field.json','bearings.json','poses.json','locations.json'}
class ObservationStore:
    def __init__(self,observations:Path):
        self._root=Path(observations).resolve()
        if self._root.name!='observations':raise ValueError('算法仅允许observations目录')
        self.public=self.json('public.json');self.issues=[]
        self.calibrations={r['id']:r for r in self.json('calibrations.json')}
        self.selection={};self.poses={r['id']:r for r in self.rows('poses')}
    def select(self,cfg):
        start=to_ns(cfg.get('start',self.public['start_ns']));end=to_ns(cfg.get('end',self.public['end_ns']))
        if start<int(self.public['start_ns']) or end>int(self.public['end_ns']) or end<=start:raise ValueError('任务时间范围须位于批次内且非空')
        bands=cfg.get('band_ids') or [b['id'] for b in self.public['bands']]
        if not set(bands)<=set(b['id'] for b in self.public['bands']):raise ValueError('任务包含未知频段')
        self.selection={'start':start,'end':end,'bands':bands};self.public={**self.public,'start_ns':start,'end_ns':end,'bands':[b for b in self.public['bands'] if b['id'] in bands]}
        return self
    def path(self,name):
        if name not in ALLOWED:raise PermissionError('算法禁止读取非白名单文件，包括隔离真值')
        return inside(self._root,name)
    def json(self,name):return read_json(self.path(name))
    def array(self,name):return np.load(self.path(name),mmap_mode='r',allow_pickle=False)
    def rows(self,kind):
        jp=self.path(kind+'.json');p=self.path(kind+'.csv')
        rows=read_json(jp) if jp.exists() else (csv_read(p) if p.exists() else [])
        result=[]
        ints={'time_ns','start_ns','end_ns','array_index','quality','device_time_ns','time_correction_ns'}
        floats={'x_m','y_m','z_m','heading_deg','frequency_hz','bandwidth_hz','value','height_m','azimuth_deg','sigma_deg','gain_db','cov_xx','cov_xy','cov_yy'}
        for raw in rows:
            try:
                r=dict(raw)
                if not r.get('id'):raise ValueError('缺少id')
                required={'poses':['station_id','time_ns','x_m','y_m','z_m','heading_deg'],'spectrum':['station_id','pose_id','start_ns','end_ns','array_index','unit'],'field':['station_id','pose_id','time_ns','band_id','value','unit','height_m','bandwidth_hz','detector','polarization','height_datum'],'bearings':['station_id','pose_id','time_ns','frequency_hz','azimuth_deg','angle_frame'],'locations':['time_ns','x_m','y_m']}[kind]
                missing=[key for key in required if r.get(key) in ('',None)]
                if (self.public.get('task_view')=='occupancy' or 'occupancy' in self.public.get('task_views',[])) and kind=='spectrum':missing=[k for k in missing if k!='pose_id']
                if (self.public.get('task_view')=='field' or 'field' in self.public.get('task_views',[])) and kind=='poses':missing=[k for k in missing if k!='heading_deg']
                if missing:raise ValueError('缺少必填字段：'+','.join(missing))
                for k,v in list(r.items()):
                    if k in ints:
                        if v in ('',None):continue
                        r[k]=to_ns(v) if k.endswith('_ns') else int(v)
                    elif k in floats and v not in ('',None):
                        r[k]=float(v)
                        if not np.isfinite(r[k]):raise ValueError(k+'为非有限值')
                if 'end_ns' in r and r['end_ns']<=r['start_ns']:raise ValueError('时间区间非正')
                if kind in ('spectrum','field','bearings') and not (kind=='spectrum' and (self.public.get('task_view')=='occupancy' or 'occupancy' in self.public.get('task_views',[]))) and r['pose_id'] not in self.poses:raise ValueError('位姿引用不存在')
                r['kind']={'poses':'StationPose','spectrum':'SpectrumFrame','field':'FieldObservation','bearings':'BearingObservation','locations':'LocationFix'}[kind]
                if kind=='field':
                    r.update(field_dbvpm=r['value'] if r['unit']=='dBV/m' else None,field_vpm=r['value'] if r['unit']=='V/m' else None,received_power_dbm=r['value'] if r['unit']=='dBm' else None,received_level_dbuv=r['value'] if r['unit']=='dBuV' else None)
                selection=getattr(self,'selection',{})
                if selection and kind!='poses':
                    a=int(r.get('start_ns',r.get('time_ns',selection['start'])));b=int(r.get('end_ns',a+1))
                    if b<=selection['start'] or a>=selection['end'] or (r.get('band_id') and r['band_id'] not in selection['bands']):continue
                    if kind=='spectrum':r['start_ns']=max(a,selection['start']);r['end_ns']=min(b,selection['end'])
                result.append(r)
            except (ValueError,TypeError,KeyError) as e:self.issues.append({'file':kind,'record_id':raw.get('id'),'reason':str(e),'status':'quarantined'})
        return result
    def pose(self,row):
        p=self.poses.get(row.get('pose_id'))
        if p is None:raise ValueError('采集时刻测站位姿缺失')
        return p
    def all_records(self):return [*self.poses.values(),*[x for k in ('spectrum','field','bearings','locations') for x in self.rows(k)],*[{**x,'kind':'Calibration'} for x in self.calibrations.values()]]

def import_batch(store:Store,source:Path,name='导入批次',prepared=None):
    source=Path(source).resolve()
    if not source.exists():raise ValueError('导入路径不存在')
    if source.is_file():raise ValueError('请提供规范批次目录；单文件请通过文件上传接口')
    original=source/'observations' if (source/'observations').is_dir() else source
    unsupported=[p.name for p in original.iterdir() if p.is_file() and p.suffix.lower() in ('.shr','.dp','.trackdata','.wav')]
    files=[];errors=[]
    for p in original.iterdir():
        if p.is_file():
            ok=p.name in ALLOWED
            files.append({'name':p.name,'status':'accepted' if ok else 'quarantined','reason':None if ok else ('WAV必须显式声明I/Q编码与元数据' if p.suffix.lower()=='.wav' else '缺少格式定义或不在内部格式白名单')})
            if not ok:errors.append(files[-1])
    if not (original/'public.json').exists():
        quarantine=store.data/'quarantine'/uid('input-');quarantine.mkdir(parents=True)
        for f in files:shutil.copy2(original/f['name'],quarantine/f['name'])
        raise ValueError('缺少public.json格式定义，文件已隔离至 '+str(quarantine)+'；'+','.join(x['name'] for x in errors))
    batch=uid('b-');tmp=store.data/'tmp'/batch;tmp.mkdir();dst=tmp/'observations';dst.mkdir()
    for f in files:
        if f['status']=='accepted':shutil.copy2(original/f['name'],dst/f['name'])
        else:
            (tmp/'quarantine').mkdir(exist_ok=True);shutil.copy2(original/f['name'],tmp/'quarantine'/f['name'])
    try:
        obs=ObservationStore(dst);records=obs.all_records();errors.extend(obs.issues)
        if not records:raise ValueError('没有可用观测')
        # Verify optional supplied manifest before accepting data.
        supplied=source/'manifest.json'
        if supplied.exists():
            expected=read_json(supplied).get('observations',{})
            for p in dst.iterdir():
                if p.name in expected and digest(p)!=expected[p.name]:raise ValueError('原始文件校验和不符：'+p.name)
        warnings=[]
        for label,check in [('NOISE_UNVERIFIED',lambda r:r['kind']=='SpectrumFrame' and str(r.get('noise_verified','false')).lower()!='true'),('UNCALIBRATED',lambda r:r['kind']=='FieldObservation' and not r.get('calibration_id')),('TIME_UNCERTAIN',lambda r:int(r.get('quality',0))&8)]:
            count=sum(bool(check(r)) for r in records)
            if count:warnings.append({'status':'warning','code':label,'count':count,'reason':'保留原量/质量标记，不能视为已核验测量'})
        errors.extend(warnings)
        manifest={'files':[{**f,'sha256':digest(dst/f['name']) if f['status']=='accepted' else None} for f in files],'counts':{k:sum(x['kind']==k for x in records) for k in sorted(set(x['kind'] for x in records))},'public':obs.public}
        # Evaluator-only truth copy, never passed to ObservationStore or algorithms.
        if (source/'truth').is_dir():shutil.copytree(source/'truth',tmp/'truth')
        quality={'files':files,'issues':errors,'accepted':len(records),'quarantined':sum(x.get('status')=='quarantined' for x in errors),'warning_groups':len(warnings)}
        write_json(tmp/'manifest.json',manifest);write_json(tmp/'quality.json',quality)
        final=store.data/'batches'/batch;tmp.rename(final)
        from .common import utcnow
        raw=[{'id':'file-'+x['sha256'][:20],'kind':'RawFile','filename':x['name'],'sha256':x['sha256']} for x in manifest['files'] if x['sha256']]
        # Every observation refers to its actual input file.
        name_map={'StationPose':'poses','SpectrumFrame':'spectrum','FieldObservation':'field','BearingObservation':'bearings','LocationFix':'locations','Calibration':'calibrations'}
        source_link_map={x['entity_id']:x for x in obs.public.get('source_links',[])}
        for r in records:
            base=name_map[r['kind']];found=[f for f in raw if f['filename'].startswith(base+'.')]
            r['evidence_ids']=[f['id'] for f in found]+[r[k] for k in ('pose_id','calibration_id') if r.get(k)]
            if r['kind']=='SpectrumFrame':r['evidence_ids'] += [f['id'] for f in raw if f['filename'] in ('psd.npy','noise.npy','valid.npy')]
            link=source_link_map.get(r['id'])
            if link:
                r['raw_source']=link;r['evidence_ids'].append(link['raw_asset_id'])
                if link.get('metadata_asset_id'):r['evidence_ids'].append(link['metadata_asset_id'])
                if link.get('decision_id',obs.public.get('review_decision_id')):r['evidence_ids'].append(link.get('decision_id',obs.public.get('review_decision_id')))
        # Dataset, evidence and recoverable raw preparation become visible in one transaction.
        with store.connect() as c:
            c.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)',(batch,name,str(final),utcnow(),json.dumps(manifest,ensure_ascii=False),json.dumps(quality,ensure_ascii=False)))
            from .common import clean
            c.executemany('INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)',[(batch,'',str(r['id']),r['kind'],int(r.get('time_ns',r.get('start_ns',0))),r.get('station_id'),r.get('source_id'),json.dumps(clean(r),ensure_ascii=False,allow_nan=False)) for r in [*raw,*records]])
            if prepared:c.execute('INSERT INTO raw_prepared VALUES(?,?,?)',(prepared['run_id'],batch,json.dumps({'batch_id':batch,**prepared['result']},ensure_ascii=False,allow_nan=False)))
        return store.dataset(batch)
    except Exception:
        if tmp.exists():shutil.rmtree(tmp)
        if 'final' in locals() and final.exists():
            with store.connect() as c:published=c.execute('SELECT 1 FROM datasets WHERE id=?',(batch,)).fetchone()
            target=inside(store.data/'batches',batch)
            if not published and target==final.resolve() and target.parent==(store.data/'batches').resolve():shutil.rmtree(target)
        raise
