"""Union real support across files; do not average per-file percentages."""
from collections import defaultdict
from .algorithms.occupancy import interval_stats,rid
from .common import to_ns

def aggregate(store,groups,cfg):
    iq=[g for g in groups if g['task'] in ('occupancy','spectrum')]
    if not iq:return {'collection_summaries':[],'collection_regional':[],'collection_events':[],'statistics_window':None}
    start=to_ns(cfg['start']) if cfg.get('start') else min(int(g['start_ns']) for g in iq)
    end=to_ns(cfg['end']) if cfg.get('end') else max(int(g['end_ns']) for g in iq)
    support=defaultdict(list);references=defaultdict(list);qualities=defaultdict(int);bands={}
    for group in iq:
        if group['task']!='occupancy':continue
        result=store.result(group['run_id']);bands.update({b['id']:b for b in group['bands']})
        for s in result['summaries']:
            key=(s['station_id'],s['band_id']);references[key].append(s['id']);qualities[key]|=s.get('quality',0)
            if len(result.get('point_statistics',[]))==1:
                cells=next((r['cells'] for r in result['regional'] if r['band_id']==s['band_id']),[])
            else:
                ds=[d for d in result['decisions'] if d['station_id']==s['station_id'] and d['band_id']==s['band_id']]
                cells=interval_stats([{'a':d['start_ns'],'b':d['end_ns'],'state':d['state']} for d in ds],start,end)['cells']
            support[key].extend({'a':int(c['start_ns']),'b':int(c['end_ns']),'state':c['state'],'station_id':s['station_id'],'id':s['id']} for c in cells)
    summaries=[];regional=[];events=[];byband=defaultdict(list)
    for (station,band),segments in support.items():
        stats=interval_stats(segments,start,end);cells=stats.pop('cells');byband[band].extend(segments)
        summaries.append({'id':rid('collection_summary',station,band),'kind':'OccupancySummary','station_id':station,'band_id':band,'object_type':'station_channel_collection_window','start_ns':start,'end_ns':end,'quality':qualities[station,band],'evidence_ids':references[station,band],**stats})
        active=None
        for cell in cells:
            if cell['state']!='OCCUPIED':active=None;continue
            if active and active['end_ns']==cell['start_ns']:active['end_ns']=cell['end_ns'];active['duration_s']=(active['end_ns']-active['start_ns'])/1e9
            else:
                b=bands[band];active={'id':rid('collection_event',station,band,cell['start_ns']),'kind':'SignalEvent','station_id':station,'band_id':band,'start_ns':cell['start_ns'],'end_ns':cell['end_ns'],'duration_s':(cell['end_ns']-cell['start_ns'])/1e9,'frequency_low_hz':b['low_hz'],'frequency_high_hz':b['high_hz'],'source_id':None,'quality':qualities[station,band],'evidence_ids':references[station,band]};events.append(active)
    for band,segments in byband.items():regional.append({'band_id':band,**interval_stats(segments,start,end)})
    return {'collection_summaries':summaries,'collection_regional':regional,'collection_events':events,'statistics_window':{'start_ns':str(start),'end_ns':str(end),'duration_s':(end-start)/1e9,'scope':'全部所选IQ任务观测的时间跨度，背景记录不扩大统计窗口','method':'按真实支持区间求并集，不平均文件占用率'}}
