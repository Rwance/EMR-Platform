/** 场强显示契约。仅整理已发布值、高度依据和同条件切片，不估计物理量。 */
import type {Row} from '../services/http';
import {timestamp} from '../services/http';
import {gridIndexAt} from './fieldDisplay';
export type PlaneGridGeometry={x_min_m:number,y_min_m:number,grid_size_m:number,shape:number[]};
/** 概览保留米制等比例；非方形网格留边，不拉伸成正方形。 */
export function overviewGridFrame(grid:PlaneGridGeometry,extent:number,margin:number){
 const widthM=grid.shape[1]*grid.grid_size_m,heightM=grid.shape[0]*grid.grid_size_m;
 const scale=(extent-margin*2)/Math.max(widthM,heightM);
 return {left:(extent-widthM*scale)/2,top:(extent-heightM*scale)/2,width:widthM*scale,height:heightM*scale,scale};
}
/** grid[j,i]北向与SVG下向相反，输入原米坐标，输出概览像素。 */
export function overviewPixelForPosition(position:number[],grid:PlaneGridGeometry,extent:number,margin:number){
 const frame=overviewGridFrame(grid,extent,margin);
 return [frame.left+(position[0]-grid.x_min_m)*frame.scale,frame.top+frame.height-(position[1]-grid.y_min_m)*frame.scale];
}
/** 概览查询只还原原平面坐标；留边、右/北外边界不产生格子，也不补未知空间高度。 */
export function overviewPositionAtPixel(pixel:number[],grid:PlaneGridGeometry,extent:number,margin:number):number[]|null{
 const frame=overviewGridFrame(grid,extent,margin);
 const position=[grid.x_min_m+(pixel[0]-frame.left)/frame.scale,grid.y_min_m+(frame.top+frame.height-pixel[1])/frame.scale];
 return gridIndexAt(position[0],position[1],grid)?position:null;
}
export const FIELD_STATES:Record<number,string>={0:'无有效值',1:'测量位置后验',2:'测量支撑估计',3:'模型外推'};
export const PROVISIONAL_RECEIVER_HEIGHT_M=12;

