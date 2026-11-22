from __future__ import annotations
from collections import defaultdict
from itertools import combinations
import numpy as np
from scipy.optimize import least_squares,linear_sum_assignment
from filterpy.kalman import KalmanFilter
from ..coordinates import wrap
from ..common import Quality,clean
from .occupancy import rid,compute as occupancy_compute

def line_initial(positions,angles):
    xy=np.asarray(positions,float);a=np.asarray(angles,float)
    normal=np.c_[np.cos(a),-np.sin(a)]
    return np.linalg.lstsq(normal,(normal*xy).sum(1),rcond=None)[0]

def solve_aoa(positions,angles_deg,sigma_deg=None,bounds=(0,0,1000,1000),max_residual_deg=5.,condition_limit=1e5):
    xy=np.asarray(positions,float);theta=np.radians(angles_deg)
    if len(xy)<2:return {'valid':False,'reason':'single_station_direction_only'}
    directions=np.c_[np.sin(theta),np.cos(theta)];normal=np.c_[np.cos(theta),-np.sin(theta)]
    cond=float(np.linalg.cond(normal.T@normal))
    if not np.isfinite(cond) or cond>condition_limit:return {'valid':False,'reason':'near_parallel','condition_number':cond}
    initial=line_initial(xy,theta);xmin,ymin,xmax,ymax=bounds
    # Do not project an out-of-bounds unconstrained intersection into the allowed region.
    if np.any(initial<[xmin,ymin]) or np.any(initial>[xmax,ymax]):return {'valid':False,'reason':'unconstrained_intersection_outside','unconstrained_position':initial.tolist()}
    trusted=sigma_deg is not None and np.all(np.asarray(sigma_deg)>0)
    sigma=np.radians(sigma_deg) if trusted else np.full(len(xy),np.radians(1.0))
    crossing=np.arccos(np.clip(np.abs(directions@directions.T),0,1));combined=np.sqrt(sigma[:,None]**2+sigma[None,:]**2)
    significance=float(np.max(crossing/combined))
    if significance<3:return {'valid':False,'reason':'near_parallel_relative_to_angle_noise','crossing_significance':significance,'condition_number':cond}
    def residual(p):return wrap(np.arctan2(p[0]-xy[:,0],p[1]-xy[:,1])-theta)/sigma
    seeds=[initial,np.array([(xmin+xmax)/2,(ymin+ymax)/2])]
    sols=[least_squares(residual,s,bounds=([xmin,ymin],[xmax,ymax]),loss='soft_l1') for s in seeds]
    best=min(sols,key=lambda r:np.sum(residual(r.x)**2));pos=best.x
    res=np.degrees(wrap(np.arctan2(pos[0]-xy[:,0],pos[1]-xy[:,1])-theta));rms=float(np.sqrt(np.mean(res**2)))
    if not best.success or rms>max_residual_deg:return {'valid':False,'reason':'angular_residual_exceeded','residual_deg':res.tolist(),'rms_deg':rms}
    if np.any(((pos-xy)*directions).sum(1)<=0):return {'valid':False,'reason':'backward_intersection'}
    if np.linalg.norm(sols[0].x-sols[1].x)>100:return {'valid':False,'reason':'initialization_sensitive'}
    if np.min(np.r_[pos-[xmin,ymin],[xmax,ymax]-pos])<.05:return {'valid':False,'reason':'boundary_solution_uncertain'}
    cov=None
    if trusted:
        dx=pos[0]-xy[:,0];dy=pos[1]-xy[:,1];rr=np.maximum(dx*dx+dy*dy,1e-12)
        jac=np.c_[dy/rr,-dx/rr]/sigma[:,None];info=jac.T@jac
        if np.linalg.cond(info)<condition_limit:cov=np.linalg.inv(info).tolist()
    return {'valid':True,'position':pos.tolist(),'residual_deg':res.tolist(),'rms_deg':rms,'condition_number':cond,'covariance':cov,'uncertainty_basis':'simulation_angle_calibration' if trusted else 'unknown_no_error_radius'}

