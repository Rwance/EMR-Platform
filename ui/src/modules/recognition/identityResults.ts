/** Candidate presentation only; never infer identity, evaluate, or rank by a new score. */
import type {ResultRow as Row} from './resultAdapter';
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
  return {event_key:e.event_key,event_id:e.event_id,source_event_key:e.source_event_key,iq_file:e.iq_file,
   experiment_version:e.experiment_version,source_result_file:e.source_result_file,source_results_csv:e.source_results_csv,
   identity_status:saved?.identity_status??e.identity_state??'unknown',candidates:ranked,
   top1_station_id:ranked[0]?.station_id??null,top2_station_id:ranked[1]?.station_id??null,top3_station_id:ranked[2]?.station_id??null};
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
 const fields=['event_id','event_key','iq_file','experiment_version','top1_station_id','top2_station_id','top3_station_id','identity_status','candidate_sources','source_results_csv'];
 const quote=(v:unknown)=>'"'+String(v??'').replace(/"/g,'""')+'"';
 return '\uFEFF'+[fields.map(quote).join(','),...rows.map(r=>fields.map(k=>quote(k==='candidate_sources'?r.candidates.map((c:Row)=>c.candidate_source).join(';'):r[k])).join(','))].join('\r\n');
}
export function downloadIdentity(rows:Row[]){const u=URL.createObjectURL(new Blob([identityCSV(rows)],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=u;a.download='recognition-identity-candidates.csv';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);}
