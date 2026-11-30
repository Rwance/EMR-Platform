/** Candidate presentation only; never infer identity, evaluate, or rank by a new score. */
import type {ResultRow as Row} from './resultAdapter';
/** Closed-set identity decision; consumes existing ranks, never changes their scores. */

export function closedSetDecision(event:Row,candidates:Row[]){
 const valid=candidates.filter(c=>String(c.station_id??'').trim()&&!['unknown','null','none','not_inferred','unavailable'].includes(String(c.station_id).toLowerCase())&&Number.isFinite(Number(c.rank))&&Number(c.rank)>0).slice().sort((a,b)=>Number(a.rank)-Number(b.rank)||(String(a.station_id)<String(b.station_id)?-1:String(a.station_id)>String(b.station_id)?1:0));
 const reason=!event.event_id||!event.iq_file?'missing_required_event_fields':event.event_is_valid===false||['failed','invalid','not_detected'].includes(event.detection_status)?'invalid_detection':event.data_category!=='synthetic_controlled'&&!Number.isFinite(Number(event.measured_center_frequency_hz??event.measured_signal_center_freq_hz))?'missing_measured_frequency':!valid.length?'no_valid_candidates':null;
 const top=reason?null:valid[0];
 return {recognition_mode:'closed_set_top1',decision_mode:'closed_set_top1',predicted_top1_identity:top?.station_id??null,top2_candidate:reason?null:valid[1]?.station_id??null,top3_candidate:reason?null:valid[2]?.station_id??null,prediction_status:top?'predicted_unverified':'unavailable',identity_verification_status:'not_independently_verified',unavailable_reason:reason,candidates:valid};
}
export function top1Evaluation(source:Row|undefined,version:string):Row|null{
 if(!source||version!==source.experiment_version||source.data_category!=='synthetic_controlled'||!source.source_sha256)return null;
 const m=source.top1;if(!m||!Number.isInteger(m.correct)||!Number.isInteger(m.total)||m.total<=0||m.correct<0||m.correct>m.total||Math.abs(m.value-m.correct/m.total)>1e-10)return null;
 return {...m,experiment_version:source.experiment_version};
}

