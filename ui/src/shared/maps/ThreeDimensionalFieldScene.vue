<script setup lang="ts">
/** 三维空间中的已发布高度切片与接收点。CPU Canvas正交投影；不沿竖向复制二维场或以场强充当高度。 */
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue';
import type {Row} from '../services/http';
import type {MapFieldRaster} from './GeographicScene.vue';
import {localToGeographic,type Origin} from './geographicDisplay';
import {projectSpace,unprojectPlane,spatialUp,FIELD_STATES,presentationUp,layerSeparationOffset,PROVISIONAL_RECEIVER_HEIGHT_M} from './fieldScene';
import {paletteColor,gridIndexAt,extrapolationPattern} from './fieldDisplay';
import {placePointCards} from '../lib/resultNavigation';
import FieldPointFacts from './FieldPointFacts.vue';
import FieldPlaneOverview from './FieldPlaneOverview.vue';
import {fitFieldViewport} from './fieldReplay';
const props=defineProps<{layers:MapFieldRaster[],points:Row[],selected:Row|null,origin:Origin|null,vertical:Row|null,measurements:boolean}>();
const emit=defineEmits<{select:[record:Row],query:[value:{position:number[],sliceIndex:number}]}>();
const host=ref<HTMLElement|null>(null),canvas=ref<HTMLCanvasElement|null>(null),configuration=ref<Row|null>(null);
const selectedPoint=ref<Row|null>(null),hoverText=ref('拖动旋转 · 滚轮缩放 · Shift拖动平移 · 点击测点或场强网格');
const groundEnabled=ref(true),planesEnabled=ref(true),opacity=ref(1),groundStatus=ref('加载地理底板'),verticalScale=ref(1);
const layout=ref('separated');
const showPointCards=ref(true),showOverview=ref(true),showExtrapolation=ref(true);
const showGroundProjections=ref(false);
const weakGeometry=computed(()=>props.layers.length>0&&props.layers.every(layer=>
    (layer.geometry as Row).measurement_positions_m?.length<3||!(layer.geometry as Row).measurement_supported_fraction));
