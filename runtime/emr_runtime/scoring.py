"""Contest adapter only. No reconstruction rules are changed by these settings."""
import numpy as np
from scipy.optimize import linear_sum_assignment

DEFAULT_SCORING={'field_cells_ji':[],'field_minute_offsets':list(range(10)),'coordinate_basis':'official_cells_not_provided','max_trajectory_interpolation_gap_s':20.,'official_gap_confirmed':False,'occupancy_score_scale':None,'official_total_score':None}

def field_point_score(error):
    if error is None or not np.isfinite(error):return 0.
    return .2 if abs(error)<=3 else (.1 if abs(error)<=6 else 0.)

def trajectory_point_score(d):
    if d is None or not np.isfinite(d):return 0.
    if d<=100:return 1.
    if d<200:return (200-d)/100
    return 0.

def interpolate_segment(points,time,max_gap_s):
    ps=sorted([p for p in points if p['point_kind']!='coasting'],key=lambda p:int(p['time_ns']))
    exact=[p for p in ps if int(p['time_ns'])==time]
    if exact:return np.array(exact[0]['position'],float)
    for a,b in zip(ps,ps[1:]):
        ta,tb=int(a['time_ns']),int(b['time_ns'])
        if ta<time<tb and (tb-ta)/1e9<=max_gap_s:
            ratio=(time-ta)/(tb-ta);return np.array(a['position'])*(1-ratio)+np.array(b['position'])*ratio
    return None

def match_whole_tracks(reference,segments,points,max_gap_s):
    """Choose one global track assignment; never switch partners at individual timestamps.

    Missing overlap is penalized at 200m for assignment only; missing score is zero.
    Distances above 200m are retained as measured. Segments never interpolate across gaps.
    """
    sources=sorted({r['truth_source'] for r in reference});tracks=sorted({s['track_id'] for s in segments})
    byseg={s['id']:[p for p in points if p['segment_id']==s['id']] for s in segments}
    tracksegs={t:[s['id'] for s in segments if s['track_id']==t] for t in tracks}
    def at(t,time):
        values=[(s,interpolate_segment(byseg[s],time,max_gap_s)) for s in tracksegs[t]]
        values=[v for v in values if v[1] is not None]
        # Overlapping segments of one track are ambiguous, not cherry-picked by truth proximity.
        return values[0] if len(values)==1 else (None,None)
    cost=np.empty((len(sources),len(tracks)))
    for i,source in enumerate(sources):
        rr=[r for r in reference if r['truth_source']==source]
        for j,track in enumerate(tracks):
            dd=[]
            for r in rr:
                _,p=at(track,int(r['time_ns']));dd.append(float(np.linalg.norm(p-r['position'])) if p is not None else 200.)
            cost[i,j]=np.mean(dd)
    pairs={sources[i]:tracks[j] for i,j in zip(*linear_sum_assignment(cost))} if sources and tracks else {}
    rows=[]
    for r in sorted(reference,key=lambda x:(int(x['time_ns']),x['truth_source'])):
        track=pairs.get(r['truth_source']);seg,p=at(track,int(r['time_ns'])) if track else (None,None)
        d=float(np.linalg.norm(p-r['position'])) if p is not None else None
        rows.append({'truth_source':r['truth_source'],'time_ns':str(r['time_ns']),'track_id':track,'segment_id':seg,'distance_m':d,'score':trajectory_point_score(d)})
    per_source=[]
    for source in sources:
        rr=[r for r in rows if r['truth_source']==source];credit=sum(r['score'] for r in rr)
        per_source.append({'truth_source':source,'track_id':pairs.get(source),'truth_point_count':len(rr),'missing_points':sum(r['distance_m'] is None for r in rr),'score_numerator':credit,'score_denominator':len(rr),'normalized_score':credit/len(rr),'reported_score_2dp':format(credit/len(rr),'.2f')})
    return {'pairs':pairs,'rows':rows,'per_source':per_source,'matching_policy':'global_one_to_one_whole_track_mean_distance','missing_assignment_cost_m':200.,'missing_assignment_policy':'explicit_internal_adapter_not_confirmed_official'}

def occupancy_point_scores(reference,predicted):
    """Unscaled rule adapter; missing predictions remain in each denominator."""
    rows=[]
    for key,true in reference.items():
        value=predicted.get(key);error=abs(value-true) if value is not None else None
        rows.append({'id':key,'absolute_error':error,'frequency_hit':int(error is not None and error<.03),'channel_credit':(1 if error<.03 else .5 if error<.05 else .3 if error<.10 else 0) if error is not None else 0})
    n=len(rows)
    return {'rows':rows,'count':n,'frequency_hit_ratio':sum(r['frequency_hit'] for r in rows)/n if n else None,'channel_mean_credit':sum(r['channel_credit'] for r in rows)/n if n else None,'official_scale':None}
