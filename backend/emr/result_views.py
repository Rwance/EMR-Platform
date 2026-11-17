"""Small API read views over immutable calculation results (not new physics)."""
from pathlib import Path
import os,threading
from .common import read_json,write_json,config_hash,uid

LOCK=threading.Lock()
KEYS=('collection_id','session_id','parse_run_id','groups','backgrounds','capabilities','file_issues','mode','configuration','raw_counts','actual_files','scope_note','statistics_window','metadata','metrics','no_source_identity_inferred')

def compress(cells):
    result=[]
    for cell in cells:
        item=dict(cell)
        if result and int(result[-1]['end_ns'])==int(item['start_ns']) and {k:v for k,v in result[-1].items() if k not in ('start_ns','end_ns')}=={k:v for k,v in item.items() if k not in ('start_ns','end_ns')}:
            result[-1]['end_ns']=item['end_ns']
        else:result.append(item)
    return result

def write_views(result,directory,source):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True);(directory/'occupancy').mkdir(exist_ok=True)
    summaries=result.get('collection_summaries',[]);regional=result.get('collection_regional',[]);events=result.get('collection_events',[])
    mapping={}
    for band in sorted({s['band_id'] for s in summaries}):
        name=config_hash(band)[:24]+'.json';mapping[band]=name
        rows=[{**r,'cells':compress(r['cells'])} for r in regional if r['band_id']==band]
        write_json(directory/'occupancy'/name,{'metadata':{**result['metadata'],'statistics_window':result.get('statistics_window')},'summaries':[s for s in summaries if s['band_id']==band],'events':[e for e in events if e['band_id']==band],'regional':rows,'decisions':[],'point_statistics':[],'source_statistics':[],'counts':{'scope':'collection_window'}})
    stat=Path(source).stat();summary={k:result[k] for k in KEYS if k in result};summary.update(occupancy_files=mapping,collection_summaries=summaries,source_result_bytes=stat.st_size,source_result_mtime_ns=stat.st_mtime_ns)
    temp=directory/(uid('summary-')+'.tmp');write_json(temp,summary);os.replace(temp,directory/'summary.json')
    return summary

def get_view(store,id):
    run=store.run(id)
    if run['status'] not in ('succeeded','partial'):raise ValueError('任务尚无已发布结果')
    source=Path(run['result_path'])/'result.json';published=source.parent/'summary.json';cache=store.data/'query_cache'/id;marker=published if published.exists() else cache/'summary.json'
    with LOCK:
        if marker.exists():
            summary=read_json(marker);st=source.stat()
            if summary.get('source_result_bytes')==st.st_size and summary.get('source_result_mtime_ns')==st.st_mtime_ns:return summary,marker.parent
        result=store.result(id);summary=write_views(result,cache,source);return summary,cache

def occupancy_view(store,id,band=None):
    summary,base=get_view(store,id)
    if band in summary.get('occupancy_files',{}):return read_json(base/'occupancy'/summary['occupancy_files'][band])
    return {'metadata':{**summary.get('metadata',{}),'statistics_window':summary.get('statistics_window')},'summaries':summary.get('collection_summaries',[]),'regional':[],'events':[],'decisions':[],'point_statistics':[],'source_statistics':[],'counts':{'scope':'collection_window','detail':'指定band_id按需查询时间单元和活动事件'}}
