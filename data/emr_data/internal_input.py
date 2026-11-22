"""Import an already normalized public.json/arrays package through the same UI."""
from pathlib import Path,PurePosixPath
import shutil
from .common import read_json,write_json,digest,DEFAULT_ALGORITHM
from .io import ALLOWED,import_batch

def analyze_internal(service,run,col,assets,progress):
    from .collections import _child,_prepared
    definitions=[a for a in assets if PurePosixPath(a['relative_path']).name=='public.json']
    if not definitions:return None
    groups=[];issues=[];counts={}
    for i,definition in enumerate(definitions):
        relative=PurePosixPath(definition['relative_path']).parent
        members=[a for a in assets if PurePosixPath(a['relative_path']).parent==relative and PurePosixPath(a['relative_path']).name in ALLOWED]
        key='internal-'+definition['id']
        def build(folder):
            d=folder/'observations';d.mkdir(exist_ok=True)
            for a in members:
                p=Path(a['path']);st=p.stat()
                if st.st_size!=a['size'] or st.st_mtime_ns!=a['mtime']:raise ValueError('内部格式来源已变化，请重新导入')
                sha=digest(p)
                if a['sha256'] and sha!=a['sha256']:raise ValueError('内部格式来源SHA不一致')
                with service.store.connect() as c:c.execute('UPDATE raw_asset SET sha256=? WHERE id=?',(sha,a['id']))
                shutil.copyfile(p,d/PurePosixPath(a['relative_path']).name)
            pub=read_json(d/'public.json')
            if pub.get('parameter_provenance')=='simulation':raise ValueError('正式平台不接收仿真批次，请导入真实资料')
            pub.update(processing_profile='automatic-v2',parameter_provenance='real_normalized_import',collection_id=col['id'])
            if not (d/'calibrations.json').exists():write_json(d/'calibrations.json',[])
            links=[]
            for kind in ['spectrum','locations','poses','field','bearings']:
                file=d/(kind+'.json')
                from .common import csv_read
                rows=read_json(file) if file.exists() else csv_read(d/(kind+'.csv')) if (d/(kind+'.csv')).exists() else []
                source=next((a for a in members if PurePosixPath(a['relative_path']).name in (kind+'.json',kind+'.csv')),None)
                if source:
                    for r in rows:links.append({'entity_id':r['id'],'raw_asset_id':source['id'],'source_sha256':digest(Path(source['path'])),'source_row':len(links)+1})
            pub['source_links']=links;write_json(d/'public.json',pub)
            return col['name']+' · 规范观测'
        try:
            progress(5+int(80*i/max(1,len(definitions))),'接入规范内部格式')
            ds=_prepared(service,run,key,build);pub=ds['manifest']['public'];n=ds['manifest']['counts']
            for k,v in n.items():counts[k]=counts.get(k,0)+v
            tasks=[]
            if n.get('SpectrumFrame'):tasks.append('occupancy')
            if n.get('LocationFix'):tasks.append('trajectory')
            if n.get('FieldObservation'):
                if run['config'].get('idw_radius_m'):tasks.append('field')
                else:issues.append({'task':'field','reason':'已导入场强观测，缺少有依据的IDW支持半径'})
            for task in tasks:
                cfg={**DEFAULT_ALGORITHM,'parameter_provenance':'engineering_initialization_not_real_calibration'}
                if task=='field':cfg['idw_radius_m']=run['config']['idw_radius_m']
                child=_child(service,run,key+'-'+task,task,ds['id'],cfg)
                groups.append({'task':task,'label':str(relative)+' · '+task,'batch_id':ds['id'],'run_id':child['id'],'start_ns':pub['start_ns'],'end_ns':pub['end_ns'],'bands':pub['bands'],'mode':'full','noise':pub.get('noise_model',{'method':'provided_reference_not_independently_certified'}) if task=='occupancy' else None})
        except ValueError as e:issues.append({'file':definition['relative_path'],'reason':str(e)})
    from .collection_stats import aggregate
    return {**aggregate(service.store,groups,run['config']),'collection_id':col['id'],'session_id':col['session_id'],'groups':groups,'backgrounds':[],'capabilities':{t:{'status':'available' if any(g['task']==t for g in groups) else 'unavailable','reason':None if any(g['task']==t for g in groups) else '当前规范观测未提供完整任务输入或配置'} for t in ('occupancy','trajectory','field')},'file_issues':issues,'data_quality':issues,'mode':'full','configuration':run['config'],'raw_counts':counts,'actual_files':len(assets),'scope_note':'规范内部格式接入；原始文件与单位保留。未验证真实精度及官方模板。'}
