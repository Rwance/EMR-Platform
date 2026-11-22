/** 场图回放只选择冻结帧，不生成中间场强；纳秒使用BigInt，显示相对秒。 */
export type ReplaySlice={index:number,slice:Record<string,any>};
export function compatibleReplayFrames(items:ReplaySlice[],selected:Record<string,any>|undefined){
 if(!selected)return [];
 const keys=['frequency_hz','bandwidth_hz','polarization','detector','height_datum','height_m','layer_z_m','calibration_basis'];
 return items.filter(item=>keys.every(key=>item.slice[key]===selected[key]))
  .sort((first,second)=>BigInt(first.slice.time_ns)<BigInt(second.slice.time_ns)?-1:BigInt(first.slice.time_ns)>BigInt(second.slice.time_ns)?1:0);
}
/** 时钟到冻结帧的映射；超过原工程时窗步长的空档明确标记，不插值。 */
export function replaySelection(frames:ReplaySlice[],timeNs:bigint,cadenceSeconds:number){
 let position=0;
 while(position+1<frames.length&&BigInt(frames[position+1].slice.time_ns)<=timeNs)position++;
 const current=frames[position],next=frames[position+1];
 const cadence=BigInt(Math.round(cadenceSeconds*1e9));
 const gap=!!next&&cadence>0n&&BigInt(next.slice.time_ns)-BigInt(current.slice.time_ns)>cadence&&timeNs>=BigInt(current.slice.time_ns)+cadence;
 return {current,next,gap};
}
/** 以完整卫星底板/高度框的投影范围取景，预留像素分层间距，避免边缘被裁。 */
export function fitFieldViewport(points:{x:number,y:number}[],width:number,height:number,padding:number[],gap:number){
 const [left,top,right,bottom]=padding;
 const minX=Math.min(...points.map(point=>point.x)),maxX=Math.max(...points.map(point=>point.x));
 const minY=Math.min(...points.map(point=>point.y)),maxY=Math.max(...points.map(point=>point.y));
 const scale=Math.max(.001,Math.min(Math.max(1,width-left-right)/(maxX-minX||1),Math.max(1,height-top-bottom-gap)/(maxY-minY||1)));
 return {scale,offsetX:left+(width-left-right)/2-(minX+maxX)/2*scale,offsetY:top+(height-top-bottom)/2-(minY+maxY)/2*scale};
}
