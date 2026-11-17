"""Real experiment collections and resumable single-worker analysis orchestration."""
from pathlib import Path
from collections import defaultdict
import json,os,shutil
import numpy as np
from .common import uid,utcnow,config_hash,write_json,read_json,digest,to_ns,DEFAULT_ALGORITHM,clean
from .raw_ingest import RawStore
from .io import import_batch

def role(path):
    parts=Path(path).parts
    if any('发射前' in p for p in parts):return 'pre_background'
    if any('任务中背景' in p for p in parts):return 'task_background'
    return 'measurement'

class Collections:
    def __init__(self,store):
        self.store=store;self.raw=RawStore(store)
        with store.connect() as c:c.executescript('''
        CREATE TABLE IF NOT EXISTS collections(id TEXT PRIMARY KEY,session_id TEXT UNIQUE,name TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS collection_steps(run_id TEXT,step TEXT,payload TEXT,PRIMARY KEY(run_id,step));
        ''')
    def create(self,name,mode):
        s=self.raw.create(name,mode);ident=uid('c-')
        with self.store.connect() as c:c.execute('INSERT INTO collections VALUES(?,?,?,?)',(ident,s['id'],name,utcnow()))
        return self.get(ident)
    def list(self):
        with self.store.connect() as c:return [dict(r) for r in c.execute('SELECT * FROM collections ORDER BY created DESC')]
    def get(self,ident):
        with self.store.connect() as c:
            row=c.execute('SELECT * FROM collections WHERE id=?',(ident,)).fetchone()
            if row is None:raise KeyError('实验资料不存在')
            jobs=[dict(r) for r in c.execute("SELECT id,status,progress,message,error,created FROM runs WHERE task='raw_analysis' AND json_extract(config,'$.collection_id')=? ORDER BY created DESC",(ident,))]
            for job in jobs:
                if job['status']=='running':
                    child=c.execute("SELECT task,progress,message FROM runs WHERE parent_id=? AND status='running' ORDER BY created DESC LIMIT 1",(job['id'],)).fetchone()
                    if child:job['current_step']=dict(child);job['message']=child['message']
        result={**dict(row),'session':self.raw.session(row['session_id']),'analyses':jobs}
        successful=next((r for r in jobs if r['status'] in ('succeeded','partial')),None)
        if successful:
            from .result_views import get_view
            result['latest']=get_view(self.store,successful['id'])[0]
        return result
    def step(self,run,key,value=None):
        with self.store.connect() as c:
            if value is not None:c.execute('INSERT OR REPLACE INTO collection_steps VALUES(?,?,?)',(run,key,json.dumps(clean(value),ensure_ascii=False)))
            r=c.execute('SELECT payload FROM collection_steps WHERE run_id=? AND step=?',(run,key)).fetchone()
        return json.loads(r[0]) if r else None

def _child(service,parent,key,task,batch=None,config=None):
    from .pipeline import execute
    store=service.store;old=service.step(parent['id'],key)
    if old:
        r=store.run(old['id'])
        if r['status'] in ('succeeded','partial'):return r
        store.update(r['id'],status='running',error=None,message='恢复未完成步骤')
        with store.connect() as c:c.execute('DELETE FROM raw_control WHERE run_id=?',(r['id'],))
        r=store.run(r['id'])
    else:
        r=store.queue(task,batch,config,parent_id=parent['id'],initial_status='running');service.step(parent['id'],key,{'id':r['id']})
    execute(store,r);return store.run(r['id'])

def _public(collection,process,task,rows):
    ts=[int(r.get('time_ns') or r.get('time_candidate_h1_ns') or to_ns(r['raw_time_text'])) for r in rows]
    start=min(ts);end=max(int(r.get('end_ns') or r.get('candidate_end_h1_ns') or t+1) for r,t in zip(rows,ts))
    links=[]
    for r in rows:
        link={'entity_id':r['id'],'raw_asset_id':r['asset_id'],'source_sha256':r['source_sha256'],'ordinal':r['ordinal'],'array_sha256':r.get('array_sha256'),'byte_offset':r.get('byte_offset'),'parser_version':r['parser_version']}
        if r.get('settings',{}).get('companion_asset_id'):link.update(metadata_asset_id=r['settings']['companion_asset_id'],metadata_sha256=r['settings']['companion_sha256'])
        for k in ('sample_start','sample_count','sample_rate_hz','nperseg','noverlap','normalization_divisor','xml_scale_applied','time_basis'):
            if k in r:link[k]=r[k]
        links.append(link)
    return {'schema_version':'2.0','processing_profile':'automatic-v2','parameter_provenance':'real_raw_import','task_view':task,'collection_id':collection['id'],'raw_process_run_id':process,'start_ns':str(start),'end_ns':str(end),'duration_s':(end-start)/1e9,'step_s':.01 if task=='occupancy' else 10.,'bands':[],'stations':[],'height_m':None,'bounds_m':[0,0,1000,1000],'grid_m':10,'source_links':links,'time_policy':'按已识别格式的名义Unix时间；未证明跨设备绝对同步'}

