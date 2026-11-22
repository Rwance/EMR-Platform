export type Row = Record<string, any>;
import {API_REQUEST_TIMEOUT_MS} from '../lib/workspaceLocation';
export async function api(path:string,body?:any):Promise<any>{
 const controller = new AbortController();
 const deadline = setTimeout(() => controller.abort(), API_REQUEST_TIMEOUT_MS);
 try {
  const response = await fetch('/api'+path, {cache:'no-store',signal:controller.signal,...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
  const data = await response.json();
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail));
  return data;
 } catch (reason) {
  if (controller.signal.aborted) throw Error('后台请求超时，请检查本地服务；工作台会自动重连。');
  throw reason;
 } finally {clearTimeout(deadline);}
}
export const states:Row={queued:'等待处理',running:'处理中',succeeded:'已完成',partial:'完成（含受限部分）',failed:'失败',paused:'已暂停',cancelled:'已取消',interrupted:'已中断，可恢复',parsed:'已解析',registered:'已登记',ready:'已上传',uploading:'上传中',unsupported:'格式暂不支持',needs_profile:'缺少格式参数'};
export const roles:Row={measurement:'任务观测',pre_background:'发射前背景',task_background:'任务期间背景'};
export const fmt=(x:any,d=2)=>x==null?'—':Number(x).toFixed(d);
export const pct=(x:any)=>{if(x==null)return '无法计算';const p=Number(x)*100;return (p>0&&p<.01?p.toLocaleString('zh-CN',{maximumSignificantDigits:3,useGrouping:false}):p.toFixed(2))+'%';};
export function timestamp(ns:string|number|undefined){return ns?new Date(Number(BigInt(ns)/1000000n)).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3,hour12:false})+' 北京时间':'—';}
