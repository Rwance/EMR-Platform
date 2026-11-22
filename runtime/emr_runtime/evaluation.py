"""Independent scorer. Only this module may read isolated truth; no reconstruction imports."""
from __future__ import annotations
from pathlib import Path
import math,json
import numpy as np
from scipy.optimize import linear_sum_assignment
from .common import read_json,write_json,csv_write,clean
from .scoring import trajectory_point_score,interpolate_segment,field_point_score,DEFAULT_SCORING

def error_summary(errors,total):
    a=np.asarray(errors,float);a=a[np.isfinite(a)]
    return {'valid_count':int(len(a)),'total_count':int(total),'coverage':len(a)/total if total else None,'mae':float(np.mean(np.abs(a))) if len(a) else None,'rmse':float(np.sqrt(np.mean(a*a))) if len(a) else None,'abs_p50':float(np.quantile(np.abs(a),.5)) if len(a) else None,'abs_p95':float(np.quantile(np.abs(a),.95)) if len(a) else None,'within_3db_among_valid':float(np.mean(np.abs(a)<=3)) if len(a) else None,'within_6db_among_valid':float(np.mean(np.abs(a)<=6)) if len(a) else None,'within_3db_among_all':float(np.sum(np.abs(a)<=3)/total) if total else None,'within_6db_among_all':float(np.sum(np.abs(a)<=6)/total) if total else None}
