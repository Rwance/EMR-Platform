/** Display/import contract only. Probabilities and evidence scores are never calculated here. */
import type {ResultRow as Row} from './resultAdapter';
export const CONFIDENCE_SCHEMA='identity-confidence-v1';
export const CSV_FIELDS=['event_id','top1_station_id','top2_station_id','raw_match_score','confidence_probability','confidence_status','evidence_score','candidate_margin','candidate_ambiguity','identity_status'];
export function validateConfidence(value:Row) {
 if(value?.schema_version!==CONFIDENCE_SCHEMA || !value.algorithm_version || !['real_iq','synthetic_controlled'].includes(value.data_domain) || !value.source_file || !/^[a-f0-9]{64}$/i.test(value.source_sha256||'') || !Array.isArray(value.predictions))throw Error('置信度包缺少版本、数据域、来源校验或predictions');
 const ids=new Set<string>();
 for(const row of value.predictions){
  if(!row.event_id || !row.source_event_key || !row.iq_file || row.algorithm_version!==value.algorithm_version || row.confidence_domain!==value.data_domain)throw Error('置信度行缺少原事件、文件、版本或域不一致');
  const key=recordKey(row);if(ids.has(key))throw Error('置信度包存在重复原事件/文件');ids.add(key);
  if(row.evidence_score!=null && (!Number.isFinite(row.evidence_score)||row.evidence_score<0||row.evidence_score>100))throw Error('证据充分度必须为0~100或null');
  if(row.candidate_margin!=null && (typeof row.candidate_margin!=='number'||!Number.isFinite(row.candidate_margin)))throw Error('候选区分度必须为有限数值或null');
  if(row.candidate_ambiguity!=null && typeof row.candidate_ambiguity!=='boolean')throw Error('竞争状态必须为布尔值或null');
  if(row.confidence_probability!=null){
   const p=row.confidence_probability;if(typeof p!=='number'||!Number.isFinite(p)||p<0||p>1)throw Error('概率必须为0~1或null');
   const c=value.calibration||{};
   if(c.independent_truth!==true || !/^[a-f0-9]{64}$/i.test(c.model_sha256||'') || !row.calibration_version)throw Error('非空概率缺少独立校准记录');
   if(value.data_domain==='real_iq' && (row.confidence_status!=='calibrated_real'||c.status!=='independent_real_test_checked'||c.label_source!=='independent_physical_identity'))throw Error('真实IQ不能使用合成校准概率或候选伪标签');
   if(value.data_domain==='synthetic_controlled' && (row.confidence_status!=='calibrated_synthetic'||c.status!=='independent_synthetic_test_checked'))throw Error('合成概率未通过独立域验证');
  }
 }
 return value;
}
const normalized=(x:unknown)=>String(x||'').replace(/\\/g,'/').toLowerCase();
export const recordKey=(row:Row)=>JSON.stringify([row.source_event_key||row.event_key,normalized(row.iq_file)]);
export function confidenceForEvents(events:Row[],pack?:Row,candidates:Row[]=[]):Row[]{
 const lookup=new Map((pack?.data_domain==='real_iq'?pack.predictions:[]).map((r:Row)=>[recordKey(r),r]));
 return events.map(event=>{
  const data=lookup.get(recordKey(event)) as Row|undefined;
  const ranked=candidates.filter(r=>r.event_id===event.event_id).slice().sort((a,b)=>Number(a.rank)-Number(b.rank));
  return {...event,...(data||{top1_station_id:ranked[0]?.station_key??null,top2_station_id:ranked[1]?.station_key??null,raw_match_score:ranked[0]?.match_score??null,confidence_probability:null,confidence_status:'not_evaluable',confidence_domain:'real_iq',evidence_score:null,candidate_margin:null,candidate_ambiguity:null,confidence_reason:'未导入与此原事件和IQ文件对应的标准指标'}),event_key:event.event_key,source_event_key:event.source_event_key||event.event_key};
 });
}
export function confidenceText(row:Row,realContext=false){
 if(row.confidence_domain==='synthetic_controlled' && realContext)return '暂不可用于真实IQ';
 const calibrated=row.confidence_status===(row.confidence_domain==='synthetic_controlled'?'calibrated_synthetic':'calibrated_real');
 if(row.confidence_probability==null || !calibrated)return row.confidence_status==='validation_failed'?'校准验证未通过':'暂不可评估';
 return (row.confidence_probability*100).toFixed(1)+'%';
}
export type ConfidenceFilters={status?:string,min?:string,max?:string,evidence?:string,ambiguity?:string,unavailable?:boolean,search?:string};
export function filterConfidence(rows:Row[],f:ConfidenceFilters){return rows.filter(row=>
 (!f.status||row.confidence_status===f.status)&&(!f.unavailable||row.confidence_probability==null)&&
 (!f.min||(row.confidence_probability!=null&&row.confidence_probability>=Number(f.min)/100))&&
 (!f.max||(row.confidence_probability!=null&&row.confidence_probability<=Number(f.max)/100))&&
 (!f.evidence||(row.evidence_score!=null&&row.evidence_score>=Number(f.evidence)))&&
 (!f.ambiguity||row.candidate_ambiguity===(f.ambiguity==='yes'))&&
 (!f.search||[row.event_id,row.iq_file,row.top1_station_id,row.top2_station_id].join(' ').toLowerCase().includes(f.search.toLowerCase())));}
export function confidenceCSV(rows:Row[]){
 const quote=(v:unknown)=>'"'+String(v??'').replace(/"/g,'""')+'"';
 return '\uFEFF'+[CSV_FIELDS.map(quote).join(','),...rows.map(r=>CSV_FIELDS.map(k=>quote(r[k])).join(','))].join('\r\n');
}
export function downloadConfidence(rows:Row[]){const url=URL.createObjectURL(new Blob([confidenceCSV(rows)],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='identity-confidence-filtered.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
async function db():Promise<IDBDatabase>{return new Promise((resolve,reject)=>{const r=indexedDB.open('recognition-identity-confidence',1);r.onupgradeneeded=()=>r.result.createObjectStore('versions',{keyPath:'storage_key'});r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});}
export async function saveConfidence(value:Row){validateConfidence(value);const d=await db();try{await new Promise<void>((resolve,reject)=>{const tx=d.transaction('versions','readwrite'),s=tx.objectStore('versions'),key=value.algorithm_version+':'+value.data_domain;const r=s.get(key);r.onsuccess=()=>{if(r.result&&JSON.stringify(r.result.value)!==JSON.stringify(value)){tx.abort();return;}s.put({storage_key:key,value});};tx.oncomplete=()=>resolve();tx.onabort=()=>reject(Error('同一置信度版本已有不同内容，请生成新版本'));tx.onerror=()=>reject(tx.error);});}finally{d.close();}}
export async function loadConfidence():Promise<Row[]>{const d=await db();try{return await new Promise((resolve,reject)=>{const r=d.transaction('versions').objectStore('versions').getAll();r.onsuccess=()=>resolve(r.result.map((x:Row)=>x.value));r.onerror=()=>reject(r.error);});}finally{d.close();}}