const normalized=(value:unknown)=>String(value||'').replace(/\\/g,'/').toLowerCase();
export const identityRecordKey=(row:Row)=>JSON.stringify([row.source_event_key||row.event_key,normalized(row.iq_file)]);
const stationID=(r:Row)=>r.station_key??r.reference_target_id??r.station_id;
const finite=(v:unknown)=>v==null||v===''?null:Number.isFinite(Number(v))?Number(v):null;
function ids(value:unknown):string[]{try{const v=typeof value==='string'?JSON.parse(value):value;return Array.isArray(v)?v.map(String):[];}catch{return [];}}
function candidateView(r:Row,event:Row,source?:Row):Row {
 return {rank:r.rank,station_id:stationID(r),station_type:r.station_type??r.target_type??null,
  reference_frequency_hz:finite(r.reference_frequency_hz??r.reference_center_frequency_hz??r.reference_freq_hz),
  identity_status:r.identity_status??r.identity_state??event.identity_state??'candidate_unverified',
  candidate_source:r.source_file??r.candidate_source??source?.source_file??event.matching_source_csv??event.source_results_csv??event.source_result_file??'来源未提供',
  algorithm_version:r.algorithm_version??source?.algorithm_version??event.experiment_version??null,
  event_id:event.event_id,event_key:event.event_key,iq_file:event.iq_file};
}
export function identityResults(events:Row[],candidates:Row[],packs:Row[]=[]):Row[]{
 const pack=packs.filter(p=>p.data_domain==='real_iq').at(-1);
 const lookup=new Map((pack?.predictions||[]).map((r:Row)=>[identityRecordKey(r),r]));
 return events.map(e=>{
  const native=candidates.filter(c=>c.event_id===e.event_id&&(!c.iq_file||normalized(c.iq_file)===normalized(e.iq_file))).slice().sort((a,b)=>Number(a.rank??Infinity)-Number(b.rank??Infinity));
  const saved=lookup.get(identityRecordKey(e)) as Row|undefined;
  let ranked=native.map(c=>candidateView(c,e));
  if(!ranked.length&&saved){
   const top=ids(saved.top3_station_ids);if(!top.length)top.push(...[saved.top1_station_id,saved.top2_station_id,saved.top3_station_id].filter(Boolean).map(String));
   ranked=top.map((id,index)=>candidateView({rank:index+1,station_key:id,identity_status:saved.identity_status},e,pack));
  }
  const decision=closedSetDecision(e,ranked);
  const score=(c:Row)=>finite(c.ranking_score??c.match_score);
  const tie=Number(native[0]?.top_frequency_tie_count)>1||(native.length>1&&score(native[0])!==null&&score(native[0])===score(native[1]));
  return {dataset_id:e.dataset_id??null,event_key:e.event_key,event_id:e.event_id,source_event_key:e.source_event_key,iq_file:e.iq_file,
   experiment_version:e.experiment_version,source_result_file:e.source_result_file,source_results_csv:e.source_results_csv,
   ...decision,identity_status:decision.prediction_status,reference_library:e.reference_library??null,reference_library_version:e.reference_library_version??null,result_source:e.source_results_csv??e.source_result_file??null,
   measured_center_frequency_hz:e.measured_center_frequency_hz,tied_top1:tie,tie_status:tie?'并列候选，身份尚未验证':'未提供并列证据',
   ranking_audit:native.map(c=>({rank:c.rank,station_id:stationID(c),ranking_score:score(c),source_file:c.source_file})),
   top1_station_id:decision.predicted_top1_identity,top2_station_id:decision.top2_candidate,top3_station_id:decision.top3_candidate};
 });
}
const hidden=/confidence|probabilit|brier|(^|_)ece($|_)|evidence_score|evidence_components|candidate_margin|distinguishability|(^|_)(CCR|FRR|FAR|OSCR|coverage)($|_)|(^|_)score($|_)|match_weight/i;
export function presentationDetails(value:unknown):unknown {
 if(Array.isArray(value))return value.map(presentationDetails);
 if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).filter(([key])=>!hidden.test(key)).map(([key,v])=>[key,presentationDetails(v)]));
 if(value==='low_confidence_unknown')return 'unknown（模型未接受类别）';
 if(typeof value==='string'&&/^[\[{]/.test(value.trim())){try{return presentationDetails(JSON.parse(value));}catch{/* Preserve non-JSON source text. */}}
 return value;
}
export function identityCSV(rows:Row[]){
 const fields=['dataset_id','experiment_version','event_id','event_key','iq_file','reference_library','recognition_mode','predicted_top1_identity','top2_candidate','top3_candidate','prediction_status','identity_verification_status','result_source','tied_top1','unavailable_reason','top1_station_id','top2_station_id','top3_station_id','candidate_sources'];
 const quote=(v:unknown)=>'"'+String(v??'').replace(/"/g,'""')+'"';
 return '\uFEFF'+[fields.map(quote).join(','),...rows.map(r=>fields.map(k=>quote(k==='candidate_sources'?r.candidates.map((c:Row)=>c.candidate_source).join(';'):r[k])).join(','))].join('\r\n');
}
export function downloadIdentity(rows:Row[]){const u=URL.createObjectURL(new Blob([identityCSV(rows)],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=u;a.download='recognition-identity-candidates.csv';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);}
export function identityJSON(rows:Row[]){return JSON.stringify({schema_version:'recognition-closed-set-v1',purpose:'内部闭集识别结果',recognition_mode:'closed_set_top1',events:rows},null,2);}
export function downloadIdentityJSON(rows:Row[]){const u=URL.createObjectURL(new Blob([identityJSON(rows)],{type:'application/json'}));const a=document.createElement('a');a.href=u;a.download='recognition-closed-set.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);}