def evaluate(store,batch_id,run_ids,out,progress=lambda p,m:None):
    ds=store.dataset(batch_id);truthdir=Path(ds['path'])/'truth'
    if not (truthdir/'reference.json').exists():raise ValueError('未提供独立参考真值，不能进行实际精度评估')
    ref=read_json(truthdir/'reference.json');public=ds['manifest']['public'];metrics={};per=[]
    # Reject mixing batches or stale/failed output with current evaluation.
    results={}
    for task,id in run_ids.items():
        r=store.run(id)
        if r['batch_id']!=batch_id:raise ValueError('评估任务批次混用')
        if r['stale']:raise ValueError('依赖已过期，应先重算')
        results[task]=(r,store.result(id))
    if 'occupancy' in results:
        _,res=results['occupancy'];errors=[];compared=0;correct=0
        edges=np.asarray(res['freq_edges_hz']);bands={b['id']:b for b in public['bands']}
        for d in res['decisions']:
            if d['state'] not in ('OCCUPIED','IDLE'):continue
            f=ref['links'].get(d['frame_id'])
            if not f:continue
            b=bands[d['band_id']];weights=[max(0,min(edges[k+1],b['high_hz'])-max(edges[k],b['low_hz'])) for k in range(len(edges)-1)]
            sig=sum(10**(v/10)*w for v,w in zip(f['expected_psd_db'],weights));noise=sum(10**(v/10)*w for v,w in zip(f['noise_db'],weights))
            actual=10*math.log10(sig)>10*math.log10(noise)+3;compared+=1;correct+=actual==(d['state']=='OCCUPIED')
        metrics['occupancy']={'decision_count':compared,'correct_count':correct,'reference_decision_agreement':correct/compared if compared else None,'summaries':res['summaries'],'reference':'independent noiseless forward spectrum threshold, not transmitter duty cycle','official_total_score':None}
    progress(25,'独立占用核对完成')
    if 'field' in results:
        run,res=results['field'];base=Path(run['result_path']);truth=np.load(truthdir/'field_reference.npy',mmap_mode='r');times={int(t):i for i,t in enumerate(ref['grid_times_ns'])};bands={b['id']:i for i,b in enumerate(ref['bands'])};errors=[];total=0;lookup={}
        for sl in res['slices']:
            pred=np.load(base/sl['arrays']['values']);target=truth[times[int(sl['time_ns'])]*len(bands)+bands[sl['band_id']]];valid=np.isfinite(pred);diff=pred[valid]-target[valid];errors.extend(diff.tolist());total+=target.size;lookup[(int(sl['time_ns']),sl['band_id'])]=pred
            per.append({'slice_id':sl['id'],'time_ns':str(sl['time_ns']),'band_id':sl['band_id'],**error_summary(diff,target.size)})
        # Fixed, predeclared 50 scoring positions; not selected by reconstruction quality.
        positions=DEFAULT_SCORING['field_cells_ji'];score_rows=[];start=int(public['start_ns']);band=public['bands'][0]['id']
        for minute in range(10):
            time=start+minute*60*10**9
            for j,i in positions:
                pred=lookup.get((time,band));v=float(pred[j,i]) if pred is not None and np.isfinite(pred[j,i]) else None
                true=float(truth[times[time]*len(bands)+bands[band],j,i]) if time in times else None
                err=abs(v-true) if v is not None and true is not None else None;sc=field_point_score(err)
                score_rows.append({'minute':minute,'grid_i':i,'grid_j':j,'predicted':v,'reference':true,'absolute_error_db':err,'score':sc})
        metrics['field']={**error_summary(errors,total),'comparison':'independent analytic forward-model full grid; all unsupported cells retained in denominator','specified_50_score':sum(x['score'] for x in score_rows),'specified_50_points':score_rows,'fixed_cells_basis':DEFAULT_SCORING['coordinate_basis'],'max_score':10,'parameter_status':res['slices'][0]['parameter_provenance'] if res['slices'] else 'unknown'}
        csv_write(out/'field_slices.csv',per)
    progress(60,'独立场强参考及固定50点评分完成')
    if 'trajectory' in results:
        from .scoring import match_whole_tracks
        run,res=results['trajectory'];segments=res['segments'];points=res['points'];gap=run['config'].get('scoring_max_interpolation_gap_s',20.)
        matched=match_whole_tracks(ref['tracks'],segments,points,gap)
        allrows=matched['rows'];total=len(allrows);score=sum(r['score'] for r in allrows)
        errors=[r['distance_m'] for r in allrows if r['distance_m'] is not None]
        # Identity attribution from bearing evidence is evaluation-only; it never enters association.
        fix_labels={};mixed=0
        for fix in res['fixes']:
            labels=[ref['links'][id]['truth_source'] for id in fix.get('bearing_ids',[]) if id in ref['links'] and 'truth_source' in ref['links'][id]]
            if labels:fix_labels[fix['id']]=max(set(labels),key=labels.count);mixed+=len(set(labels))>1
        switches=0;association_total=0;association_correct=0;last={}
        for p in sorted(points,key=lambda x:int(x['time_ns'])):
            label=next((fix_labels[e] for e in p['evidence_ids'] if e in fix_labels),None)
            if label:
                association_total+=1
                if p['track_id'] in last:switches+=last[p['track_id']]!=label;association_correct+=last[p['track_id']]==label
                else:association_correct+=1
                last[p['track_id']]=label
        metrics['trajectory']={'truth_point_count':total,'position_count':len(errors),'time_coverage':len(errors)/total if total else None,'position_mae_m':float(np.mean(errors)) if errors else None,'position_p95_m':float(np.quantile(errors,.95)) if errors else None,'normalized_score':score/total if total else None,'matching_policy':matched['matching_policy'],'global_pairs':matched['pairs'],'missing_assignment_cost_m':matched['missing_assignment_cost_m'],'missing_assignment_policy':matched['missing_assignment_policy'],'missing_points_score_zero':True,'identity_consistency_among_attributable':association_correct/association_total if association_total else None,'identity_switches':switches,'mixed_bearing_fixes':mixed,'segment_count':len(segments),'long_gap_segments':sum(s['end_reason']=='long_gap' for s in segments),'identity_unconfirmed_points':sum(p['association_state']=='candidate_identity' for p in points),'interpolation_max_gap_s':gap,'official_cross_gap_policy':'未确认；内部严格分段','identity_accuracy_scope':'evaluation bearing-label attribution, not real equipment identity proof'}
        csv_write(out/'trajectory_points.csv',allrows)
        metrics['trajectory'].update(per_source_scores=matched['per_source'],point_weighted_mean_score=score/total if total else None,mean_per_source_score=float(np.mean([r['normalized_score'] for r in matched['per_source']])) if matched['per_source'] else None,sum_per_source_reported_credits=sum(float(r['reported_score_2dp']) for r in matched['per_source']),normalization_note='逐条真实轨迹分别保留N点分母；点加权平均仅为诊断，不能替代比赛逐轨迹信用求和；非10条真值不擅自缩放成10分')
    performance={task:r['metrics'] for task,(_,r) in results.items()}
    report={'batch_id':batch_id,'run_ids':run_ids,'validation_level':'合成场景独立参考验证','real_data_accuracy':'未验证','official_template_compatibility':'未验证','official_total_score':None,'metrics':metrics,'performance':performance,'test_parameter_policy':'simulation defaults; calibration/validation/holdout seed sets stored separately; holdout never used to tune parameters'}
    write_json(out/'evaluation.json',report)
    lines=['# 电磁态势融合重建仿真评估','', '本报告读取隔离truth与已发布算法结果。合成效果不能代表真实设备或比赛达标。','',f'批次：{batch_id}',f'运行版本：{run_ids}','', '## 分项结果','```json',json.dumps(clean(metrics),ensure_ascii=False,indent=2),'```','## 性能','```json',json.dumps(performance,ensure_ascii=False,indent=2),'```','## 未验证事项','真实数据精度、真实标定和官方提交模板均未验证；不提供未经澄清的官方总分。']
    (out/'report.md').write_text('\n'.join(lines),encoding='utf8');progress(95,'独立评估报告已生成');return clean(report)
