from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.signal import welch
from ..common import Quality,config_hash,clean

def rid(*parts):return config_hash(parts)[:24]

def support_metrics(occupied_s,valid_s,window_s,invalid_s=0.):
    """Bounds express missing support, not an assumption that missing observations are idle."""
    unsupported=max(0.,window_s-valid_s)
    return {'window_s':window_s,'unsupported_s':unsupported,'unobserved_s':max(0.,unsupported-invalid_s),
            'full_window_occupancy_ratio':occupied_s/window_s if window_s>0 and unsupported<=1e-9 else None,
            'full_window_ratio_bounds':[occupied_s/window_s,min(1.,(occupied_s+unsupported)/window_s)] if window_s>0 else [None,None]}
def channel_width(f):
    if 3e6<=f<30e6:return 3000.
    if 30e6<=f<3e9:return 25000.
    if 3e9<=f<=18e9:return 1e6
    raise ValueError('1.5–3MHz未定义信道规则或频率超界')
def channel_bounds(f):
    w=channel_width(f);anchor=3e6 if f<30e6 else (30e6 if f<3e9 else 3e9)
    lo=anchor+np.floor((f-anchor)/w)*w;return float(lo),float(lo+w)
def integrate(psd_db,noise_db,edges,lo,hi,valid=None):
    edges=np.asarray(edges,float);p=np.asarray(psd_db,float);n=np.asarray(noise_db,float)
    if len(edges)!=len(p)+1 or len(n)!=len(p) or np.any(np.diff(edges)<=0):raise ValueError('谱边界或维度非法')
    overlap=np.maximum(0,np.minimum(edges[1:],hi)-np.maximum(edges[:-1],lo))
    good=np.isfinite(p)&np.isfinite(n)
    if valid is not None:good&=valid
    width=float(np.sum(overlap[good]));complete=bool(np.isclose(width,hi-lo,rtol=0,atol=1e-7))
    if width<=0:return {'state':'INVALID' if np.sum(overlap)>0 else 'UNOBSERVED','signal_db':None,'noise_db':None,'covered_hz':0,'complete':False}
    sp=float(np.sum(10**(p[good]/10)*overlap[good]));npow=float(np.sum(10**(n[good]/10)*overlap[good]))
    sd=10*np.log10(sp);nd=10*np.log10(npow)
    return {'state':('OCCUPIED' if sd>nd+3 else 'IDLE') if complete else 'INVALID','signal_db':sd,'noise_db':nd,'covered_hz':width,'complete':complete}
def interval_stats(segments,start,end):
    """Independent interval support union. Conflicting overlaps flagged, occupied wins."""
    clipped=[{**s,'a':max(start,int(s['a'])),'b':min(end,int(s['b']))} for s in segments if s['b']>start and s['a']<end]
    edges=defaultdict(list)
    for i,s in enumerate(clipped):
        if s['a']<s['b']:edges[s['a']].append((i,True));edges[s['b']].append((i,False))
    bounds=sorted({start,end,*edges});active={}
    valid=occ=invalid=0;cells=[]
    for a,b in zip(bounds,bounds[1:]):
        for i,enter in edges[a]:
            if enter:active[i]=clipped[i]
            else:active.pop(i,None)
        hits=list(active.values());good=[s for s in hits if s['state'] in ('OCCUPIED','IDLE')]
        if good:
            state='OCCUPIED' if any(s['state']=='OCCUPIED' for s in good) else 'IDLE';valid+=b-a;occ+=(b-a)*(state=='OCCUPIED')
        else:
            state='INVALID' if any(s['state']=='INVALID' for s in hits) else 'UNOBSERVED';invalid+=(b-a)*(state=='INVALID')
        cells.append({'start_ns':a,'end_ns':b,'state':state,'stations':sorted(set(s.get('station_id','') for s in good)),'evidence_ids':sorted(set(s.get('id','') for s in hits)),'conflict':len(set(s['state'] for s in good))>1})
    return {'occupied_s':occ/1e9,'valid_s':valid/1e9,'invalid_s':invalid/1e9,'occ_ratio':occ/valid if valid else None,'coverage_ratio':valid/(end-start) if end>start else None,'cells':cells,**support_metrics(occ/1e9,valid/1e9,(end-start)/1e9,invalid/1e9)}