def _prepared(service,parent,key,builder):
    token=parent['id']+':'+key
    with service.store.connect() as c:r=c.execute('SELECT batch_id FROM raw_prepared WHERE run_id=?',(token,)).fetchone()
    if r:return service.store.dataset(r['batch_id'])
    folder=service.raw.root/'prepared'/parent['id']/key;folder.mkdir(parents=True,exist_ok=True)
    name=builder(folder)
    return import_batch(service.store,folder,name,prepared={'run_id':token,'result':{'automatic':True}})

def _channels(low,high):
    from .algorithms.occupancy import channel_bounds,channel_width
    out=[]
    for a,b in [(3e6,30e6),(30e6,3e9),(3e9,18e9)]:
        left=max(low,a);right=min(high,b)
        if right<=left:continue
        lo,hi=channel_bounds(left);w=channel_width(left)
        if lo<left-1e-6:lo+=w
        while lo+w<=right+1e-6:
            out.append({'id':'B'+config_hash([lo,lo+w])[:12],'low_hz':lo,'high_hz':lo+w});lo+=w
    return out

def _iq_batch(service,parent,col,process,rows,asset,cfg):
    def build(folder):
        from .noise import estimate
        d=folder/'observations';d.mkdir(exist_ok=True);first=rows[0]
        with np.load(first['array_path'],allow_pickle=False) as z:edges=z['freq_edges_hz'].copy();bins=len(edges)-1
        shape=(len(rows),bins);psd=np.lib.format.open_memmap(d/'psd.npy',mode='w+',dtype='float32',shape=shape)
        valid=np.lib.format.open_memmap(d/'valid.npy',mode='w+',dtype='bool',shape=shape)
        sums=np.zeros(bins);counts=np.zeros(bins);frames=[];pub=_public(col,process,'occupancy',rows)
        for i,r in enumerate(rows):
            service.raw.check(parent['id'])
            if digest(Path(r['array_path']))!=r['array_sha256']:raise ValueError('解析数组校验失败')
            with np.load(r['array_path'],allow_pickle=False) as z:
                if not np.array_equal(z['freq_edges_hz'],edges):raise ValueError('同一IQ内频率边界发生变化')
                p=z['psd_db'];v=z['valid'];psd[i]=p;valid[i]=v;sums+=np.where(v,10**(p/10),0.);counts+=v
            frames.append({'id':r['id'],'station_id':r['station_id'],'start_ns':r['time_ns'],'end_ns':r['end_ns'],'array_index':i,'unit':r['unit'],'noise_verified':False,'quality':84,'acquisition_id':config_hash([r['source_sha256'],r['sample_start'],r['sample_count']]),'sample_start':r['sample_start'],'sample_count':r['sample_count']})
        mean=np.divide(sums,counts,out=np.full(bins,np.nan),where=counts>0)
        averages=sum(max(1,1+(r['sample_count']-r['nperseg'])//(r['nperseg']//2)) for r in rows)/1.06
        noise,model=estimate(mean,counts>0,averages,cfg.get('noise'))
        n=np.lib.format.open_memmap(d/'noise.npy',mode='w+',dtype='float32',shape=shape)
        for a in range(0,len(rows),64):n[a:a+64]=noise
        psd.flush();valid.flush();n.flush();del psd,valid,n
        pub.update(freq_edges_hz=edges.tolist(),noise_model=model,stations=[{'id':first['station_id']}],analysis_mode=cfg.get('mode','full'),analysis_scope=cfg.get('frequency_mode','center_1mhz'))
        center=first['frequency_hz'];bw=float(first['settings'].get('IFBandwidth') or first['sample_rate_hz'])
        low=max(edges[0],center-bw/2);high=min(edges[-1],center+bw/2)
        if cfg.get('frequency_mode','center_1mhz')=='center_1mhz':
            from .algorithms.occupancy import channel_width,channel_bounds
            w=channel_width(center);nchannels=max(1,int(np.ceil(1e6/w)));anchor=channel_bounds(center)[0]-(nchannels//2)*w
            low=max(low,anchor);high=min(high,anchor+nchannels*w)
        if cfg.get('frequency_mode')=='custom':low=max(low,cfg['frequency_low_hz']);high=min(high,cfg['frequency_high_hz'])
        pub['bands']=_channels(low,high)
        if not pub['bands']:pub['occupancy_limitation']='有效接收带宽或所选范围不足以覆盖完整比赛信道，仅提供频谱诊断，不把部分带宽冒充完整信道'
        if len(rows)*len(pub['bands'])>1_000_000:raise ValueError('本范围超过单次百万判决资源限制，请缩小频率范围或加大帧长')
        if cfg.get('start'):pub['start_ns']=str(to_ns(cfg['start']))
        if cfg.get('end'):pub['end_ns']=str(to_ns(cfg['end']))
        if int(pub['end_ns'])<=int(pub['start_ns']):raise ValueError('该文件与所选时间范围不重叠')
        pub['duration_s']=(int(pub['end_ns'])-int(pub['start_ns']))/1e9
        pub['step_s']=max(.001,float(parent['config'].get('frame_ms',10))/1000)
        write_json(d/'public.json',pub);write_json(d/'calibrations.json',[]);write_json(d/'spectrum.json',frames)
        return Path(asset['relative_path']).name+' · 占用'
    return _prepared(service,parent,'iq-'+asset['id'],build)

def _backgrounds(service,parent,process,out,assets):
    from .shr import header,sweep
    summaries=[]
    with service.store.connect() as c:
        ids=[r[0] for r in c.execute("SELECT DISTINCT asset_id FROM raw_record WHERE run_id=? AND kind='sweep'",(process,))]
    for aid in ids:
        service.raw.check(parent['id']);a=assets[aid]
        try:
            h=header(a['path']);sums=np.zeros(h['bins']);count=np.zeros(h['bins'],dtype='int64');bad=0;first=last=None
            for i in range(h['sweep_count']):
                if i%25==0:service.raw.check(parent['id'])
                r,v=sweep(a['path'],h,i);first=first or r['time_ns'];last=r['time_ns']
                if r['adc_overflow'] or not np.isfinite(v).all():bad+=1;continue
                # Native logarithmic power traces averaged in their corresponding linear domain.
                if h['scale_code']==0:sums+=10**(v.astype('float64')/10);count+=1
            y=np.full(h['bins'],np.nan);np.log10(np.divide(sums,count,out=np.full(h['bins'],np.nan),where=count>0),out=y);y*=10
            name=aid+'.npz';np.savez_compressed(out/name,mean_native=y,count=count)
            summaries.append({'asset_id':aid,'relative_path':a['relative_path'],'role':role(a['relative_path']),'start_ns':first,'end_ns':last,'settings':h,'total_sweeps':h['sweep_count'],'valid_sweeps':h['sweep_count']-bad,'invalid_sweeps':bad,'array':name,'sha256':digest(out/name),'match_level':'environment_only','reason':'SHR原生读数；跨IQ幅度链/噪声带宽未验证；不直接作为25kHz信道噪声','time_support':'扫描时刻，逐频点驻留未知；不补连续占用'})
        except ValueError as e:summaries.append({'asset_id':aid,'relative_path':a['relative_path'],'error':str(e)})
    return summaries

def _locations(service,parent,col,process,rows,cfg):
    from .coordinates import lla_to_enu
    good=[r for r in rows if r.get('position_valid') and r.get('time_candidate_h1_ns')]
    if not good:return None
    origin=cfg.get('coordinate_origin') or [float(np.median([r['longitude_deg'] for r in good])),float(np.median([r['latitude_deg'] for r in good])),0.]
    def build(folder):
        d=folder/'observations';d.mkdir(exist_ok=True);pub=_public(col,process,'trajectory',good);locations=[];bandmap={}
        for r in good:
            x,y,_=lla_to_enu(r['longitude_deg'],r['latitude_deg'],0,origin);f=float(r['frequency_hz']);bid='F'+config_hash(f)[:12];bandmap[bid]={'id':bid,'low_hz':f-1,'high_hz':f+1}
            locations.append({'id':r['id'],'time_ns':r['time_candidate_h1_ns'],'x_m':float(x),'y_m':float(y),'band_id':bid,'quality':192,'coordinate_frame':'ENU','external_source_id':'','association_scope':r.get('association_scope'),'covariance_verified':False})
        xx=[r['x_m'] for r in locations];yy=[r['y_m'] for r in locations]
        pub.update(origin_lla=origin,bands=list(bandmap.values()),bounds_m=[min(xx)-50,min(yy)-50,max(xx)+50,max(yy)+50],coordinate_definition={'datum':'WGS84_assumed_pending_source_confirmation','method':'ENU_at_zero_reference_height','origin_lon_lat':origin[:2],'height_measured':False},motion_parameters={'basis':'engineering_initialization_not_real_calibration','identity':'candidate_only'},trajectory_notes=['原设备定位输入；无可信位置协方差，不启用Kalman更新','模板/频率不等于物理源身份','坐标基准暂按WGS84解释；跨设备同步与真实误差未验证'])
        write_json(d/'public.json',pub);write_json(d/'calibrations.json',[]);write_json(d/'locations.json',locations)
        return col['name']+' · 设备定位历史'
    return _prepared(service,parent,'locations',build)

def _field(service,parent,col,process,records,cfg):
    from .coordinates import lla_to_enu,field_db
    calibrations={};measurements=[]
    for r in records:
        if r['kind']=='metadata' and r.get('format')=='json' and Path(r['relative_path']).name=='calibrations.json':
            items=r['fields'] if isinstance(r['fields'],list) else r['fields'].get('calibrations',[])
            calibrations.update({c['id']:c for c in items if isinstance(c,dict) and c.get('id')})
        elif r['kind']=='measurement':measurements.append(r)
    good=[];issues=[]
    for r in measurements:
        c=calibrations.get(r.get('calibration_id'))
        needed=['height_m','height_datum','polarization','detector','bandwidth_hz']
        if not c or not c.get('verified') or any(r.get(k) in ('',None) for k in needed):issues.append('测量缺少校准引用或高度/极化/检波/带宽定义');continue
        try:field_db(float(r['value']),r['unit'],c);to_ns(r['raw_time_text']);good.append(r)
        except (ValueError,KeyError) as e:issues.append(str(e))
    if not good:return None,sorted(set(issues)) or ['缺少带采集位置、时间及完整标定的场强测点；接收电平不等于场强']
    if not cfg.get('idw_radius_m'):return None,['已发现校准测点，但未配置有依据的IDW支持半径；可在分析设置填写，不能自动套用仿真450m']
    definitions={(r['height_m'],r['height_datum'],r['polarization'],r['detector']) for r in good}
    if len(definitions)!=1:return None,['场强测量高度/极化/检波定义不一致，请选择一致测点分析']
    origin=cfg.get('coordinate_origin') or [float(good[0]['longitude_deg']),float(good[0]['latitude_deg']),0.]
    def build(folder):
        d=folder/'observations';d.mkdir(exist_ok=True);pub=_public(col,process,'field',good);poses=[];fields=[];bands={}
        for r in good:
            t=to_ns(r['raw_time_text']);x,y,_=lla_to_enu(float(r['longitude_deg']),float(r['latitude_deg']),0,origin);pid='pose-'+r['id'];bw=float(r['bandwidth_hz']);f=float(r['frequency_hz']);bid='F'+config_hash([f,bw])[:12];bands[bid]={'id':bid,'low_hz':f-bw/2,'high_hz':f+bw/2}
            poses.append({'id':pid,'station_id':r['station_id'],'time_ns':str(t),'x_m':float(x),'y_m':float(y),'z_m':float(r['height_m']),'heading_deg':0})
            fields.append({**{k:r[k] for k in ['id','station_id','value','unit','height_m','height_datum','polarization','detector','bandwidth_hz','calibration_id']},'time_ns':str(t),'pose_id':pid,'band_id':bid,'quality':0})
        xx=[p['x_m'] for p in poses];yy=[p['y_m'] for p in poses];g=10
        pub.update(origin_lla=origin,bands=list(bands.values()),bounds_m=[np.floor(min(xx)/g)*g-g,np.floor(min(yy)/g)*g-g,np.ceil(max(xx)/g)*g+g,np.ceil(max(yy)/g)*g+g],height_m=float(good[0]['height_m']),step_s=float(cfg.get('field_step_s',60)),field_definition={k:good[0][k] for k in ['height_datum','polarization','detector']})
        b=pub['bounds_m']
        if (b[2]-b[0])*(b[3]-b[1])/g**2>250000 or pub['duration_s']/pub['step_s']>10000:raise ValueError('场图范围超过单机资源上限，请按实验时空范围拆分资料')
        write_json(d/'public.json',pub);write_json(d/'calibrations.json',list(calibrations.values()));write_json(d/'poses.json',poses);write_json(d/'field.json',fields)
        return col['name']+' · 校准场强'
    return _prepared(service,parent,'field',build),issues

def analyze(store,run,out,progress):
    service=Collections(store);cfg=run['config'];col=service.get(cfg['collection_id']);sid=col['session_id'];service.raw.check(run['id'])
    with store.connect() as c:incoming=[dict(r) for r in c.execute('SELECT * FROM raw_asset WHERE session_id=?',(sid,))]
    from .internal_input import analyze_internal
    internal=analyze_internal(service,run,col,incoming,progress)
    if internal is not None:return internal
    parsecfg={'session_id':sid,'asset_ids':cfg.get('asset_ids',[]),'frame_ms':cfg.get('frame_ms',10),'nperseg':cfg.get('nperseg',8192)}
    if cfg.get('mode')=='preview':parsecfg['max_samples']=cfg.get('preview_samples',4_000_000)
    progress(2,'读取并解析原始文件')
    if not cfg.get('force_reparse') and not service.step(run['id'],'parse'):
        with store.connect() as c:previous=[dict(r) for r in c.execute("SELECT id,config FROM runs WHERE task='raw_process' AND status IN ('succeeded','partial') AND json_extract(config,'$.session_id')=? ORDER BY created DESC",(sid,))]
        matching=next((r for r in previous if {k:v for k,v in json.loads(r['config']).items() if k!='reuse_successful_from'}==parsecfg),None)
        if matching:
            previous_run=store.run(matching['id'])
            if previous_run['status']=='partial':
                # Retry failed adapters in a new parse version, preserving already
                # computed compatible arrays with their original parser provenance.
                parsecfg['reuse_successful_from']=matching['id']
                matching=None
        if matching:
            with store.connect() as c:originals=[dict(r) for r in c.execute('SELECT * FROM raw_asset WHERE session_id=?',(sid,))]
            for i,a in enumerate(originals):
                service.raw.check(run['id']);progress(2+int(20*i/max(1,len(originals))),f'校验已有解析来源{i+1}/{len(originals)}')
                if not a['sha256'] or digest(Path(a['path']))!=a['sha256']:raise ValueError('缓存解析的原始来源已变化，请重新导入')
            service.step(run['id'],'parse',{'id':matching['id'],'reused_after_source_checksum':True})
    parserun=_child(service,run,'parse','raw_process',config=parsecfg);process=parserun['id']
    with store.connect() as c:
        assets={r['id']:dict(r) for r in c.execute('SELECT * FROM raw_asset WHERE session_id=?',(sid,))}
        work=[dict(r) for r in c.execute('SELECT * FROM raw_work WHERE run_id=?',(process,))]
        records=[json.loads(r[0]) for r in c.execute("SELECT payload FROM raw_record WHERE run_id=? AND kind IN ('spectrum','location','measurement','metadata') ORDER BY asset_id,ordinal",(process,))]
    progress(28,'整理背景扫描、设置与异常');backgrounds=_backgrounds(service,run,process,out,assets)
    byasset=defaultdict(list)
    for r in records:
        if r['kind']=='spectrum' and role(r['relative_path'])=='measurement':byasset[r['asset_id']].append(r)
    groups=[];errors=[]
    for i,(aid,rows) in enumerate(byasset.items()):
        service.raw.check(run['id']);progress(30+int(55*i/max(len(byasset),1)),f'分析IQ {i+1}/{len(byasset)}')
        try:
            # Identical bytes selected twice produce only one observation group.
            fingerprint=config_hash([rows[0]['source_sha256'],rows[0]['settings'].get('companion_sha256'),rows[0]['time_ns'],rows[0]['frequency_hz']])
            if any(g.get('observation_fingerprint')==fingerprint for g in groups):continue
            ds=_iq_batch(service,run,col,process,rows,assets[aid],cfg)
            p=ds['manifest']['public'];task='occupancy' if p['bands'] else 'spectrum'
            child=_child(service,run,task+'-'+aid,task,ds['id'],{**DEFAULT_ALGORITHM,'parameter_provenance':'engineering_initialization_not_real_calibration'})
            groups.append({'task':task,'asset_id':aid,'observation_fingerprint':fingerprint,'source_sha256':rows[0]['source_sha256'],'label':assets[aid]['relative_path'],'batch_id':ds['id'],'run_id':child['id'],'start_ns':p['start_ns'],'end_ns':p['end_ns'],'bands':p['bands'],'noise':p['noise_model'],'frequency_scope':p['analysis_scope'],'mode':p['analysis_mode'],'limitation':p.get('occupancy_limitation')})
        except ValueError as e:errors.append({'asset_id':aid,'reason':str(e)})
    progress(87,'整理定位与场强可用条件')
    geo=[r for r in records if r.get('position_valid') or r['kind']=='measurement']
    geo=[r for r in geo if r.get('longitude_deg') is not None and r.get('latitude_deg') is not None]
    if geo:cfg={**cfg,'coordinate_origin':[float(np.median([float(r['longitude_deg']) for r in geo])),float(np.median([float(r['latitude_deg']) for r in geo])),0.]}
    loc=[r for r in records if r['kind']=='location']
    trajectory_reason='缺少设备定位或具备协议依据的测向/位姿数据'
    if loc:
        try:
            ds=_locations(service,run,col,process,loc,cfg)
            if ds:
                child=_child(service,run,'trajectory','trajectory',ds['id'],{**DEFAULT_ALGORITHM,**cfg.get('trajectory',{}),'parameter_provenance':'engineering_initialization_not_real_calibration'})
                p=ds['manifest']['public'];groups.append({'task':'trajectory','label':'设备定位历史与候选航迹','batch_id':ds['id'],'run_id':child['id'],'start_ns':p['start_ns'],'end_ns':p['end_ns'],'bands':p['bands'],'notes':p['trajectory_notes']})
        except ValueError as e:trajectory_reason=str(e);errors.append({'task':'trajectory','reason':str(e)})
    try:
        ds,field_reasons=_field(service,run,col,process,records,cfg)
        if ds:
            child=_child(service,run,'field','field',ds['id'],{**DEFAULT_ALGORITHM,'idw_radius_m':cfg['idw_radius_m'],'parameter_provenance':'user_supplied_support_radius_not_accuracy_certification'})
            p=ds['manifest']['public'];groups.append({'task':'field','label':'校准场强融合','batch_id':ds['id'],'run_id':child['id'],'start_ns':p['start_ns'],'end_ns':p['end_ns'],'bands':p['bands']})
    except ValueError as e:field_reasons=[str(e)];errors.append({'task':'field','reason':str(e)})
    capabilities={t:{'status':'available' if any(g['task']==t for g in groups) else 'unavailable','reason':None if any(g['task']==t for g in groups) else {'occupancy':'没有可处理的IQ频谱；SHR仍可查看，不补造驻留时间','trajectory':trajectory_reason,'field':'；'.join(field_reasons)}[t]} for t in ('occupancy','trajectory','field')}
    issues=[{'asset_id':w['asset_id'],'relative_path':assets[w['asset_id']]['relative_path'],'state':w['state'],'reason':w['error']} for w in work if w['state']!='parsed']+errors
    from .collection_stats import aggregate
    return {**aggregate(store,groups,cfg),'collection_id':col['id'],'session_id':sid,'parse_run_id':process,'groups':groups,'backgrounds':backgrounds,'capabilities':capabilities,'file_issues':issues,'data_quality':issues,'mode':cfg.get('mode','full'),'configuration':cfg,'raw_counts':service.raw.summary(process)['counts'],'actual_files':len(work),'scope_note':'完整处理指所选文件时间；默认占用分析中心1MHz并按完整信道对齐，可选择全部有效带宽或自定义。背景不作为同步纯噪声。','no_source_identity_inferred':True}
