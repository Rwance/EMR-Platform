from __future__ import annotations
from collections import defaultdict
import numpy as np
from scipy.spatial import KDTree,Delaunay,QhullError
from ..common import Quality,write_json,clean,digest
from ..coordinates import field_db
from .occupancy import rid

def restricted_idw(points,values,queries,radius=450.,max_neighbors=8,power=2):
    pts=np.asarray(points,float).reshape(-1,2);v=np.asarray(values,float);q=np.asarray(queries,float).reshape(-1,2)
    result=np.full(len(q),np.nan);count=np.zeros(len(q),dtype='uint16');nearest=np.full(len(q),np.nan);used=np.full((len(q),max_neighbors),-1,dtype='int32');reason=np.full(len(q),1,dtype='uint8')
    if len(pts)==0:return result,count,nearest,used,reason
    dist,idx=KDTree(pts).query(q,k=min(max_neighbors,len(pts)))
    if dist.ndim==1:dist=dist[:,None];idx=idx[:,None]
    nearest=dist[:,0];good=dist<=radius
    # A measured value is valid without requiring neighboring observations.
    exact=dist[:,0]<=1e-8;result[exact]=v[idx[exact,0]];count[exact]=1;used[exact,0]=idx[exact,0];reason[exact]=0
    rank_ok=False
    if len(pts)>=3:
        singular=np.linalg.svd(pts-pts.mean(0),compute_uv=False);rank_ok=singular[0]>0 and singular[1]/singular[0]>1e-3
    if not rank_ok:reason[~exact]=2;return result,count,nearest,used,reason
    try:in_hull=Delaunay(pts).find_simplex(q)>=0
    except QhullError:reason[~exact]=2;return result,count,nearest,used,reason
    count[~exact]=good[~exact].sum(1);eligible=(count>=3)&in_hull&~exact
    reason[~in_hull&~exact]=3;reason[(count<3)&in_hull&~exact]=4
    # Global hull alone does not establish non-collinearity of the local radius support.
    denom=np.maximum(good.sum(1),1);local=pts[idx];mean=(local*good[:,:,None]).sum(1)/denom[:,None]
    centered=(local-mean[:,None,:])*good[:,:,None];cov=np.einsum('nki,nkj->nij',centered,centered)
    eig=np.linalg.eigvalsh(cov);local_rank=eig[:,0]>eig[:,1]*1e-6
    reason[eligible&~local_rank]=2;eligible&=local_rank
    if np.any(eligible):
        dd=dist[eligible];ix=idx[eligible];gg=good[eligible];weights=np.where(gg,1/(dd**power+1e-12),0)
        result[eligible]=(weights*v[ix]).sum(1)/weights.sum(1);used[np.where(eligible)[0],:ix.shape[1]]=np.where(gg,ix,-1);reason[eligible]=0
    return result,count,nearest,used,reason