def confirmed_source_statistics(events,decisions,mapping,start,end):
    """Only explicit external/manual confirmed event mappings may enter source statistics."""
    out=[]
    for source in sorted(set(mapping.values())):
        ee=[e for e in events if mapping.get(e['id'])==source];bands={e['band_id'] for e in ee};valid=[d for d in decisions if d['band_id'] in bands and d['state'] in ('OCCUPIED','IDLE')]
        observed=interval_stats([{'a':d['start_ns'],'b':d['end_ns'],'state':'IDLE','id':d['id']} for d in valid],start,end)
        activity=interval_stats([{'a':e['start_ns'],'b':e['end_ns'],'state':'OCCUPIED','id':e['id']} for e in ee],start,end)
        out.append({'source_id':source,'occupied_s':activity['occupied_s'],'valid_s':observed['valid_s'],'occ_ratio':activity['occupied_s']/observed['valid_s'] if observed['valid_s'] else None,'coverage_ratio':observed['coverage_ratio'],'evidence_ids':[e['id'] for e in ee],'identity_basis':'manual_or_trusted_external_confirmation'})
    return out

def welch_iq(path:Path,meta):
    if meta.get('datatype')!='cf32_le':raise ValueError('IQ样例仅显式支持cf32_le')
    iq=np.memmap(path,dtype='<c8',mode='r');fs=float(meta['sample_rate_hz']);frame=int(meta['frame_samples']);nper=int(meta['nperseg']);over=int(meta['noverlap'])
    if len(iq)!=int(meta['sample_count']) or nper>frame or over!=nper//2:raise ValueError('IQ元数据/分段不一致')
    frames=[];peak=[];power=[]
    for i in range(0,len(iq)-frame+1,frame):
        x=iq[i:i+frame];f,p=welch(x,fs=fs,window='hann',nperseg=nper,noverlap=over,nfft=nper,return_onesided=False,scaling='density',detrend=False)
        f=np.fft.fftshift(f)+meta['center_frequency_hz'];p=np.fft.fftshift(p);df=fs/nper
        frames.append({'offset_s':i/fs,'frequency_hz':f.tolist(),'psd':p.tolist(),'unit':'digital_amplitude_squared/Hz','freq_edges_hz':np.r_[f-df/2,f[-1]+df/2].tolist()});peak.append(float(f[np.argmax(p)]));power.append(float(np.sum(p)*df))
    return {'frames':frames,'peak_hz':peak,'integrated_power':power,'sample_count':len(iq),'bytes':len(iq)*8,'sample_rate_hz':fs,'nperseg':nper,'noverlap':over,'window':'hann','real_resolution_hz':fs/nper,'zero_padding_improves_resolution':False}

def noise_reference(obs,frames,psd,frame):
    """Same station/unit/gain only; reviewed idle references require explicit approval."""
    idx=frame['array_index']
    if obs.path('noise.npy').exists():
        verified=str(frame.get('noise_verified','false')).lower()=='true'
        return np.asarray(obs.array('noise.npy')[idx],float),'instrument_reference' if verified else obs.public.get('noise_model',{}).get('method','candidate_unverified'),verified
    candidates=[r for r in frames if r['station_id']==frame['station_id'] and r['unit']==frame['unit'] and r.get('gain_db',0)==frame.get('gain_db',0) and 0<=r['array_index']<len(psd)]
    approved=set(obs.public.get('noise_reviewed_idle_acquisition_ids',[]));reviewed=[r for r in candidates if r.get('acquisition_id',r['id']) in approved]
    selected=reviewed or candidates
    if not selected:raise ValueError('没有同编码/增益/单位噪声候选')
    values=np.asarray([psd[r['array_index']] for r in selected])
    return np.quantile(values,.5 if reviewed else .2,axis=0),'reviewed_idle' if reviewed else 'low_quantile_candidate',bool(reviewed)