def transition(dt,accel=.5):
    F=np.array([[1,0,dt,0],[0,1,0,dt],[0,0,1,0],[0,0,0,1]],float)
    G=np.array([[dt*dt/2,0],[0,dt*dt/2],[dt,0],[0,dt]])
    return F,G@G.T*accel**2

def track_fixes(fixes,cfg):
    timelines=defaultdict(list)
    for f in fixes:timelines[int(f['time_ns'])].append(f)
    tracks=[];segments=[];points=[];associations=[];sources=[];conflicts=[]
    for time,fs in sorted(timelines.items()):
        active=[]
        for tr in tracks:
            gap=(time-tr['last_observed'])/1e9
            if tr['ended']:continue
            if gap>cfg['max_gap_s']:
                tr['ended']=True;tr['segment']['end_reason']='long_gap';continue
            dt=(time-tr['last_time'])/1e9;tr['kf'].F,tr['kf'].Q=transition(dt,cfg['acceleration_std_mps2']);tr['kf'].predict();tr['last_time']=time;active.append(tr)
        C=np.full((len(active),len(fs)),1e6);reason={}
        for a,tr in enumerate(active):
            for b,fix in enumerate(fs):
                if fix['band_id']!=tr['band_id']:continue
                if fix.get('association_scope')!=tr.get('association_scope'):continue
                if tr['source_id'] and fix.get('external_source_id') and fix['external_source_id']!=tr['source_id']:continue
                delta=np.array(fix['position'])-tr['kf'].x[:2];cov=fix.get('covariance');dist=float(np.linalg.norm(delta))
                physical=cfg['speed_limit_mps']*((time-tr['last_observed'])/1e9)+cfg['position_margin_m']
                if dist>physical:continue
                if cov is not None:
                    S=tr['kf'].P[:2,:2]+np.asarray(cov);cost=float(delta@np.linalg.solve(S,delta));gate=cost<=9.21
                else:cost=(dist/max(physical,1))**2;gate=True
                if gate:C[a,b]=cost;reason[a,b]={'distance_m':dist,'gate_radius_m':physical,'metric':'mahalanobis' if cov else 'physical_distance'}
        matched=set();used=set()
        if len(active) and len(fs):
            augmented=np.c_[C,np.full((len(active),len(active)),10.)]
            aa,bb=linear_sum_assignment(augmented)
            for a,b in zip(aa,bb):
                if b>=len(fs) or C[a,b]>=10:continue
                fix=fs[b];tr=active[a];alts=np.r_[np.delete(C[a],b),np.delete(C[:,b],a)];amb=(len(alts)>0 and np.min(alts)-C[a,b]<cfg['ambiguity_margin']) or fix.get('ambiguous',False)
                if amb:
                    conflicts.append({'time_ns':time,'track_id':tr['id'],'fix_id':fix['id'],'reason':'best_second_best_close_or_measurement_ambiguous'});continue
                R=np.asarray(fix['covariance']) if fix.get('covariance') is not None else None
                if R is not None:tr['kf'].R=R;tr['kf'].update(np.array(fix['position']))
                else:
                    # Without a validated R, retain the raw fix instead of inventing filtered precision.
                    tr['kf'].x[:2]=fix['position']
                tr['hits']+=1;tr['last_observed']=time;tr['segment']['end_ns']=time
                # Track continuity is not proof of physical identity.
                state='external_confirmed' if fix.get('external_source_id') else 'candidate_identity'
                p={'id':rid('point',tr['id'],time),'kind':'TrackPoint','track_id':tr['id'],'segment_id':tr['segment']['id'],'source_id':tr['source_id'],'time_ns':time,'position':tr['kf'].x[:2].tolist(),'velocity':tr['kf'].x[2:].tolist(),'covariance':tr['kf'].P[:2,:2].tolist() if R is not None else None,'filter_state':'active_trusted_R' if R is not None else 'disabled_no_validated_R','point_kind':'filtered' if R is not None else 'observed_fix','association_state':state,'continuity_confirmed':tr['hits']>=cfg['confirm_hits'],'evidence_ids':[fix['id']],'quality':int(Quality.ESTIMATED|(Quality.IDENTITY_UNCERTAIN if state!='external_confirmed' else 0))}
                points.append(p);associations.append({'id':rid('assoc',tr['id'],fix['id']),'kind':'Association','track_id':tr['id'],'fix_id':fix['id'],'time_ns':time,'cost':float(C[a,b]),'state':state,'evidence_ids':[fix['id']],**reason[a,b]});matched.add(a);used.add(b)
        for a,tr in enumerate(active):
            if a not in matched:
                points.append({'id':rid('coast',tr['id'],time),'kind':'TrackPoint','track_id':tr['id'],'segment_id':tr['segment']['id'],'source_id':tr['source_id'],'time_ns':time,'position':tr['kf'].x[:2].tolist(),'point_kind':'coasting','association_state':'unobserved_estimate','quality':int(Quality.ESTIMATED|Quality.IDENTITY_UNCERTAIN),'evidence_ids':[]})
        for b,fix in enumerate(fs):
            if b in used:continue
            id=rid('track',fix['id']);sid=rid('segment',fix['id']);source_id=fix.get('external_source_id') or None
            kf=KalmanFilter(dim_x=4,dim_z=2);kf.x=np.r_[fix['position'],[0.,0.]];kf.H=np.array([[1,0,0,0],[0,1,0,0]]);kf.P=np.diag([cfg['position_margin_m']**2]*2+[100]*2)
            seg={'id':sid,'kind':'TrackSegment','track_id':id,'source_id':source_id,'band_id':fix['band_id'],'association_scope':fix.get('association_scope'),'start_ns':time,'end_ns':time,'end_reason':'end_of_observations','identity_state':'external_confirmed' if source_id else 'candidate','evidence_ids':[fix['id']]};segments.append(seg)
            tracks.append({'id':id,'kf':kf,'band_id':fix['band_id'],'association_scope':fix.get('association_scope'),'last_time':time,'last_observed':time,'hits':1,'segment':seg,'ended':False,'source_id':source_id})
            points.append({'id':rid('point',id,time),'kind':'TrackPoint','track_id':id,'segment_id':sid,'source_id':source_id,'time_ns':time,'position':fix['position'],'covariance':fix.get('covariance'),'point_kind':'observed_fix','association_state':'external_confirmed' if source_id else 'candidate_identity','continuity_confirmed':False,'evidence_ids':[fix['id']],'quality':0 if source_id else int(Quality.IDENTITY_UNCERTAIN)})
            if source_id and not any(s['id']==source_id for s in sources):sources.append({'id':source_id,'kind':'Source','identity_state':'trusted_external','evidence_ids':[fix['id']]})
    track_records=[{'id':t['id'],'kind':'Track','source_id':t['source_id'],'band_id':t['band_id'],'segment_ids':[t['segment']['id']],'identity_state':t['segment']['identity_state'],'evidence_ids':[t['segment']['id']]} for t in tracks]
    dwell=[]
    for seg in segments:
        pp=sorted([p for p in points if p['segment_id']==seg['id'] and p['point_kind']!='coasting'],key=lambda p:p['time_ns']);group=[]
        def finish():
            if len(group)>=2 and (group[-1]['time_ns']-group[0]['time_ns'])/1e9>=cfg.get('dwell_min_s',20):
                dwell.append({'id':rid('dwell',seg['id'],group[0]['id']),'kind':'Dwell','segment_id':seg['id'],'track_id':seg['track_id'],'start_ns':group[0]['time_ns'],'end_ns':group[-1]['time_ns'],'duration_s':(group[-1]['time_ns']-group[0]['time_ns'])/1e9,'center_m':np.mean([p['position'] for p in group],axis=0).tolist(),'radius_m':cfg.get('dwell_radius_m',25),'quality':int(Quality.ESTIMATED|Quality.IDENTITY_UNCERTAIN),'evidence_ids':[p['id'] for p in group]})
        for p in pp:
            if group and (np.linalg.norm(np.array(p['position'])-group[0]['position'])>cfg.get('dwell_radius_m',25) or (p['time_ns']-group[-1]['time_ns'])/1e9>cfg['max_gap_s']):finish();group=[]
            group.append(p)
        finish()
    return {'tracks':track_records,'segments':segments,'points':points,'associations':associations,'sources':sources,'conflicts':conflicts,'dwell':dwell,'identity_note':'未提供可信外部ID或人工确认时，位置连续仅形成候选航迹，不自动确认物理辐射源。'}