let previousSliceId='';
watch(()=>props.layers,()=>{
 const sliceId=String((props.layers[0]?.geometry as Row|undefined)?.slice_id||'');
 if(sliceId!==previousSliceId){
  previousSliceId=sliceId;
  if(weakGeometry.value){planesEnabled.value=false;showOverview.value=false;}
 }
},{immediate:true});
const pointCards=ref<Row[]>([]);
let materialCache=new WeakMap<HTMLCanvasElement,HTMLCanvasElement>();
const yaw=ref(-.35),pitch=ref(.65),zoom=ref(1),pan=ref([0,0]);
let observer:ResizeObserver|undefined,frame=0,destroyed=false,groundGeneration=0,drag:{x:number,y:number,startX:number,startY:number,shift:boolean}|null=null;
let ground:HTMLCanvasElement|null=null,groundBounds:number[]|null=null,groundMesh:{source:number[],position:number[]}[][]=[];
let groundKey='';
const groundLoaded=ref(0),groundTotal=ref(0),groundFallback=ref(0);
const groundScreenBounds=ref<number[]>([]);
const tileCache=new Map<string,Promise<HTMLImageElement|null>>();
let screenPoints:{record:Row,x:number,y:number,depth:number}[]=[];
let camera={center:[0,0,0],scale:1,width:1,height:1,offsetX:0,offsetY:0};
const first=computed(()=>props.layers[0]);
const hasVisibleValues=computed(()=>first.value?.values.some(row=>row.some(value=>value!==null&&Number.isFinite(value)))??false);
const referenceUp=computed(()=>props.vertical?.region_z_min_m??0);
const maximumUp=computed(()=>referenceUp.value+(configuration.value?.field_scene_3d?.reference_vertical_extent_m??200));
const selectedLayer=computed(()=>props.layers.find(layer=>layer.geometry.slice_id===first.value?.geometry.slice_id)||first.value);
const knownHeightLayers=computed(()=>props.layers.filter(layer=>Number.isFinite(layer.geometry.layer_z_m)).length);
const provisionalHeight=computed(()=>configuration.value?.field_scene_3d?.provisional_receiver_height_m??PROVISIONAL_RECEIVER_HEIGHT_M);
const separationGap=computed(()=>configuration.value?.field_scene_3d?.layer_separation_px??88);
const overviewRaster=computed(()=>first.value?{...first.value,image:displayMaterial(first.value)}:null);
const legendTicks=computed(()=>first.value?Array.from({length:5},(_,index)=>first.value!.limits[0]+index*(first.value!.limits[1]-first.value!.limits[0])/4):[]);
const altitudeNote=computed(()=>knownHeightLayers.value?`${knownHeightLayers.value}个已声明高度层 · 不填层间空白`:`R1 / R2 / R3 与场强层：暂定底板上方 ${provisionalHeight.value} m · 原场强数值未按新高度重算`);
function layerUp(layer:MapFieldRaster){return Number.isFinite(layer.geometry.layer_z_m)?Number(layer.geometry.layer_z_m):referenceUp.value+provisionalHeight.value;}
function displayRecord(record:Row){return {...record,display_height_m:presentationUp(record,referenceUp.value,provisionalHeight.value)-referenceUp.value,display_height_basis:spatialUp(record)==null?'user_provisional':'provided'};}
function separationOffset(up:number){return layerSeparationOffset(up,referenceUp.value,separationGap.value,layout.value==='separated');}
/** 纹理是外推状态标注，不改网格颜色值或掩码，缓存避免拖动时重复逐像素计算。 */
function displayMaterial(layer:MapFieldRaster){
 if(!showExtrapolation.value||layer.unit!=='dBV/m'||!layer.stateValues)return layer.image;
 const cached=materialCache.get(layer.image);if(cached)return cached;
 const image=document.createElement('canvas');image.width=layer.image.width;image.height=layer.image.height;
 const pattern=document.createElement('canvas');pattern.width=image.width;pattern.height=image.height;
 const settings=configuration.value?.field_scene_3d;
 const pixels=extrapolationPattern(layer.stateValues,image.width,image.height,settings?.extrapolation_spacing_px??28,settings?.extrapolation_line_width_px??1,settings?.extrapolation_alpha??.18);
 const patternContext=pattern.getContext('2d')!;patternContext.putImageData(new ImageData(pixels,image.width,image.height),0,0);
 patternContext.globalCompositeOperation='destination-in';patternContext.drawImage(layer.image,0,0);
 const context=image.getContext('2d')!;context.drawImage(layer.image,0,0);context.drawImage(pattern,0,0);
 materialCache.set(layer.image,image);return image;
}
function selectMeasurement(record:Row){selectedPoint.value=displayRecord(record);emit('select',record);schedule();}
function overviewQuery(position:number[]){if(first.value)emit('query',{position,sliceIndex:first.value.geometry.display_slice_index});}
function setView(preset:'oblique'|'overhead'){yaw.value=preset==='overhead'?0:-.35;pitch.value=preset==='overhead'?1.45:.65;pan.value=[0,0];zoom.value=1;schedule();}
function updatePointCards(width:number,height:number){
 if(!showPointCards.value||!props.measurements){pointCards.value=[];return;}
 const settings=configuration.value?.field_scene_3d,top=settings?.callout_top_inset_px??145,left=16;
 const availableWidth=Math.max(200,width-(settings?.callout_right_inset_px??240));
 const availableHeight=Math.max(90,height-top-(settings?.callout_bottom_inset_px??100));
 const visible=screenPoints.filter(point=>point.x>=0&&point.x<=width&&point.y>=top&&point.y<=height-35).slice(0,configuration.value?.maximum_pinned_cards??3);
 const positions=placePointCards(visible.map(point=>({x:point.x-left,y:point.y-top})),availableWidth,availableHeight,settings?.callout_height_px??80,settings?.callout_width_px??176);
 pointCards.value=visible.map((point,index)=>({...positions[index],left:positions[index].left+left,top:positions[index].top+top,anchor:point,record:point.record}));
}
const domain=computed(()=>{
 const geometries=props.layers.map(layer=>layer.geometry);
 if(geometries.length)return [Math.min(...geometries.map(g=>g.x_min_m)),Math.min(...geometries.map(g=>g.y_min_m)),Math.max(...geometries.map(g=>g.x_min_m+g.shape[1]*g.grid_size_m)),Math.max(...geometries.map(g=>g.y_min_m+g.shape[0]*g.grid_size_m))];
 const positions=props.points.map(point=>point.position_enu_m||point.position_m).filter(position=>position?.slice(0,2).every(Number.isFinite));
 return positions.length?[Math.min(...positions.map(position=>position[0]))-50,Math.min(...positions.map(position=>position[1]))-50,Math.max(...positions.map(position=>position[0]))+50,Math.max(...positions.map(position=>position[1]))+50]:[-500,-500,500,500];
});
function project(position:number[]){
 const shifted=[position[0],position[1],camera.center[2]+(position[2]-camera.center[2])*verticalScale.value];
 const point=projectSpace(shifted,camera.center,yaw.value,pitch.value);
 return {x:camera.offsetX+pan.value[0]+point.x*camera.scale,y:camera.offsetY+pan.value[1]+point.y*camera.scale+separationOffset(position[2]),depth:point.depth};
}
function schedule(){if(!frame&&!destroyed)frame=requestAnimationFrame(()=>{frame=0;draw();});}
function line(context:CanvasRenderingContext2D,positions:number[][],color:string,dashed=false){
 context.beginPath();positions.forEach((position,index)=>{const point=project(position);if(index)context.lineTo(point.x,point.y);else context.moveTo(point.x,point.y);});context.strokeStyle=color;context.setLineDash(dashed?[5,4]:[]);context.stroke();context.setLineDash([]);
}
function texture(context:CanvasRenderingContext2D,image:HTMLCanvasElement,vertices:{source:number[],position:number[]}[]){
 const points=vertices.map(vertex=>({...vertex,screen:project(vertex.position)}));
 const [a,b,c]=points,denominator=a.source[0]*(b.source[1]-c.source[1])+b.source[0]*(c.source[1]-a.source[1])+c.source[0]*(a.source[1]-b.source[1]);
 if(!denominator)return;
 const coefficients=(values:number[])=>[(values[0]*(b.source[1]-c.source[1])+values[1]*(c.source[1]-a.source[1])+values[2]*(a.source[1]-b.source[1]))/denominator,(values[0]*(c.source[0]-b.source[0])+values[1]*(a.source[0]-c.source[0])+values[2]*(b.source[0]-a.source[0]))/denominator,(values[0]*(b.source[0]*c.source[1]-c.source[0]*b.source[1])+values[1]*(c.source[0]*a.source[1]-a.source[0]*c.source[1])+values[2]*(a.source[0]*b.source[1]-b.source[0]*a.source[1]))/denominator];
 const horizontal=coefficients(points.map(point=>point.screen.x)),vertical=coefficients(points.map(point=>point.screen.y));
 const center={x:points.reduce((sum,point)=>sum+point.screen.x,0)/3,y:points.reduce((sum,point)=>sum+point.screen.y,0)/3};const overlap=configuration.value?.mesh_seam_overlap_px??.75;
 const clipping=points.map(point=>{const dx=point.screen.x-center.x,dy=point.screen.y-center.y,distance=Math.hypot(dx,dy)||1;return {x:point.screen.x+dx/distance*overlap,y:point.screen.y+dy/distance*overlap};});
 context.save();context.beginPath();clipping.forEach((point,index)=>index?context.lineTo(point.x,point.y):context.moveTo(point.x,point.y));context.closePath();context.clip();context.transform(horizontal[0],vertical[0],horizontal[1],vertical[1],horizontal[2],vertical[2]);context.drawImage(image,0,0);context.restore();
}
function label(context:CanvasRenderingContext2D,position:number[],text:string,color='#a9cadd'){
 const point=project(position);context.save();context.lineWidth=3;context.strokeStyle='#082032';context.strokeText(text,point.x+6,point.y-6);context.fillStyle=color;context.fillText(text,point.x+6,point.y-6);context.restore();
}
function draw(){
 if(!canvas.value||!host.value)return;
 const width=host.value.clientWidth,height=host.value.clientHeight,dpr=Math.min(devicePixelRatio||1,2);
 if(width<1||height<1)return;
 canvas.value.width=Math.round(width*dpr);canvas.value.height=Math.round(height*dpr);
 const context=canvas.value.getContext('2d')!;context.setTransform(dpr,0,0,dpr,0,0);context.clearRect(0,0,width,height);context.font='13px Microsoft YaHei';
 const [west,south,east,north]=domain.value,low=referenceUp.value,high=Math.max(maximumUp.value,...props.layers.map(layer=>layer.geometry.layer_z_m??low));
 const center=[(west+east)/2,(south+north)/2,(low+high)/2],margin=configuration.value?.field_scene_3d?.ground_context_margin_ratio??.35;
 const fitted=[];
 for(const x of [west-(east-west)*margin,east+(east-west)*margin])for(const y of [south-(north-south)*margin,north+(north-south)*margin])for(const z of [low,high])fitted.push(projectSpace([x,y,center[2]+(z-center[2])*verticalScale.value],center,yaw.value,pitch.value));
 const viewport=fitFieldViewport(fitted,width,height,configuration.value?.field_scene_3d?.viewport_padding_px??[24,110,230,55],layout.value==='separated'?separationGap.value:0);
 camera={width,height,center,...viewport,scale:viewport.scale*zoom.value};
 const groundCorners=[[west-(east-west)*margin,south-(north-south)*margin,low],[east+(east-west)*margin,south-(north-south)*margin,low],[east+(east-west)*margin,north+(north-south)*margin,low],[west-(east-west)*margin,north+(north-south)*margin,low]].map(project);
 groundScreenBounds.value=[Math.min(...groundCorners.map(p=>p.x)),Math.min(...groundCorners.map(p=>p.y)),Math.max(...groundCorners.map(p=>p.x)),Math.max(...groundCorners.map(p=>p.y))];
 const bottom=[[west,south,low],[east,south,low],[east,north,low],[west,north,low]];
 if(ground&&groundEnabled.value&&groundBounds?.every((value,index)=>value===domain.value[index])){context.globalAlpha=configuration.value?.field_scene_3d?.ground_opacity??.95;context.filter='saturate(.8) brightness(1)';for(const triangle of groundMesh)texture(context,ground,triangle);context.filter='none';context.globalAlpha=1;}
 for(let fraction=0;fraction<=1;fraction+=.25){line(context,[[west+(east-west)*fraction,south,low],[west+(east-west)*fraction,north,low]],'#3b5c7266');line(context,[[west,south+(north-south)*fraction,low],[east,south+(north-south)*fraction,low]],'#3b5c7266');}
 line(context,[...bottom,bottom[0]],'#6f9ab7');
 const ordered=[...props.layers].sort((first,second)=>layerUp(first)-layerUp(second));
 if(planesEnabled.value)for(const layer of ordered){
  const geometry=layer.geometry,z=layerUp(layer);
  const corners=[[geometry.x_min_m,geometry.y_min_m+geometry.shape[0]*geometry.grid_size_m,z],[geometry.x_min_m+geometry.shape[1]*geometry.grid_size_m,geometry.y_min_m+geometry.shape[0]*geometry.grid_size_m,z],[geometry.x_min_m,geometry.y_min_m,z],[geometry.x_min_m+geometry.shape[1]*geometry.grid_size_m,geometry.y_min_m,z]];
  const source=[[0,0],[layer.image.width,0],[0,layer.image.height],[layer.image.width,layer.image.height]];
  const material=displayMaterial(layer);
  context.globalAlpha=opacity.value;texture(context,material,[0,1,3].map(index=>({source:source[index],position:corners[index]})));texture(context,material,[0,3,2].map(index=>({source:source[index],position:corners[index]})));context.globalAlpha=1;
  context.lineWidth=.8;
  for(const contour of layer.lines)line(context,contour.coords.map(position=>[position[0],position[1],z]),'#eef9ffc9');
  context.lineWidth=1.5;
  for(const boundary of layer.supportBoundary||[])line(context,boundary.coords.map(position=>[position[0],position[1],z]),'#79efc5');
  context.lineWidth=1.5;line(context,[corners[0],corners[1],corners[3],corners[2],corners[0]],'#9deaf1',geometry.layer_z_m==null);context.lineWidth=1;
  label(context,corners[1],geometry.layer_z_m==null?`场强层 · ${provisionalHeight.value} m（暂定）`:`场强层 · U=${z} m`);
 }
 for(const position of bottom){line(context,[position,[position[0],position[1],high]],'#6f9ab788',true);}
 line(context,[[west,south,high],[east,south,high],[east,north,high],[west,north,high],[west,south,high]],'#6f9ab766',true);
 const upperTick=project([west,south,high]),middleTick=project([west,south,(low+high)/2]);
 for(const fraction of Math.abs(upperTick.y-middleTick.y)>=18?[0,.5,1]:[0,1])label(context,[west,south,low+(high-low)*fraction],`U ${(low+(high-low)*fraction).toFixed(0)} m`);
 label(context,[east,south,low],`东 E ${east.toFixed(0)} m`);label(context,[west,north,low],`北 N ${north.toFixed(0)} m`);
 label(context,[west+(east-west)*.4,north+(north-south)*.18,low],'卫星底板 · 0 m','#b0cbd8');
 if(layout.value==='separated'){
  const anchor=project([west,south,low]),upper=project([west,south,low+provisionalHeight.value]);
  const middle={x:(anchor.x+upper.x)/2,y:(anchor.y+upper.y)/2};
  context.strokeStyle='#d6be89';context.lineWidth=2;context.beginPath();context.moveTo(middle.x-7,middle.y+5);context.lineTo(middle.x+2,middle.y-1);context.moveTo(middle.x-1,middle.y+5);context.lineTo(middle.x+8,middle.y-1);context.stroke();context.lineWidth=1;
  context.fillStyle='#cfba91';context.fillText('显示间距',middle.x+13,middle.y+3);
 }
 screenPoints=[];
 if(props.measurements)for(const record of props.points){
  const position=record.position_enu_m||record.position_m;if(!position?.slice(0,2).every(Number.isFinite))continue;
  const actualUp=spatialUp(record),z=presentationUp(record,low,provisionalHeight.value),location=project([position[0],position[1],z]);screenPoints.push({record:displayRecord(record),...location});
  const color=record.field_dbv_per_m!=null&&first.value?.unit==='dBV/m'?'rgb('+paletteColor(record.field_dbv_per_m,first.value.measurementLimits||first.value.limits,first.value.palette).join(',')+')':'#52dfed';
  context.beginPath();context.arc(location.x,location.y,selectedPoint.value?.record_id===record.record_id?9:6,0,Math.PI*2);context.fillStyle=color;context.fill();context.strokeStyle='#eafaff';context.setLineDash(actualUp==null?[3,2]:[]);context.stroke();context.setLineDash([]);
  if(showGroundProjections.value){
   line(context,[[position[0],position[1],low],[position[0],position[1],z]],'#88c9d7aa',true);
   const footprint=project([position[0],position[1],low]);context.beginPath();context.arc(footprint.x,footprint.y,4,0,Math.PI*2);context.strokeStyle='#bdd6df';context.stroke();
  }
  label(context,[position[0],position[1],z],`${record.short_label||record.station_id||'接收点'}`,'#e1faff');
 }
 updatePointCards(width,height);
}
function onPointerDown(event:PointerEvent){drag={x:event.clientX,y:event.clientY,startX:event.clientX,startY:event.clientY,shift:event.shiftKey};canvas.value?.setPointerCapture(event.pointerId);}
function onPointerMove(event:PointerEvent){
 if(drag){const east=event.clientX-drag.x,north=event.clientY-drag.y;drag.x=event.clientX;drag.y=event.clientY;if(drag.shift)pan.value=[pan.value[0]+east,pan.value[1]+north];else{yaw.value+=east*.006;pitch.value=Math.max(.18,Math.min(1.45,pitch.value+north*.006));}schedule();return;}
 const bounds=canvas.value!.getBoundingClientRect(),x=event.clientX-bounds.left,y=event.clientY-bounds.top;
 const closest=screenPoints.find(point=>Math.hypot(point.x-x,point.y-y)<12);
 hoverText.value=closest?`${closest.record.short_label} · ${closest.record.field_dbv_per_m?.toFixed(3)??'未知'} dBV/m · 显示高 ${closest.record.display_height_m} m${closest.record.display_height_basis==='user_provisional'?'（暂定）':''}`:'拖动旋转 · 滚轮缩放 · Shift拖动平移 · 点击测点或场强网格';
}
function onPointerUp(event:PointerEvent){
 const clicked=drag&&Math.hypot(event.clientX-drag.startX,event.clientY-drag.startY)<5;drag=null;
 if(!clicked)return;
 const bounds=canvas.value!.getBoundingClientRect(),screen=[event.clientX-bounds.left,event.clientY-bounds.top];
 const point=screenPoints.filter(point=>Math.hypot(point.x-screen[0],point.y-screen[1])<14).sort((a,b)=>b.depth-a.depth)[0];
 if(point){selectedPoint.value=point.record;emit('select',point.record);schedule();return;}
 if(!planesEnabled.value)return;
 for(const layer of [...props.layers].sort((a,b)=>layerUp(b)-layerUp(a))){
  const z=layerUp(layer),displayUp=camera.center[2]+(z-camera.center[2])*verticalScale.value;
  const position=unprojectPlane([(screen[0]-camera.offsetX-pan.value[0])/camera.scale,(screen[1]-camera.offsetY-pan.value[1]-separationOffset(z))/camera.scale],displayUp,camera.center,yaw.value,pitch.value);
  position[2]=z;
  if(gridIndexAt(position[0],position[1],layer.geometry as any)){emit('query',{position,sliceIndex:layer.geometry.display_slice_index});return;}
 }
}
function resetView(){yaw.value=-.35;pitch.value=.65;zoom.value=1;pan.value=[0,0];verticalScale.value=1;layout.value='separated';schedule();}
function mercatorPixel(longitude:number,latitude:number,zoomLevel:number){const size=256*2**zoomLevel;return [(longitude+180)/360*size,(1-Math.asinh(Math.tan(latitude*Math.PI/180))/Math.PI)/2*size];}
function tileImage(url:string):Promise<HTMLImageElement|null>{
 const cached=tileCache.get(url);if(cached)return cached;
 const result=new Promise<HTMLImageElement|null>(resolve=>{
  const image=new Image();image.crossOrigin='anonymous';
  const finish=(value:HTMLImageElement|null)=>{clearTimeout(deadline);image.onload=null;image.onerror=null;if(!value){tileCache.delete(url);image.src='';}resolve(value);};
  const deadline=setTimeout(()=>finish(null),configuration.value?.field_scene_3d?.load_timeout_ms??15000);
  image.onload=()=>finish(image);image.onerror=()=>finish(null);image.src=url;
 });
 tileCache.set(url,result);if(tileCache.size>64)tileCache.delete(tileCache.keys().next().value!);return result;
}
function retryGround(){groundKey='';void loadGround();}
async function loadGround(){
 if(!props.origin||!configuration.value){groundStatus.value='本地坐标底板（无地理配准）';schedule();return;}
 const configurationValue=configuration.value,provider=configurationValue.satellite,zoomLevel=provider.maximum_native_zoom;
 const key=JSON.stringify([props.origin,domain.value,referenceUp.value,provider]);if(key===groundKey)return;
 groundKey=key;const generation=++groundGeneration;ground=null;groundMesh=[];groundLoaded.value=0;groundTotal.value=0;groundStatus.value='正在加载卫星底板';
 const originalBounds=[...domain.value],margin=configurationValue.field_scene_3d?.ground_context_margin_ratio??.35;
 const bounds=[originalBounds[0]-(originalBounds[2]-originalBounds[0])*margin,originalBounds[1]-(originalBounds[3]-originalBounds[1])*margin,originalBounds[2]+(originalBounds[2]-originalBounds[0])*margin,originalBounds[3]+(originalBounds[3]-originalBounds[1])*margin];
 const [west,south,east,north]=bounds;
 const geographic=(eastM:number,northM:number)=>localToGeographic([eastM,northM,referenceUp.value],props.origin!,configurationValue.wgs84,referenceUp.value);
 const pixel=(eastM:number,northM:number)=>{const location=geographic(eastM,northM);return mercatorPixel(location.longitude_deg,location.latitude_deg,zoomLevel);};
 const corners=[[west,south],[west,north],[east,south],[east,north]].map(position=>pixel(...position as [number,number]));
 const minimumX=Math.floor(Math.min(...corners.map(position=>position[0]))/256),maximumX=Math.floor(Math.max(...corners.map(position=>position[0]))/256);
 const minimumY=Math.floor(Math.min(...corners.map(position=>position[1]))/256),maximumY=Math.floor(Math.max(...corners.map(position=>position[1]))/256);
 if((maximumX-minimumX+1)*(maximumY-minimumY+1)>(configurationValue.field_scene_3d?.maximum_ground_tiles??16)){groundStatus.value='区域过大，保留本地坐标底板';schedule();return;}
 const image=document.createElement('canvas');image.width=(maximumX-minimumX+1)*256;image.height=(maximumY-minimumY+1)*256;
 const total=(maximumX-minimumX+1)*(maximumY-minimumY+1),context=image.getContext('2d')!;let loaded=0,fallback=0;
 context.fillStyle='#263b49';context.fillRect(0,0,image.width,image.height);
 const url=(z:number,x:number,y:number)=>provider.url.replace('{z}',String(z)).replace('{x}',String(x)).replace('{y}',String(y));
 await Promise.all(Array.from({length:total},async(_,index)=>{
  const column=index%(maximumX-minimumX+1),row=Math.floor(index/(maximumX-minimumX+1)),x=minimumX+column,y=minimumY+row;
  const tile=await tileImage(url(zoomLevel,x,y));
  if(tile){context.drawImage(tile,column*256,row*256);loaded++;return;}
  const parent=zoomLevel>0?await tileImage(url(zoomLevel-1,Math.floor(x/2),Math.floor(y/2))):null;
  if(parent){context.drawImage(parent,(x%2)*128,(y%2)*128,128,128,column*256,row*256,256,256);loaded++;fallback++;return;}
  context.strokeStyle='#7792a6';context.strokeRect(column*256,row*256,256,256);context.fillStyle='#b5c8d3';context.font='16px Microsoft YaHei';context.fillText('底图缺失',column*256+85,row*256+128);
 }));
 if(destroyed||generation!==groundGeneration)return;
 const mesh:{source:number[],position:number[]}[][]=[];
 const divisions=configurationValue.field_scene_3d?.ground_mesh_divisions??8;
 for(let row=0;row<divisions;row++)for(let column=0;column<divisions;column++){
  const positions=[[column,row],[column+1,row],[column,row+1],[column+1,row+1]].map(([i,j])=>[west+(east-west)*i/divisions,south+(north-south)*j/divisions,referenceUp.value]);
  const vertices=positions.map(position=>{const value=pixel(position[0],position[1]);return {position,source:[value[0]-minimumX*256,value[1]-minimumY*256]};});
  mesh.push([vertices[0],vertices[1],vertices[3]],[vertices[0],vertices[3],vertices[2]]);
 }
 ground=image;groundMesh=mesh;groundBounds=originalBounds;groundLoaded.value=loaded;groundTotal.value=total;groundFallback.value=fallback;
 groundStatus.value=`卫星底图 ${loaded}/${total}${fallback?' · '+fallback+'块采用较低分辨率':''}${loaded<total?' · 灰格为缺失区域':''}`;schedule();
}
watch(()=>props.layers,()=>{schedule();void loadGround();});
watch(configuration,()=>{materialCache=new WeakMap();schedule();});
watch(()=>props.points,schedule);watch(()=>props.selected,point=>{selectedPoint.value=point;schedule();});
watch([groundEnabled,planesEnabled,opacity,verticalScale,layout,showPointCards,showExtrapolation,showGroundProjections,()=>props.measurements],schedule);
onMounted(async()=>{observer=new ResizeObserver(schedule);observer.observe(host.value!);schedule();try{const response=await fetch('/map-display.json',{cache:'no-store'});if(response.ok)configuration.value=await response.json();}catch{groundStatus.value='底图配置不可用，本地坐标继续显示';}await loadGround();});
onBeforeUnmount(()=>{destroyed=true;++groundGeneration;observer?.disconnect();if(frame)cancelAnimationFrame(frame);});
defineExpose({resetView});
</script>
<template>
 <div ref="host" class="field-volume-scene" data-testid="field-volume-scene" :data-point-count="points.length" :data-layer-count="layers.length" :data-known-height-layer-count="knownHeightLayers" :data-presentation-height-m="provisionalHeight" :data-layout="layout" :data-extrapolation-pattern="showExtrapolation" :data-contour-count="layers.reduce((count,layer)=>count+layer.lines.length,0)" :data-support-boundary-count="layers.reduce((count,layer)=>count+(layer.supportBoundary?.length||0),0)">
  <canvas ref="canvas" aria-label="三维场强空间场景" @pointerdown="onPointerDown" @pointermove="onPointerMove" @pointerup="onPointerUp" @pointercancel="drag=null" @wheel.prevent="event=>{zoom=Math.max(.3,Math.min(8,zoom*(event.deltaY<0?1.1:1/1.1)));schedule();}"/>
  <div class="volume-toolbar"><label>展示<select aria-label="三维图层布局" v-model="layout"><option value="separated">分层对照</option><option value="physical">等比例空间</option></select></label><label><input type="checkbox" v-model="groundEnabled">地理底板</label><label><input type="checkbox" v-model="planesEnabled">场强层</label><label>透明度<input aria-label="三维场强透明度" type="range" min=".2" max="1" step=".05" v-model.number="opacity"></label><label>高度几何比例<select aria-label="三维竖向显示比例" v-model.number="verticalScale"><option :value="1">1:1</option><option :value="2">放大2倍</option><option :value="5">放大5倍</option></select></label><button @click="resetView">复位三维</button></div>
  <div class="volume-display-switches"><button @click="setView('oblique')">斜视</button><button @click="setView('overhead')">俯视</button><label><input type="checkbox" v-model="showPointCards">测点数值卡</label><label><input type="checkbox" v-model="showExtrapolation">外推纹理</label><label><input type="checkbox" v-model="showOverview">平面概览</label><label title="空心圆仅为接收点在底板上的示意投影，不是新增接收设备"><input type="checkbox" v-model="showGroundProjections">地面投影</label><span v-if="weakGeometry">弱几何：默认仅测点；场强层为模型展示</span></div>
  <svg class="volume-callout-leaders" aria-hidden="true"><path v-for="card in pointCards" :key="card.record.record_id" :d="'M'+card.anchor.x+','+card.anchor.y+'L'+(card.left+card.width/2)+','+(card.top+card.height/2)"/></svg>
  <button v-for="card in pointCards" :key="card.record.record_id" class="volume-measurement-callout" :style="{left:card.left+'px',top:card.top+'px',width:card.width+'px',height:card.height+'px'}" :data-record-id="card.record.record_id" :title="'同一测点的信息卡；设备ID：'+(card.record.station_id||'待查询')" :aria-label="'测点数值卡 '+card.record.short_label" @click="selectMeasurement(card.record)">
   <span><b>{{card.record.short_label}}</b><small>{{card.record.frequency_hz!=null?(card.record.frequency_hz/1e6).toFixed(1)+' MHz':'频率未知'}}</small></span>
   <strong>{{card.record.field_dbv_per_m?.toFixed(2)??'未知'}} <small>dBV/m</small></strong><em>{{card.record.calibration_basis==='engineering_assumed'?'工程换算':'测量换算'}} · {{card.record.value?.toFixed(2)??'未知'}} {{card.record.unit||''}}</em>
  </button>
  <FieldPlaneOverview v-if="showOverview&&overviewRaster&&!selectedPoint" :raster="overviewRaster" :points="points" :measurements="measurements" :height-label="first?.geometry.layer_z_m!=null?'U='+first.geometry.layer_z_m+' m':provisionalHeight+' m（暂定显示）'" @select="selectMeasurement" @query="overviewQuery"/>
  <div class="volume-height-note" :data-ground-screen-bounds="JSON.stringify(groundScreenBounds)" :data-ground-loaded="groundLoaded" :data-ground-total="groundTotal" :data-ground-fallback="groundFallback"><b>区域高度 200 m · {{knownHeightLayers?knownHeightLayers+'个已声明高度层':'测点 / 场强层暂定 '+provisionalHeight+' m'}}</b><span>{{layout==='separated'?'分层对照 · 显示间距不表示真实高度':'等比例空间 · 按几何距离展示'}}{{verticalScale!==1?' · 高度放大'+verticalScale+'倍':''}}</span><span class="volume-ground-status">{{groundStatus}} <button @click="retryGround">重试底图</button></span><details><summary>高度与底图说明</summary><p>{{altitudeNote}}<br>{{groundStatus}}</p></details></div>
  <article v-if="selectedPoint" class="volume-point-card"><header><b>{{selectedPoint.short_label||'接收测点'}}</b><button @click="selectedPoint=null">✕</button></header><strong>{{selectedPoint.field_dbv_per_m?.toFixed(3)??'无有效值'}} dBV/m</strong>
  <FieldPointFacts v-if="selectedPoint.grid_i===undefined" :point="displayRecord(selectedPoint)"/>
  <dl v-else class="volume-grid-facts"><dt>网格编号</dt><dd>{{selectedPoint.grid_i}}, {{selectedPoint.grid_j}}</dd><dt>显示层高</dt><dd>{{selectedLayer?.geometry.layer_z_m!=null?'ENU U='+selectedLayer.geometry.layer_z_m+' m':'底板上方 '+provisionalHeight+' m（暂定；原网格值）'}}</dd><dt>原始查询坐标 / m</dt><dd>{{selectedPoint.query_position_enu_m?.map((value:number|null)=>value==null?'未知':value.toFixed(3)).join(', ')}}</dd><dt>适用状态</dt><dd>{{FIELD_STATES[selectedPoint.field_state]||'见支撑详情'}}</dd><dt>支撑点数</dt><dd>{{selectedPoint.support_count??'见支撑详情'}}</dd><dt>最近距离</dt><dd>{{selectedPoint.nearest_m?.toFixed(2)??'未知'}} m</dd></dl>
  </article>
  <div v-if="first" class="volume-color-key"><b>{{first.unit}}</b><small v-if="first.unit==='dBV/m'">网格与测点共用</small><small v-else-if="first.unit==='dB'&&!hasVisibleValues">无可用标准差</small><template v-if="!first.categorical"><i :style="{background:'linear-gradient(to right,'+first.palette.join(',')+')'}"></i><div class="volume-legend-ticks"><span v-for="tick in legendTicks" :key="tick">{{tick.toFixed(1)}}</span></div><small v-if="showExtrapolation&&first.unit==='dBV/m'">斜纹：模型外推 · 无值区透明</small></template><ul v-else><li v-for="(label,index) in FIELD_STATES" :key="index"><em :style="{background:first.statePalette[Number(index)]}"></em>{{label}}</li></ul></div>
  <div class="volume-help">{{hoverText}}<span v-if="first?.supportBoundary?.length"> · 绿色边界：测量支撑网格</span></div>
  <a v-if="groundEnabled&&configuration?.satellite" class="volume-attribution" :href="configuration.satellite.attribution_url" target="_blank" rel="noopener noreferrer">EOX · Copernicus Sentinel 2016 · CC BY 4.0</a>
 </div>
</template>
