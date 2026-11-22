from __future__ import annotations
import os,time,threading,shutil,traceback,json,zipfile,hashlib
from pathlib import Path
import psutil
from .common import DEFAULT_ALGORITHM,VERSION,BUILD_ID,IMPLEMENTATION_HASHES,config_hash,utcnow,write_json,read_json,digest,clean,csv_write,api_time
from .io import ObservationStore,import_batch

def _records(result):
    out=[];seen=set()
    for values in result.values():
        if isinstance(values,list):
            for row in values:
                if isinstance(row,dict) and row.get('id') and row.get('kind') and row['id'] not in seen:out.append(row);seen.add(row['id'])
    return out

def export_result(store,run,out):
    parent=store.run(run['config']['run_id']);result=store.result(parent['id']);src=Path(parent['result_path']);dest=out/'package';dest.mkdir()
    write_json(dest/'result.json',api_time(result))
    if parent['task']=='raw_analysis':
        # A collection package contains actual child results, not only their identifiers.
        inputs=[]
        for group in result.get('groups',[]):
            child=store.run(group['run_id']);child_result=store.result(child['id'])
            target=dest/'tasks'/child['id'];target.mkdir(parents=True)
            write_json(target/'result.json',api_time(child_result))
            arrays=Path(child['result_path'])/'arrays'
            if arrays.exists():shutil.copytree(arrays,target/'arrays')
            ds=store.dataset(group['batch_id']);pub=ds['manifest']['public'];inputs.append(pub)
            write_json(target/'input_definition.json',pub)
        for b in result.get('backgrounds',[]):
            if b.get('array'):shutil.copyfile(src/b['array'],dest/b['array'])
        from .raw_ingest import RawStore
        raw=RawStore(store)
        with store.connect() as c:assets=[dict(r) for r in c.execute('SELECT * FROM raw_asset WHERE session_id=?',(result['session_id'],))]
        write_json(dest/'raw_provenance.json',api_time({'assets':assets,'input_definitions':inputs,'raw_bytes_included':False,'note':'原始IQ/SHR不复制进结果包；保留路径、校验和、解析及计算版本'}))
    if parent.get('batch_id'):
        pub=store.dataset(parent['batch_id'])['manifest']['public']
        if pub.get('raw_process_run_id'):
            from .raw_ingest import RawStore
            raw=RawStore(store);asset_ids={l['raw_asset_id'] for l in pub.get('source_links',[])}
            decisions=[]
            with store.connect() as c:
                for did in pub.get('review_decision_ids',([pub['review_decision_id']] if pub.get('review_decision_id') else [])):
                    d=c.execute('SELECT payload FROM raw_decision WHERE id=?',(did,)).fetchone()
                    if d:decisions.append({'id':did,**json.loads(d[0])})
            for decision in decisions:asset_ids.update(decision['evidence_asset_ids']);asset_ids.update(decision['asset_ids'])
            write_json(dest/'raw_provenance.json',api_time({'process_run_id':pub['raw_process_run_id'],'raw_release_ids':pub.get('raw_release_ids'),'decisions':decisions,'links':pub['source_links'],'assets':[raw.asset(a) for a in sorted(asset_ids)],'raw_bytes_included':False,'note':'原始大文件单独保存；此清单保留位置、SHA256、记录索引、解析版本与输入依据'}))
    if (src/'arrays').exists():shutil.copytree(src/'arrays',dest/'arrays')
    for key,values in result.items():
        if isinstance(values,list) and values and isinstance(values[0],dict):
            fields=sorted(set(k for r in values for k in r));rows=[{k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in values];csv_write(dest/(key+'.csv'),rows,fields)
    files={p.relative_to(dest).as_posix():digest(p) for p in dest.rglob('*') if p.is_file()};write_json(dest/'manifest.json',{'format':'emr-internal-v1','official_template_compatibility':'未验证','run_id':parent['id'],'algorithm':VERSION,'files':files})
    z=out/'result.zip'
    with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED) as f:
        for p in dest.rglob('*'):
            if p.is_file():f.write(p,p.relative_to(dest).as_posix())
    # Verify round-trip, not only successful zip creation.
    with zipfile.ZipFile(z) as f:
        assert json.loads(f.read('result.json'))['metadata']['run_id']==parent['id']
        assert f.testzip() is None
        for name,sha in files.items():
            h=hashlib.sha256()
            with f.open(name) as member:
                for block in iter(lambda:member.read(1024**2),b''):h.update(block)
            if h.hexdigest()!=sha:raise ValueError('导出成员校验失败：'+name)
    return {'zip':'result.zip','bytes':z.stat().st_size,'parent_run_id':parent['id'],'format':'emr-internal-v1','roundtrip_verified':True}