def compute(obs,cfg,progress=lambda p,m:None):
    if cfg['threshold_db']!=3:raise ValueError('规则门限固定3dB，禁止调节')
    frames=obs.rows('spectrum');psd=obs.array('psd.npy');valid_array=obs.array('valid.npy') if obs.path('valid.npy').exists() else None;edges=np.asarray(obs.public['freq_edges_hz']);start=int(obs.public['start_ns']);end=int(obs.public['end_ns'])
    bounds=[(b['id'],b['low_hz'],b['high_hz']) for b in obs.public['bands'] if b['id'] in obs.public.get('occupancy_band_ids',[x['id'] for x in obs.public['bands']])]
    # Preselect overlapping PSD bins once. Integration still uses exact overlap bandwidths.
    slices={band:slice(max(0,int(np.searchsorted(edges,lo,side='right')-1)),min(len(edges)-1,int(np.searchsorted(edges,hi,side='left')))) for band,lo,hi in bounds}
    dec=[];point=defaultdict(list);seen=set();issues=[]
    for k,f in enumerate(sorted(frames,key=lambda x:(x['start_ns'],x['id']))):
        acquisition=f.get('acquisition_id',f['id'])
        if acquisition in seen:continue
        seen.add(acquisition);idx=f['array_index']
        if not 0<=idx<len(psd):issues.append({'id':f['id'],'reason':'谱数组索引越界'});continue
        p=np.asarray(psd[idx],float);n,noise_method,verified=noise_reference(obs,frames,psd,f);q=int(f.get('quality',0))
        if not verified:q|=Quality.NOISE_UNVERIFIED
        if f['unit'] not in ('dBm/Hz','dB(digital_amplitude_squared/Hz)'):issues.append({'id':f['id'],'reason':'频谱数组须为明确对数PSD单位；Welch线性PSD须先按10log10转换'});continue
        valid=np.isfinite(p)&np.isfinite(n)
        if valid_array is not None:valid&=np.asarray(valid_array[idx],bool)
        if q&int(Quality.MISSING|Quality.INVALID|Quality.TIME_UNCERTAIN):valid[:]=False
        point[f['station_id']].append((valid,p>n+3,f['id'],f['start_ns'],f['end_ns']))
        for band,lo,hi in bounds:
            try:
                expected=channel_width(lo)
                if not np.isclose(hi-lo,expected):raise ValueError('信道宽度不符合映射')
                sl=slices[band];d=integrate(p[sl],n[sl],edges[sl.start:sl.stop+1],lo,hi,valid[sl])
                if q&int(Quality.INVALID|Quality.TIME_UNCERTAIN):d['state']='INVALID'
                elif q&Quality.MISSING:d['state']='UNOBSERVED'
            except ValueError as e:d={'state':'INVALID','signal_db':None,'noise_db':None,'complete':False,'covered_hz':0};issues.append({'id':f['id'],'reason':str(e)})
            dec.append({'id':rid('decision',f['id'],band),'kind':'OccupancyDecision','frame_id':f['id'],'station_id':f['station_id'],'band_id':band,'start_ns':f['start_ns'],'end_ns':f['end_ns'],'quality':int(q),'threshold_db':3,'power_unit':'dBm' if f['unit']=='dBm/Hz' else 'dB(digital_amplitude_squared)','noise_method':noise_method,'evidence_ids':[f['id']],**d})
        if k%30==0:progress(int(k*75/max(1,len(frames))),'计算逐帧占用')
    summaries=[];events=[];regional=[];by_station_band=defaultdict(list);by_band=defaultdict(list)
    for d in dec:by_station_band[d['station_id'],d['band_id']].append(d);by_band[d['band_id']].append(d)
    for station in sorted(point):
        for band,lo,hi in bounds:
            ds=by_station_band[station,band]
            ss=interval_stats([{'a':x['start_ns'],'b':x['end_ns'],'state':x['state'],'id':x['id'],'station_id':station} for x in ds],start,end)
            cells=ss.pop('cells');eid_list=[];current=None
            for cell in cells:
                if cell['state']=='OCCUPIED':
                    if current and current['end_ns']==cell['start_ns']:current['end_ns']=cell['end_ns'];current['evidence_ids']+=cell['evidence_ids']
                    else:
                        current={'id':rid('event',station,band,cell['start_ns']),'kind':'SignalEvent','station_id':station,'band_id':band,'start_ns':cell['start_ns'],'end_ns':cell['end_ns'],'frequency_low_hz':lo,'frequency_high_hz':hi,'source_id':None,'evidence_ids':cell['evidence_ids'][:]};events.append(current);eid_list.append(current['id'])
                else:current=None
            quality=int(np.bitwise_or.reduce([x['quality'] for x in ds],initial=0))
            summaries.append({'id':rid('summary',station,band),'kind':'OccupancySummary','quality':quality,'object_type':'station_channel','station_id':station,'band_id':band,'start_ns':start,'end_ns':end,'observed_count':sum(x['state'] in ('OCCUPIED','IDLE') for x in ds),'occupied_count':sum(x['state']=='OCCUPIED' for x in ds),'event_count':len(eid_list),'evidence_ids':[x['id'] for x in ds],**ss})
    for band,lo,hi in bounds:
        ds=by_band[band];ss=interval_stats([{'a':x['start_ns'],'b':x['end_ns'],'state':x['state'],'id':x['id'],'station_id':x['station_id']} for x in ds],start,end)
        regional.append({'band_id':band,**ss})
    bins=[]
    for station,recs in point.items():
        v=np.array([x[0] for x in recs]);b=np.array([x[1] for x in recs]);valid=v.sum(axis=0);counts=(v&b).sum(axis=0)
        temporal_area=sum(np.diff(edges).dot(x[0])*((x[4]-x[3])/1e9) for x in recs)
        occupied_area=sum(np.diff(edges).dot(x[0]&x[1])*((x[4]-x[3])/1e9) for x in recs)
        # Time-frequency area from deduplicated channel support avoids overlapping time double-counts.
        station_s=[s for s in summaries if s['station_id']==station]
        area_valid=sum(s['valid_s']*(hi-lo) for s,(_,lo,hi) in zip(station_s,bounds));area_occ=sum(s['occupied_s']*(hi-lo) for s,(_,lo,hi) in zip(station_s,bounds))
        bins.append({'station_id':station,'valid_counts':valid.tolist(),'occupied_counts':counts.tolist(),'ratios':np.divide(counts,valid,out=np.full(len(valid),np.nan),where=valid>0).tolist(),'time_frequency_area_hz_s':{'numerator':area_occ,'denominator':area_valid,'ratio':area_occ/area_valid if area_valid else None},'raw_sample_area_hz_s':{'numerator':occupied_area,'denominator':temporal_area}})
    for e in events:e['evidence_ids']=sorted(set(e['evidence_ids']));e['duration_s']=(e['end_ns']-e['start_ns'])/1e9
    iq=welch_iq(obs.path('sample.iq'),obs.json('iq_meta.json')) if obs.path('sample.iq').exists() else None
    return clean({'decisions':dec,'summaries':summaries,'point_statistics':bins,'events':events,'regional':regional,'source_statistics':[],'source_statistics_note':'没有已确认事件—源映射，不生成源级占用','freq_edges_hz':edges,'iq_validation':iq,'issues':issues,'data_quality':obs.issues,'counts':{'input_frames':len(frames),'unique_frames':len(seen),'duplicate_frames':len(frames)-len(seen)}})