def compute(obs,cfg,out,progress=lambda p,m:None):
    pub=obs.public;start=int(pub['start_ns']);end=int(pub['end_ns']);step=int(pub['step_s']*1e9)
    definition=pub.get('field_definition',{'detector':'RMS','polarization':'isotropic_sim','height_datum':'local_simulation'})
    xmin,ymin,xmax,ymax=pub['bounds_m'];dx=pub['grid_m']
    if not np.isfinite([xmin,ymin,xmax,ymax,dx]).all() or dx<=0 or xmax<=xmin or ymax<=ymin or step<=0:raise ValueError('网格/时间范围无效')
    cells=np.ceil((xmax-xmin)/dx)*np.ceil((ymax-ymin)/dx)
    if cells>250000 or cells*len(pub['bands'])*max(1,np.ceil((end-start)/step))>5000000:raise ValueError('场图规模超过单机限制，请缩小时间或空间范围')
    xs=np.arange(xmin+dx/2,xmax,dx);ys=np.arange(ymin+dx/2,ymax,dx);xx,yy=np.meshgrid(xs,ys);queries=np.c_[xx.ravel(),yy.ravel()]
    rows=obs.rows('field');slices=[];issues=[];byband=defaultdict(list)
    for r in rows:
        try:
            p=obs.pose(r);cal=obs.calibrations.get(r.get('calibration_id'))
            if not cal or not cal.get('verified') or int(r.get('quality',0))&Quality.UNCALIBRATED:raise ValueError('UNCALIBRATED：保留接收量，不能生成场强')
            val=field_db(r['value'],r['unit'],cal);byband[r['band_id']].append({**r,'x_m':p['x_m'],'y_m':p['y_m'],'field_dbvpm':val})
        except ValueError as e:issues.append({'id':r['id'],'reason':str(e),'raw_value':r.get('value'),'raw_unit':r.get('unit')})
    targets=list(range(start,end,step));arrdir=out/'arrays';arrdir.mkdir(exist_ok=True)
    total=len(targets)*len(pub['bands']);n=0
    for time in targets:
        for band in pub['bands']:
            n+=1;sid=rid('field',time,band['id'],pub['height_m']);candidates=byband[band['id']];chosen=[];excluded=[]
            for r in candidates:
                if abs(r['time_ns']-time)>cfg['field_tolerance_s']*1e9:continue
                reason=None
                if abs(r['height_m']-pub['height_m'])>cfg['height_tolerance_m']:reason='高度不一致'
                elif any(r.get(key)!=definition.get(key) for key in ('detector','polarization','height_datum')):reason='检波/极化/高度基准与当前切片不一致'
                elif not np.isclose(r.get('bandwidth_hz',0),band['high_hz']-band['low_hz']):reason='测量带宽不一致'
                elif int(r.get('quality',0))&int(Quality.MISSING|Quality.INVALID|Quality.TIME_UNCERTAIN):reason='数据缺测、无效或时间未校准'
                if reason:excluded.append({'id':r['id'],'reason':reason})
                else:chosen.append(r)
            # Deduplicate records and average only compatible co-located calibrated measurements.
            uniq={r['id']:r for r in chosen};locs=defaultdict(list)
            for r in uniq.values():locs[(r['x_m'],r['y_m'])].append(r)
            points=[];values=[];samples=[]
            for (x,y),rr in sorted(locs.items()):
                points.append([x,y]);values.append(np.mean([r['field_dbvpm'] for r in rr]));samples.append({'id':rid('field_measure',*[r['id'] for r in rr]),'x_m':x,'y_m':y,'value_dbvpm':values[-1],'evidence_ids':[r['id'] for r in rr],'station_ids':[r['station_id'] for r in rr],'time_offset_s':max(abs(r['time_ns']-time) for r in rr)/1e9})
            v,count,nearest,used,reason=restricted_idw(points,values,queries,cfg['idw_radius_m'],cfg['idw_max_neighbors'],cfg['idw_power'])
            arrays={'values':v.astype('float32').reshape(len(ys),len(xs)),'support_count':count.reshape(len(ys),len(xs)),'nearest_m':nearest.astype('float32').reshape(len(ys),len(xs)),'used_indices':used.reshape(len(ys),len(xs),-1),'reason':reason.reshape(len(ys),len(xs))}
            uris={}
            for key,a in arrays.items():name=f'{sid}_{key}.npy';np.save(arrdir/name,a);uris[key]='arrays/'+name
            slices.append({'id':sid,'kind':'FieldSlice','grid_id':rid('grid',sid),'time_ns':time,'band_id':band['id'],'height_m':pub['height_m'],'height_datum':definition['height_datum'],'field_definition':definition,'field_type':'total','unit':'dBV/m','shape':[len(ys),len(xs)],'x_min_m':xmin,'y_min_m':ymin,'dx_m':dx,'dy_m':dx,'method':'restricted_idw','parameter_provenance':cfg['parameter_provenance'],'coverage_ratio':float(np.isfinite(v).mean()),'samples':samples,'excluded':excluded,'arrays':uris,'array_checksums':{k:digest(out/vv) for k,vv in uris.items()},'evidence_ids':[r['id'] for r in uniq.values()],'data_age_s':max([s['time_offset_s'] for s in samples],default=None),'estimated':True,'quality':int(Quality.ESTIMATED if np.isfinite(v).any() else Quality.UNSUPPORTED),'reason_codes':{'0':'supported','1':'no_observation','2':'collinear_or_too_few','3':'outside_hull','4':'outside_radius_or_too_few'},'fixed_color_dbvpm':[-100,-20]})
            if n%10==0:progress(int(90*n/max(total,1)),'计算场强格心及有效支撑')
    grids=[{'id':s['grid_id'],'kind':'FieldGrid','slice_id':s['id'],'time_ns':s['time_ns'],'unit':'dBV/m','arrays':s['arrays'],'array_checksums':s['array_checksums'],'evidence_ids':[s['id']],'quality':s['quality']} for s in slices]
    return clean({'slices':slices,'grids':grids,'issues':issues,'data_quality':obs.issues,'raw_receiver_values':[r for r in rows if not r.get('calibration_id')],'grid_axis':'grid[j,i]; i east; j north','height_scope':'observed 2D layer only'})