/** 先按原始观测证据去重，再编号；同一测量参与多个高度层时仍只有一个接收点。 */
export function fieldMeasurementPoints(layers:Row[],records:Row[]):Row[]{
 const observations=new Map<string,Row>();
 for(const record of records)for(const identifier of [record.record_id,record.observation_id]){
  if(identifier&&!observations.has(identifier))observations.set(identifier,record);
 }
 const uniquePoints=new Map<string,Row>();
 for(const layer of layers){
  const geometry=layer.geometry;
  for(const [index,position] of (geometry.measurement_positions_m||[]).entries()){
   const identifiers:string[]=(geometry.support_observation_ids?.[index]||[]).flat();
   const key=identifiers.length?JSON.stringify([...identifiers].sort()):JSON.stringify([geometry.slice_id,index]);
   if(uniquePoints.has(key))continue;
   const original=identifiers.map(identifier=>observations.get(identifier)).find(Boolean);
   uniquePoints.set(key,{...original,record_id:original?.record_id||identifiers[0]||key,
    display_key:key,observation_ids:identifiers,position_m:position,
    field_dbv_per_m:geometry.measurement_values_dbv_per_m[index],field_context:geometry,
    point_label:'实测接收点 / 接收链换算'});
  }
 }
 return [...uniquePoints.values()].map((point,index)=>({...point,short_label:'R'+(index+1)}));
}
/** 用户暂定高度只用于显示，保留真实高度优先，绝不回写原始ENU或校准。 */
export function presentationUp(point:Row,groundUp:number,provisionalHeightM=PROVISIONAL_RECEIVER_HEIGHT_M):number{
 return spatialUp(point)??groundUp+provisionalHeightM;
}
/** 分层对照采用明确标记的断轴间距；等比例模式不加入像素间隔。 */
export function layerSeparationOffset(up:number,groundUp:number,gapPx:number,separated:boolean):number{
 if(!separated)return 0;
 return up>groundUp? -gapPx/2:gapPx/2;
}
export function fieldPointRows(point:Row):[string,string][]{
 const context=point.field_context||{};
 const number=(value:unknown,unit:string)=>typeof value==='number'&&Number.isFinite(value)?value.toFixed(3)+' '+unit:'未知';
 const position=point.position_enu_m;
 const calibration=point.calibration_evidence||{};
 return [
  ['设备',String(point.station_id||'未知')],
  ['观测时刻',point.time_ns?timestamp(point.time_ns):'未知'],
  ['频率 / 带宽',number(point.frequency_hz/1e6,'MHz')+' / '+number(point.bandwidth_hz/1e3,'kHz')],
  ['接收位置 ENU',Array.isArray(position)?position.map((value:unknown)=>number(value,'m')).join('，'):'未知'],
  ['空间高度 U',number(position?.[2],'m')+(position?.[2]==null?'（在参考面投影）':'（ENU）')],
  [point.display_height_basis==='user_provisional'?'原计算天线离地高度':'天线离地高度',number(point.antenna_height_agl_m,'m')+(point.antenna_height_agl_basis==='engineering_assumed'?'（工程假设）':'')],
  ['换算场强',number(point.field_dbv_per_m,'dBV/m')],
  ['原始接收量',number(point.value,point.unit||'单位未知')],
  ['三维显示高度',point.display_height_m==null?'按原坐标显示':number(point.display_height_m,'m')+(point.display_height_basis==='user_provisional'?'（用户暂定，相对底板）':'（已有空间坐标）')],
  ['所在格心估计',point.nearby_grid?number(point.nearby_grid.value_dbv_per_m,'dBV/m'):'切换场强数值图层查看'],
  ['格心与测点差',point.nearby_grid?.value_dbv_per_m!=null&&point.field_dbv_per_m!=null?number(point.nearby_grid.value_dbv_per_m-point.field_dbv_per_m,'dB')+'（位置不同，非独立验证误差）':'无有效格心值'],
  ['校准依据',point.calibration_basis==='engineering_assumed'?'工程假设，非实测校准':String(point.calibration_basis||'未知')],
  ['天线因子 AF',number(calibration.antenna_factor_db_per_m,'dB/m')],
  ['线损 / 增益',number(calibration.cable_loss_db,'dB')+' / '+number(calibration.receiver_gain_db,'dB')],
  ['极化 / 检波',String(point.polarization||'未知')+' / '+String(point.detector||'未知')],
  ['切片时刻',context.time_ns?timestamp(context.time_ns):'未知'],
  ['观测时偏',point.time_ns&&context.time_ns?(Number(BigInt(point.time_ns)-BigInt(context.time_ns))/1e9).toFixed(3)+' s':'未知'],
  ['接收经纬度',point.longitude_deg!=null&&point.latitude_deg!=null?String(point.longitude_deg)+'°E, '+String(point.latitude_deg)+'°N':'未知'],
  ['同位置证据数',String(point.observation_ids?.length||1)],
  ['质量位',String(point.quality??'未知')],
  ['来源',String(point.source_file_id||point.asset_id||'见逐条来源证据')],
 ];
}
export function sameFieldFrame(first:Row,second:Row):boolean {
 const fields=['time_ns','frequency_hz','bandwidth_hz','polarization','detector','calibration_basis','height_reference'];
 return fields.every(field=>first[field]===second[field])&&(first.layer_z_m!=null&&second.layer_z_m!=null||first.slice_id===second.slice_id);
}
export function spatialUp(point:Row):number|null {
 const value=point.position_enu_m?.[2];
 return typeof value==='number'&&Number.isFinite(value)?value:null;
}
/** 查阅已发布网格，不将格心估计当成测点实测，也不填补无值网格。 */
export function nearbyPublishedGrid(position:number[],raster:Row|undefined|null){
 if(!raster||raster.unit!=='dBV/m')return null;
 const geometry=raster.geometry;
 const column=Math.floor((position[0]-geometry.x_min_m)/geometry.grid_size_m),row=Math.floor((position[1]-geometry.y_min_m)/geometry.grid_size_m);
 if(column<0||row<0||column>=geometry.shape[1]||row>=geometry.shape[0])return null;
 return {grid_i:column,grid_j:row,value_dbv_per_m:raster.values[Math.floor(row/raster.stride)]?.[Math.floor(column/raster.stride)]??null};
}
export function projectSpace(position:number[],center:number[],yaw:number,pitch:number){
 const east=position[0]-center[0],north=position[1]-center[1],up=position[2]-center[2];
 const horizontal=Math.cos(yaw)*east-Math.sin(yaw)*north;
 const rotatedNorth=Math.sin(yaw)*east+Math.cos(yaw)*north;
 return {x:horizontal,y:Math.sin(pitch)*rotatedNorth-Math.cos(pitch)*up,depth:Math.cos(pitch)*rotatedNorth+Math.sin(pitch)*up};
}
/** 正交相机在给定真实高度平面反投影，用于查询原网格，不插补缺失高度层。 */
export function unprojectPlane(screen:number[],up:number,center:number[],yaw:number,pitch:number):number[]{
 const rotatedNorth=(screen[1]+Math.cos(pitch)*(up-center[2]))/Math.sin(pitch);
 return [center[0]+Math.cos(yaw)*screen[0]+Math.sin(yaw)*rotatedNorth,center[1]-Math.sin(yaw)*screen[0]+Math.cos(yaw)*rotatedNorth,up];
}