def execute(store,run):
    if run['task'] == 'prediction':
        from emr.prediction.jobs import execute_prediction
        return execute_prediction(store,run)
    if run['task'] in ('raw_compute', 'raw_calculation_export'):
        from .calculation.jobs import execute_calculation
        return execute_calculation(store, run)
    if run['task'] in ('raw_catalog', 'raw_task_input'):
        from .workbench.runner import execute_workbench
        return execute_workbench(store, run)
    id=run['id'];tmp=store.data/'tmp'/id;tmp.mkdir(exist_ok=False);wall=time.perf_counter();peak=[psutil.Process().memory_info().rss];stop=threading.Event()
    def sample():
        while not stop.wait(.05):peak[0]=max(peak[0],psutil.Process().memory_info().rss)
    monitor=threading.Thread(target=sample,daemon=True);monitor.start()
    def progress(p,m):store.update(id,progress=min(98,p),message=m)
    try:
        task=run['task'];cfg={**DEFAULT_ALGORITHM,**run['config']}
        if run['config'].get('inject_failure'):raise RuntimeError('显式失败注入：验证未发布结果与恢复')
        if any(cfg['extensions'].values()):raise ValueError('条件扩展未启用：需真实独立验证、相应源参数/高度/后续观测及单独标定')
        if task in ('occupancy','field','trajectory','spectrum'):
            ds=store.dataset(run['batch_id']);obsdir=Path(ds['path'])/'observations'
            for f in ds['manifest']['files']:
                if f['status']=='accepted' and digest(obsdir/f['name'])!=f['sha256']:raise ValueError('原始输入校验和发生变化，禁止沿用批次：'+f['name'])
            obs=ObservationStore(obsdir).select(cfg)
            from .real_gate import check_real_task
            if task!='spectrum':check_real_task(obs,task,cfg)
            if task=='spectrum':result={'diagnostic_only':True,'reason':obs.public.get('occupancy_limitation'),'input_frames':len(obs.rows('spectrum')),'noise_model':obs.public.get('noise_model'),'data_quality':obs.issues}
            elif task=='occupancy':
                from .algorithms import occupancy
                result=occupancy.compute(obs,cfg,progress)
            elif task=='field':
                from .algorithms import field
                result=field.compute(obs,cfg,tmp,progress)
            else:
                from .algorithms import trajectory
                result=trajectory.compute(obs,cfg,progress)
            result['metadata']={'run_id':id,'batch_id':run['batch_id'],'task':task,'algorithm_version':VERSION,'configuration':cfg,'config_hash':config_hash(cfg),'input_files':ds['manifest']['files'],'created':utcnow(),'real_data_validation':'未验证','official_template_compatibility':'未验证'}
        elif task=='export':result=export_result(store,run,tmp)
        elif task.startswith('raw_'):
            from .raw_ingest import execute_raw
            result=execute_raw(store,run,tmp,progress)
        elif task=='evaluate':
            from .evaluation import evaluate
            result=evaluate(store,run['batch_id'],run['config']['run_ids'],tmp,progress)
        elif task=='review':
            import copy
            body=run['config'];base=store.run(body['run_id']);result=copy.deepcopy(store.result(base['id']));track=body['track_id'];source=body['source_id']
            pp=[p for p in result['points'] if p['track_id']==track]
            if not pp:raise ValueError('指定航迹不存在')
            for p in pp:p['source_id']=source;p['association_state']='manual_confirmed'
            for seg in result['segments']:
                if seg['track_id']==track:seg['source_id']=source;seg['identity_state']='manual_confirmed'
            for tr in result.get('tracks',[]):
                if tr['id']==track:tr['source_id']=source;tr['identity_state']='manual_confirmed'
            result['sources'].append({'id':source,'kind':'Source','identity_state':'manual_confirmed','evidence_ids':[p['id'] for p in pp]})
            if body.get('occupancy_run_id'):
                occrun=store.run(body['occupancy_run_id'])
                if occrun['task']!='occupancy' or occrun['batch_id']!=base['batch_id'] or occrun['stale']:raise ValueError('活动映射需本批次有效占用版本')
                occupancy_result=store.result(occrun['id']);result['auxiliary_events']=occupancy_result['events'];result['auxiliary_decisions']=occupancy_result['decisions']
                result['occupancy_parent_run_id']=occrun['id']
            eventids=set(body.get('confirmed_event_ids',[]));known={e['id'] for e in result['auxiliary_events']}
            if not eventids<=known:raise ValueError('确认事件ID不存在')
            from .algorithms.occupancy import confirmed_source_statistics
            mapping=result.get('confirmed_event_source_mappings',{});mapping.update({id:source for id in eventids});result['confirmed_event_source_mappings']=mapping
            pub=store.dataset(run['batch_id'])['manifest']['public'];result['source_statistics']=confirmed_source_statistics(result['auxiliary_events'],result['auxiliary_decisions'],mapping,int(pub['start_ns']),int(pub['end_ns']))
            result['source_statistics_note']='仅统计人工独立确认的活动事件；确认航迹身份不自动确认整段活动归属'
            result['metadata']={**result['metadata'],'run_id':id,'task':'review','parent_run_id':base['id'],'revision':body,'created':utcnow()}
            with store.connect() as c:
                c.execute('INSERT INTO reviews VALUES(?,?,?,?,?)',(id,base['id'],id,utcnow(),json.dumps(body,ensure_ascii=False)))
                for old in store.runs():
                    if old['id'] in (base['id'],id):continue
                    cfg0=store.run(old['id'])['config']
                    if base['id'] in json.dumps(cfg0):c.execute('UPDATE runs SET stale=1 WHERE id=?',(old['id'],))
        else:raise ValueError('未知任务类型')
        if 'metadata' not in result:result['metadata']={'run_id':id,'task':task,'created':utcnow(),'configuration':run['config'],'algorithm_version':VERSION}
        result['metadata'].update(build_id=BUILD_ID,implementation_hashes=IMPLEMENTATION_HASHES)
        stop.set();monitor.join();result['runtime_metrics' if 'metrics' in result else 'metrics']={'wall_s':time.perf_counter()-wall,'sampled_peak_rss_mb':peak[0]/1024**2,'rss_sample_period_s':.05,'pid':os.getpid()}
        for record in _records(result):
            record.update(run_id=id,algorithm_version=VERSION,build_id=BUILD_ID,config_hash=result['metadata'].get('config_hash',config_hash(cfg)),created=result['metadata']['created'])
            record.setdefault('quality',0)
        write_json(tmp/'result.json',result)
        if task=='raw_analysis':
            from .result_views import write_views
            write_views(result,tmp,tmp/'result.json')
        partial=bool(result.get('data_quality')) or (task=='field' and not any(s['coverage_ratio']>0 for s in result.get('slices',[]))) or (task=='trajectory' and not result.get('fixes')) or (task=='raw_process' and any(w['state']!='parsed' for w in result.get('work',[])))
        files={str(p.relative_to(tmp)):digest(p) for p in tmp.rglob('*') if p.is_file()};write_json(tmp/'artifact_manifest.json',{'files':files,'algorithm':VERSION,'request_hash':run['config_hash'],'publish_status':'partial' if partial else 'succeeded'})
        final=store.data/'runs'/id;tmp.rename(final)
        records=_records(result)
        # One database transaction publishes all derived index rows and the success state.
        with store.connect() as c:
            for r in records:
                c.execute('INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)',(run['batch_id'] or '',id,r['id'],r['kind'],int(r.get('time_ns',r.get('start_ns',0))),r.get('station_id'),r.get('source_id'),json.dumps(clean(r),ensure_ascii=False,allow_nan=False)))
            c.execute('UPDATE runs SET status=?,progress=100,message=?,result_path=?,updated=? WHERE id=?',('partial' if partial else 'succeeded','已发布；含受限输出' if partial else '计算与发布完成',str(final),utcnow(),id))
        if task=='raw_analysis':
            staging=(store.data/'raw_ingestion'/'prepared'/id).resolve()
            if staging.is_relative_to(store.data.resolve()) and staging.exists():
                try:shutil.rmtree(staging)
                except OSError as exc:print('已发布结果完整；中间输入副本暂未清理：',str(staging),str(exc),flush=True)
        return result
    except Exception as e:
        from .raw_ingest import RawStopped
        if isinstance(e,RawStopped):
            stop.set();monitor.join();store.update(id,status=e.state,message='原始处理已暂停/取消；检查点保留',error=None)
            if tmp.exists():shutil.rmtree(tmp)
            raise
        stop.set();monitor.join();store.update(id,status='failed',message='失败，结果未发布',error=f'{type(e).__name__}: {e}')
        (store.data/'logs'/(id+'.log')).write_text(traceback.format_exc(),encoding='utf8')
        if tmp.exists():shutil.rmtree(tmp)
        raise

def run_sync(store,task,batch_id=None,config=None):
    heartbeat=store.data/'worker_heartbeat.json'
    if heartbeat.exists() and time.time()-heartbeat.stat().st_mtime<15:
        r=store.queue(task,batch_id,config)
        while True:
            status=store.run(r['id'])
            if status['status'] in ('succeeded','partial'):return status
            if status['status']=='failed':raise RuntimeError(status['error'])
            if time.time()-heartbeat.stat().st_mtime>30:raise RuntimeError('本地工作进程失联，任务未发布；重启工作进程后恢复')
            time.sleep(.15)
    # Atomic INSERT in running state prevents a concurrent worker from claiming this task.
    r=store.queue(task,batch_id,config,initial_status='running');execute(store,r);return store.run(r['id'])