def compute(obs,cfg,progress=lambda p,m:None):
    bearings=obs.rows('bearings');external=obs.rows('locations');occ=occupancy_compute(obs,cfg) if bearings else {'events':[],'decisions':[]};events=occ['events'];groups=defaultdict(list);directions=[];issues=[];fixes=[];eventgroups=[]
    for r in sorted(bearings,key=lambda x:(x['time_ns'],x['id'])):
        try:
            if int(r.get('quality',0))&int(Quality.MISSING|Quality.INVALID|Quality.TIME_UNCERTAIN):raise ValueError('测向缺测/无效/时间未核验')
            p=obs.pose(r);angle=(r['azimuth_deg']+(p['heading_deg'] if r.get('angle_frame')=='platform' else 0))%360
            if abs(p['time_ns']-r['time_ns'])>cfg['bearing_time_tolerance_s']*1e9:raise ValueError('测向时钟与位姿时间不一致')
            band=next((b for b in obs.public['bands'] if b['low_hz']<=r['frequency_hz']<b['high_hz']),None)
            if band is None:raise ValueError('无匹配频段')
            es=[e for e in events if e['station_id']==r['station_id'] and e['band_id']==band['id'] and e['start_ns']<=r['time_ns']<e['end_ns']]
            if not es:raise ValueError('没有时间频率兼容的占用活动')
            d={**r,'position':[p['x_m'],p['y_m']],'angle':angle,'band_id':band['id'],'event_ids':[e['id'] for e in es]}
            anchors=[t for t,b in groups if b==band['id'] and 0<=r['time_ns']-t<=cfg['bearing_time_tolerance_s']*1e9]
            anchor=max(anchors) if anchors else r['time_ns'];groups[(anchor,band['id'])].append(d)
            directions.append({'id':rid('direction',r['id']),'kind':'Direction','time_ns':r['time_ns'],'position':d['position'],'azimuth_deg':angle,'station_id':r['station_id'],'band_id':band['id'],'evidence_ids':[r['id']]})
        except ValueError as e:issues.append({'id':r['id'],'reason':str(e)})
    for gi,((time,band),rows) in enumerate(sorted(groups.items())):
        bystation=defaultdict(list)
        for r in rows:bystation[r['station_id']].append(r)
        if len(bystation)<2:issues.append({'time_ns':time,'reason':'single_station_direction_only'});continue
        stations=list(bystation);proposals={};attempt=0
        for a,b in combinations(rows,2):
            if a['station_id']==b['station_id']:continue
            attempt+=1
            if attempt>cfg['max_combinations']:break
            th=np.radians([a['angle'],b['angle']]);seed=line_initial([a['position'],b['position']],th)
            chosen=[]
            for st in stations:
                rs=bystation[st];chosen.append(min(rs,key=lambda r:abs(float(wrap(np.arctan2(seed[0]-r['position'][0],seed[1]-r['position'][1])-np.radians(r['angle']))))))
            key=tuple(sorted(r['id'] for r in chosen));proposals[key]=chosen
        if attempt>cfg['max_combinations']:issues.append({'time_ns':time,'band_id':band,'reason':'candidate_search_truncated','max_combinations':cfg['max_combinations'],'identity_state':'uncertain'})
        accepted=[]
        for key,rr in proposals.items():
            cal=all(obs.calibrations.get(r.get('calibration_id'),{}).get('verified') and r.get('sigma_deg',0)>0 for r in rr)
            solution=solve_aoa([r['position'] for r in rr],[r['angle'] for r in rr],[r['sigma_deg'] for r in rr] if cal else None,obs.public['bounds_m'],cfg['bearing_residual_deg'],cfg['condition_limit'])
            if not solution['valid']:
                issues.append({'time_ns':time,'evidence_ids':list(key),**solution});continue
            if any(np.linalg.norm(np.array(solution['position'])-s['position'])<20 for s in accepted):continue
            gid=rid('group',*key);eventgroups.append({'id':gid,'kind':'EventGroup','time_ns':time,'band_id':band,'candidate':True,'max_time_offset_s':max(abs(r['time_ns']-time) for r in rr)/1e9,'evidence_ids':list(key)+sorted(set(e for r in rr for e in r['event_ids']))})
            ext=set(r.get('external_source_id') for r in rr);trusted=next(iter(ext)) if len(ext)==1 and next(iter(ext)) else None
            fix={'id':rid('fix',*key),'kind':'LocationFix','time_ns':time,'band_id':band,'method':'robust_aoa_wls','evidence_ids':[gid],'bearing_ids':list(key),'source_id':None,'external_source_id':trusted,'ambiguous':False,**solution};accepted.append(fix)
        for f in accepted:
            alternatives=[g for g in accepted if g is not f and set(f['bearing_ids'])&set(g['bearing_ids'])]
            if alternatives:f['ambiguous']=True;f['quality']=int(Quality.IDENTITY_UNCERTAIN)
        fixes+=accepted
        if gi%10==0:progress(int(80*gi/max(1,len(groups))),'测向交汇与候选定位')
    for row in external:
        if int(row.get('quality',0))&int(Quality.MISSING|Quality.INVALID|Quality.TIME_UNCERTAIN|Quality.UNSUPPORTED):
            issues.append({'id':row['id'],'reason':'直接定位缺测/无效/时间或坐标依据未核验'});continue
        if not all(k in row for k in ('x_m','y_m','time_ns')):issues.append({'id':row['id'],'reason':'直接定位缺少时间/坐标'});continue
        if any(row[k] is None or not np.isfinite(row[k]) for k in ('x_m','y_m','time_ns')):issues.append({'id':row['id'],'reason':'直接定位时间/坐标为空或非有限'});continue
        if row.get('coordinate_frame','ENU')!='ENU':issues.append({'id':row['id'],'reason':'直接定位须显式转换为批次ENU'});continue
        if not (obs.public['bounds_m'][0]<=row['x_m']<=obs.public['bounds_m'][2] and obs.public['bounds_m'][1]<=row['y_m']<=obs.public['bounds_m'][3]):issues.append({'id':row['id'],'reason':'直接定位超出区域，不裁剪'});continue
        cov=None
        if str(row.get('covariance_verified','false')).lower()=='true' and all(row.get(k) not in ('',None) for k in ('cov_xx','cov_xy','cov_yy')):
            cv=np.array([[row['cov_xx'],row['cov_xy']],[row['cov_xy'],row['cov_yy']]])
            if np.min(np.linalg.eigvalsh(cv))>0:cov=cv.tolist()
            else:issues.append({'id':row['id'],'reason':'外部协方差非正定'});continue
        fixes.append({'id':rid('external_fix',row['id']),'kind':'LocationFix','position':[row['x_m'],row['y_m']],'time_ns':row['time_ns'],'band_id':row.get('band_id',obs.public['bands'][0]['id']),'method':'external_location','association_scope':row.get('association_scope'),'template_id':row.get('template_id'),'covariance':cov,'external_source_id':row.get('external_source_id'),'source_id':None,'evidence_ids':[row['id']],'ambiguous':False})
    tracking=track_fixes(fixes,cfg)
    return clean({'fixes':fixes,'event_groups':eventgroups,'directions':directions,'issues':issues,'auxiliary_events':events,'auxiliary_decisions':occ['decisions'],**tracking})
