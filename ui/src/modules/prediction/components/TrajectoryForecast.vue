<script setup lang="ts">
/** 轨迹预测展示：原分段与五个未来时刻分开；连线不是逐秒推理，二维不补高度。 */
import {computed,ref,watch} from 'vue';
import {type Row} from '../../../shared/services/http';
import DomainChart from '../../../shared/components/DomainChart.vue';
import GeographicScene from '../../../shared/maps/GeographicScene.vue';
import {isGeographicOrigin} from '../../../shared/maps/geographicDisplay';
import TrajectoryVolume from './TrajectoryVolume.vue';
import {preciseTime,downloadRows} from '../../../shared/lib/domainTime';
const props=defineProps<{result:Row,minute:number}>();
const emit=defineEmits<{select:[value:Row]}>();
const target=ref(''),view=ref('metric'),search=ref(''),tableExpanded=ref(false),selectedRecord=ref<Row|null>(null),pinned=ref<Row[]>([]);
const maximumPinnedCards=3;
watch(target,()=>{pinned.value=[];});
function selectPoint(value:Row){selectedRecord.value=value;emit('select',value);}
function pinPoint(){if(selectedRecord.value)pinned.value=[selectedRecord.value,...pinned.value.filter(row=>row.record_id!==selectedRecord.value!.record_id)].slice(0,maximumPinnedCards);}
const targets=computed(()=>Array.from(new Set(props.result.predictions.map((row:Row)=>row.track_id))) as string[]);
watch(targets,()=>{if(!targets.value.includes(target.value))target.value=targets.value[0]||'';},{immediate:true});
const history=computed(()=>props.result.history.filter((row:Row)=>row.track_id===target.value));
const future=computed(()=>props.result.predictions.filter((row:Row)=>row.track_id===target.value));
const points=computed(()=>[...history.value.map((row:Row)=>({...row,point_type:'history'})),...future.value.filter((row:Row)=>row.horizon_minutes<=props.minute).map((row:Row)=>({...row,segment_id:row.segment_id+':forecast'}))]);
const selected=computed(()=>future.value.find((row:Row)=>row.horizon_minutes===props.minute));
watch(selected,value=>{if(value)selectPoint(value);},{immediate:true});
const hasHeight=computed(()=>points.value.length&&points.value.every((row:Row)=>row.position_m?.length>=3&&row.position_m[2]!=null));
const option=computed(()=>{
 const positions=points.value.map((row:Row)=>row.position_m);
 const xs=positions.map((position:number[])=>position[0]),ys=positions.map((position:number[])=>position[1]);
 const span=Math.max(Math.max(...xs)-Math.min(...xs),Math.max(...ys)-Math.min(...ys),1);
 const center=[(Math.max(...xs)+Math.min(...xs))/2,(Math.max(...ys)+Math.min(...ys))/2];
 const series:any[]=[];
 for(const segment of new Set(history.value.map((row:Row)=>row.segment_id))){const rows=history.value.filter((row:Row)=>row.segment_id===segment);series.push({name:'历史定位 · '+String(segment).slice(-6),type:'line',showSymbol:true,symbolSize:5,lineStyle:{color:'#52d6e8',type:rows.every((row:Row)=>row.fix_identity_state==='confirmed')?'solid':'dashed'},itemStyle:{color:'#52d6e8'},data:rows.map((row:Row)=>({value:row.position_m.slice(0,2),record:row}))});}
 const futureRows=future.value.filter((row:Row)=>row.horizon_minutes<=props.minute);
 series.push({name:'未来分钟位置（连线仅示意）',type:'line',lineStyle:{color:'#cfadff',type:'dashed'},itemStyle:{color:'#cfadff'},symbolSize:10,data:futureRows.map((row:Row)=>({value:row.position_m.slice(0,2),record:row,label:{show:true,formatter:'+'+row.horizon_minutes+'分',position:'top'}}))});
 return {backgroundColor:'transparent',legend:{top:8,type:'scroll',textStyle:{color:'#dceaf6'}},tooltip:{formatter:(value:Row)=>value.data?.record?`${value.data.record.track_id}<br/>${preciseTime(value.data.record.time_ns)}<br/>${value.data.record.position_m.join(', ')} m`:''},grid:{left:80,right:35,top:55,bottom:55,width:'auto'},xAxis:{type:'value',name:'原版本E / m',axisLabel:{formatter:(value:number)=>value.toFixed(0)},min:center[0]-span*.6,max:center[0]+span*.6},yAxis:{type:'value',name:'原版本N / m',axisLabel:{formatter:(value:number)=>value.toFixed(0)},min:center[1]-span*.6,max:center[1]+span*.6},series,dataZoom:[{type:'inside',xAxisIndex:0},{type:'inside',yAxisIndex:0}]};
});
const table=computed(()=>future.value.map((row:Row,index:number)=>{const previous=index?future.value[index-1]:null;const start=previous?.time_ns||props.result.metadata.cutoff_ns;const origin=previous?.position_m||row.cutoff_position_m;return {...row,interval_start_ns:start,displacement_m:origin?Math.hypot(...row.position_m.map((value:number,axis:number)=>value-origin[axis])):null};}).filter((row:Row)=>JSON.stringify(row).includes(search.value)));
const georeferenced=computed(()=>isGeographicOrigin(props.result.origin_lon_lat_alt));
</script>
<template><div class="forecast-view"><div class="domain-toolbar"><label>预测目标<select v-model="target" aria-label="预测目标"><option v-for="identifier in targets" :key="identifier" :value="identifier" :title="identifier">候选轨迹 {{identifier.slice(-12)}}</option></select></label><button :class="{selected:view==='metric'}" @click="view='metric'">米制分析图</button><button :disabled="!georeferenced" :class="{selected:view==='geo'}" @click="view='geo'">地理地图</button><button :disabled="!hasHeight" :class="{selected:view==='volume'}" @click="view='volume'">三维视图</button><button v-if="view==='geo'" :disabled="!selectedRecord" @click="pinPoint">固定当前点卡片</button><button v-if="view==='geo'&&pinned.length" @click="pinned=[]">清空固定卡片</button><span class="domain-note">{{hasHeight?'已有U坐标；三维点位见详情':'原输入为二维：U未知，三维视图不可用'}}</span></div><div class="forecast-chart metric-square" v-if="view==='metric'"><DomainChart :option="option" :equal-axes="true" @select="value=>value.data?.record&&selectPoint(value.data.record)"/></div><div class="forecast-chart" v-else-if="view==='geo'"><GeographicScene :origin="result.origin_lon_lat_alt" :points="points" task-kind="trajectory" :raster="null" :selected="selectedRecord" :pinned="pinned" :playback-ns="selected?.time_ns||result.metadata.cutoff_ns" :measurements="true" @select="selectPoint" @close="record=>pinned=pinned.filter(row=>row.record_id!==record.record_id)" @failure="view='metric'"/></div><div v-else class="forecast-chart"><TrajectoryVolume :points="points" @select="selectPoint"/></div><p class="domain-note">青色：历史定位；紫色虚线：未来分钟位置。时间基准沿用第一阶段；relative_time_only标记表示未核实绝对授时。分段不连接；+1～+5分钟之间的连线不代表逐秒预测。坐标原点 {{result.origin_lon_lat_alt?.join(', ')||'未提供'}}。</p><div class="domain-toolbar forecast-record-controls"><button @click="tableExpanded=!tableExpanded">{{tableExpanded?'收起分时段表':'查看5分钟预测表'}}</button><input v-if="tableExpanded" v-model="search" placeholder="搜索预测记录"/><button @click="downloadRows(table,'trajectory-forecast.csv')">导出CSV</button></div><div v-if="tableExpanded" class="domain-table forecast-table"><table><thead><tr><th>时间段</th><th>起始 / 结束（北京时间）</th><th>末端E / N / U（m）</th><th>相邻预测点位移 / m</th><th>模型 / 身份</th></tr></thead><tbody><tr v-for="row in table" :key="row.record_id" :class="{selected:row.horizon_minutes===minute}" @click="selectPoint(row)"><td>+{{row.horizon_minutes-1}}～+{{row.horizon_minutes}}分钟</td><td class="time-cell">{{preciseTime(row.interval_start_ns)}}<br/>{{preciseTime(row.time_ns)}}</td><td>{{row.position_m.map((value:number)=>value.toFixed(3)).join(' / ')}}{{row.position_m.length<3?' / 未知':''}}</td><td>{{row.displacement_m?.toFixed(3)??'—'}}</td><td>{{row.model}} / {{row.fix_identity_state||'未知'}}</td></tr></tbody></table></div></div></template>
