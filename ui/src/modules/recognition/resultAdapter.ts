/** Module-only import guards. No model inference, SQL labelling, or unit substitution. */
export type ResultRow = Record<string, any>;
export function validateImport(value: ResultRow): 'real' | 'controlled' {
 if (!value || typeof value !== 'object') throw Error('结果必须为JSON对象');
 if (value.schema_version === 'recognition-controlled-v1') {
  if (value.data_category !== 'synthetic_controlled' || !value.experiment_version || !Array.isArray(value.metrics) || !value.source_file) throw Error('受控实验缺少版本、来源或指标');
  return 'controlled';
 }
 if (value.schema_version !== 'recognition-results-v1' || !value.dataset_id || !value.experiment_version || !Array.isArray(value.events)) throw Error('不支持的结果格式：需要数据集、实验版本及events');
 const ids=new Set<string>();
 for (const row of value.events) {
  if (!row.event_id || typeof row.iq_file !== 'string' || !/^-?\d+$/.test(row.start_ns) || !/^-?\d+$/.test(row.end_ns) || BigInt(row.end_ns)<=BigInt(row.start_ns)) throw Error('事件缺少有效ID、IQ文件或起止时间');
  if(ids.has(row.event_id)) throw Error('同一版本存在重复event_id');
  ids.add(row.event_id);
  if(row.data_category==='synthetic_controlled' || row.ground_truth_status==='synthetic') throw Error('真实IQ包不能混入受控设备事件');
  if(row.amplitude_value!=null && !row.amplitude_unit) throw Error('幅值缺少单位');
 }
 if ((value.candidates||[]).some((row:ResultRow)=>!ids.has(row.event_id))) throw Error('候选引用了本版本不存在的事件');
 return 'real';
}
export const eventKey=(dataset:string,version:string,id:string)=>JSON.stringify([dataset,version,id]);
export const knownPrediction=(value:unknown)=>value!=null && value!=='' && value!=='unknown' && value!=='not_inferred';
export function modelConflict(row:ResultRow) {
 return knownPrediction(row.modulation) && !['am','am-dsb','am-ssb','fm','wbfm','ssb','dsb'].includes(String(row.modulation).toLowerCase()) && row.signal_type==='analog_communication';
}
export function eventTime(row:ResultRow|null|undefined,edge:'start'|'end',zone:'UTC'|'Beijing',confirmedFormatter:(value:unknown,zone:'UTC'|'Beijing')=>string) {
 if(!row)return '—';
 if(row.time_basis_confirmed!==true)return String(row[edge==='start'?'signal_start_time':'signal_end_time']||row[edge+'_ns']||'—')+'（源时钟未确认）';
 return confirmedFormatter(row[edge+'_ns'],zone);
}
export function eventSummary(events:ResultRow[]) {
 const valid=(key:string)=>events.filter(r=>r[key]!=null && Number.isFinite(Number(r[key]))).length;
 return {files:new Set(events.map(r=>r.iq_file)).size,events:events.length,modulation:events.filter(r=>knownPrediction(r.modulation)).length,unknown:events.filter(r=>r.modulation==='unknown').length,signalType:events.filter(r=>knownPrediction(r.signal_type)).length,truncated:events.filter(r=>r.boundary_state && r.boundary_state!=='complete').length,frequency:valid('measured_center_frequency_hz'),bandwidth:valid('bandwidth_3db_hz'),amplitude:valid('amplitude_value'),measurable:events.filter(r=>r.bandwidth_3db_hz!=null&&r.amplitude_value!=null&&r.measured_center_frequency_hz!=null).length,anomalies:events.filter(r=>/limited|mixed|conflict|multiple|out_of|truncated/.test(JSON.stringify(r.quality||{}))).length};
}
/** Only derived result metadata is saved; no raw IQ bytes. Dedicated browser database. */
async function database():Promise<IDBDatabase> {
 return new Promise((resolve,reject)=>{const request=indexedDB.open('recognition-controlled-results',1);request.onupgradeneeded=()=>request.result.createObjectStore('versions',{keyPath:'experiment_version'});request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});
}
export async function saveControlled(value:ResultRow) {
 const db=await database();try{await new Promise<void>((resolve,reject)=>{const tx=db.transaction('versions','readwrite');const store=tx.objectStore('versions');const request=store.get(value.experiment_version);request.onsuccess=()=>{if(request.result && JSON.stringify(request.result)!==JSON.stringify(value)){tx.abort();return;}store.put(value);};tx.oncomplete=()=>resolve();tx.onabort=()=>reject(Error('同一受控实验版本已有不同内容，请使用新版本号'));tx.onerror=()=>reject(tx.error);});}finally{db.close();}
}
export async function loadControlled():Promise<ResultRow[]> {
 const db=await database();try{return await new Promise((resolve,reject)=>{const request=db.transaction('versions').objectStore('versions').getAll();request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});}finally{db.close();}
}
