/** UTC纳秒字符串的无损显示。Date只处理整数秒，余数由BigInt保留，不把显示精度当授时精度。 */
export function preciseTime(value:unknown,zone:'UTC'|'Beijing'='Beijing'):string{
 if(value==null||value==='')return '—';
 const text=String(value);
 let epoch:bigint;
 if(/^-?\d+$/.test(text))epoch=BigInt(text);
 else{
  const match=text.match(/^(.*?)(?:\.(\d{1,9}))?Z$/);
  if(!match)return text+'（时间格式待核对）';
  const milliseconds=Date.parse(match[1]+'Z');
  if(!Number.isFinite(milliseconds))return '时间格式无效';
  epoch=BigInt(milliseconds)*1000000n+BigInt((match[2]||'').padEnd(9,'0'));
 }
 let seconds=epoch/1000000000n,remainder=epoch%1000000000n;
 if(remainder<0){seconds-=1n;remainder+=1000000000n;}
 const calendar=new Date(Number(seconds+(zone==='Beijing'?28800n:0n))*1000).toISOString().slice(0,19).replace('T',' ');
 const fraction=remainder.toString().padStart(9,'0');
 return calendar+'.'+(fraction.endsWith('000')?fraction.slice(0,6):fraction)+(zone==='UTC'?' UTC':' 北京时间');
}
export function relativeSeconds(value:string,origin:string){return Number(BigInt(value)-BigInt(origin))/1e9;}
export function downloadRows(rows:Record<string,any>[],name:string){
 const fields=Array.from(new Set(rows.flatMap(row=>Object.keys(row))));
 const escape=(value:any)=>'"'+String(value==null?'':typeof value==='object'?JSON.stringify(value):value).replaceAll('"','""')+'"';
 const content='\ufeff'+[fields.map(escape).join(','),...rows.map(row=>fields.map(field=>escape(row[field])).join(','))].join('\r\n');
 const url=URL.createObjectURL(new Blob([content],{type:'text/csv;charset=utf-8'}));
 const anchor=document.createElement('a');anchor.href=url;anchor.download=name;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

/** 筛选只接受有明确UTC基准的ISO或整数纳秒；不猜测无时区输入。 */
export function filterNanoseconds(value:string):bigint|null{
 if(!value)return null;
 if(/^-?\d+$/.test(value))return BigInt(value);
 const match=value.match(/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z$/);
 if(!match)return null;
 const milliseconds=Date.parse(match[1]+'Z');
 return Number.isFinite(milliseconds)?BigInt(milliseconds)*1000000n+BigInt((match[2]||'').padEnd(9,'0')):null;
}
