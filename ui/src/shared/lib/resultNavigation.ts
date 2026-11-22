/** 结果浏览的分页、时序与屏幕坐标；不计算占用、场强、定位或评分。 */
export type BrowserRecord=Record<string,any>;
export class ObsoleteResultRequest extends Error {}

/** 完整读取元数据分页；版本过期立即终止，空页不得假装读完。 */
export async function readRecordPages(
 readPage:(offset:number)=>Promise<{rows:BrowserRecord[],total:number}>,
 isCurrent:()=>boolean,
):Promise<BrowserRecord[]>{
 const records:BrowserRecord[]=[];let total=Infinity;
 while(records.length<total){
  const page=await readPage(records.length);
  if(!isCurrent())throw new ObsoleteResultRequest('结果版本已切换');
  total=page.total;
  if(!page.rows.length&&records.length<total)throw Error('记录分页提前结束，请刷新重试');
  records.push(...page.rows);
 }
 return records;
}

/** UTC纳秒仅用BigInt比较，不经JavaScript Number丢失精度。 */
export function compareNanoseconds(left:string,right:string):number{
 return BigInt(left)<BigInt(right)?-1:BigInt(left)>BigInt(right)?1:0;
}
export function boundedPlayback(current:number,delta:number,duration:number):number{
 return Math.max(0,Math.min(duration,current+delta));
}

/** 米制视图按像素宽高扩展边界，使两个轴的米/像素一致。 */
export function metricBounds(positions:number[][],width:number,height:number){
 const valid=positions.filter(position=>position.length>=2&&Number.isFinite(position[0])&&Number.isFinite(position[1]));
 if(!valid.length)return null;
 let eastMinimum=Infinity,eastMaximum=-Infinity,northMinimum=Infinity,northMaximum=-Infinity;
 for(const position of valid){eastMinimum=Math.min(eastMinimum,position[0]);eastMaximum=Math.max(eastMaximum,position[0]);northMinimum=Math.min(northMinimum,position[1]);northMaximum=Math.max(northMaximum,position[1]);}
 const scale=Math.max((eastMaximum-eastMinimum||1)/Math.max(width,1),(northMaximum-northMinimum||1)/Math.max(height,1))*1.15;
 const eastCenter=(eastMaximum+eastMinimum)/2,northCenter=(northMaximum+northMinimum)/2;
 return {eastMinimum:eastCenter-width*scale/2,eastMaximum:eastCenter+width*scale/2,
 northMinimum:northCenter-height*scale/2,northMaximum:northCenter+height*scale/2};
}

/** 卡片位置保持在容器内，并对已固定卡片做有界纵向避让。 */
export function placePointCards(anchors:{x:number,y:number}[],width:number,height:number,cardHeight=148,preferredWidth=250){
 const padding=8,cardWidth=Math.min(preferredWidth,Math.max(160,width-20)),gap=12;
 const placed:{left:number,top:number,width:number,height:number}[]=[];
 return anchors.map(anchor=>{
  const preferred=anchor.x>width*.55?[anchor.x-cardWidth-24,anchor.x+24]:[anchor.x+24,anchor.x-cardWidth-24];
  const candidates:{left:number,top:number,width:number,height:number}[]=[];
  const eastCandidates=[...preferred,padding,width-cardWidth-padding];
  const northCandidates=[anchor.y-cardHeight/2,anchor.y-cardHeight-gap,anchor.y+gap,padding,...placed.map(other=>other.top+other.height+gap)];
  for(const east of eastCandidates)for(const north of northCandidates){
   const left=Math.max(padding,Math.min(width-cardWidth-padding,east));
   const top=Math.max(padding,Math.min(height-cardHeight-padding,north));
   candidates.push({left,top,width:cardWidth,height:cardHeight});
  }
  const overlapArea=(candidate:typeof placed[number])=>placed.reduce((area,other)=>area+
   Math.max(0,Math.min(candidate.left+cardWidth+gap,other.left+other.width+gap)-Math.max(candidate.left,other.left))*
   Math.max(0,Math.min(candidate.top+cardHeight+gap,other.top+other.height+gap)-Math.max(candidate.top,other.top)),0);
  let selected=candidates[0];
  for(const candidate of candidates){if(overlapArea(candidate)<overlapArea(selected))selected=candidate;if(overlapArea(selected)===0)break;}
  placed.push(selected);return selected;
 });
}

/** 将真实观测支持区间之间的空隙明确显示为未观测；不把扫频间隔补为空闲。 */
export function timelineRecords(records:BrowserRecord[],startNs:string,endNs:string):BrowserRecord[]{
 const start=BigInt(startNs),end=BigInt(endNs);let cursor=start;
 const output:BrowserRecord[]=[];
 const sorted=[...records].sort((left,right)=>compareNanoseconds(left.start_ns,right.start_ns));
 for(const record of sorted){
  const lower=BigInt(record.start_ns)>start?BigInt(record.start_ns):start;
  const upper=BigInt(record.end_ns)<end?BigInt(record.end_ns):end;
  if(upper<=lower)continue;
  if(lower>cursor)output.push({state:'UNOBSERVED',start_ns:String(cursor),end_ns:String(lower),display_gap:true});
  output.push({...record,start_ns:String(lower),end_ns:String(upper)});
  if(upper>cursor)cursor=upper;
 }
 if(cursor<end)output.push({state:'UNOBSERVED',start_ns:String(cursor),end_ns:String(end),display_gap:true});
 return output;
}

/** 后端确认状态只影响线型；有source_id但仍是candidate时不自动确认。 */
export function hasConfirmedIdentity(record:BrowserRecord):boolean{
 return ['confirmed','external_confirmed'].includes(record.fix_identity_state);
}
