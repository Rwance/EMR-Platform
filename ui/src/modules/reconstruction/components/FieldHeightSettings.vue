<script setup lang="ts">
import {computed,ref} from 'vue';
import {api,type Row} from '../api';
const props=defineProps<{configuration:Row|null,sessionId?:string}>();
const enabled=ref(false),longitude=ref(''),latitude=ref(''),originHeight=ref(''),originEvidence=ref('');
const lowerEast=ref(''),lowerNorth=ref(''),lowerUp=ref(''),layers=ref('');
const definitionBasis=ref('engineering_declared'),definitionEvidence=ref(''),preview=ref<Row|null>(null),error=ref('');
const cells=ref<Row[]>([]);
const rule=computed(()=>props.configuration?.settings.rules.field);
function initializeCells(){if(cells.value.length||!rule.value)return;cells.value=Array.from({length:rule.value.scoring_cell_count},(_,index)=>({cell_id:'cell-'+String(index+1),grid_i:'',grid_j:'',z_m:'',value_method:'cell_center',x_m:'',y_m:''}));}
async function readPosition(){
  error.value='';
  try{
    if(!props.sessionId)throw Error('请先导入本任务文件');
    preview.value=await api('/compute/imports/'+props.sessionId+'/height-preview');
    const candidate=preview.value!.origin_candidate;
    if(candidate){longitude.value=String(candidate[0]);latitude.value=String(candidate[1]);originHeight.value=candidate[2]==null?'':String(candidate[2]);}
  }catch(reason){error.value=String(reason);}
}
function number(value:string|number,label:string){const text=String(value??'').trim();if(!text||!Number.isFinite(Number(text)))throw Error('请明确填写'+label);return Number(text);}
function taskOptions():Row{
  if(!enabled.value)return {};
  initializeCells();
  if(!originEvidence.value.trim()||!definitionEvidence.value.trim())throw Error('需填写原点高度和竖向/评分定义的资料依据');
  const origin=[number(longitude.value,'原点经度'),number(latitude.value,'原点纬度'),number(originHeight.value,'原点椭球高')];
  const east=number(lowerEast.value,'西边界'),north=number(lowerNorth.value,'南边界');
  const heights=layers.value.split(/[,，\s]+/).filter(Boolean).map(value=>number(value,'ENU高度层'));
  return {origin_lon_lat_alt:origin,bounds_m:[east,north,east+rule.value.scene_width_m,north+rule.value.scene_height_m],
    vertical_definition:{origin_height_datum:'WGS84_ELLIPSOIDAL',origin_height_evidence:originEvidence.value,
      region_z_min_m:number(lowerUp.value,'竖向区域起点'),region_height_m:rule.value.scene_vertical_extent_m,
      layer_policy:'explicit_layers',layer_heights_m:heights,definition_basis:definitionBasis.value,definition_evidence:definitionEvidence.value},
    evaluation_cells:cells.value.map(cell=>({cell_id:cell.cell_id,grid_i:number(cell.grid_i,'网格i'),grid_j:number(cell.grid_j,'网格j'),
      z_m:number(cell.z_m,'评分格ENU高度'),value_method:cell.value_method,
      ...(cell.value_method==='specified_point'?{x_m:number(cell.x_m,'指定点东坐标'),y_m:number(cell.y_m,'指定点北坐标')}:{})}))};
}
defineExpose({taskOptions});
</script>
<template>
<details @toggle="initializeCells"><summary>空间高度与5格评分位置</summary>
  <p>声明查询高度层。二维模型逐层计算；三维GP使用合格XYZ观测并在这些高度查询。竖向间距未获官方规定，不自动生成10m高度层。</p>
  <button type="button" :disabled="!sessionId" @click="readPosition">查看高度资料 / 读取经纬度</button>
  <p v-if="error" role="alert">{{error}}</p>
  <div v-if="preview"><p>首记录预览 {{preview.checked_file_count}} 个文件；不代表全部资料已核实。</p>
    <table><thead><tr><th>设备</th><th>原始设备高度 / m</th><th>天线椭球高 / m</th></tr></thead><tbody><tr v-for="row in preview.records"><td>{{row.station_id}}</td><td>{{row.raw_altitude_m??'缺失'}}</td><td>{{row.antenna_altitude_ellipsoid_m??'基准/参考点未明确'}}</td></tr></tbody></table>
  </div>
  <label class="height-enabled"><input aria-label="填写空间高度定义" type="checkbox" v-model="enabled" @change="initializeCells">在页面填写（否则使用导入的任务定义）</label>
  <template v-if="enabled">
    <div class="height-form-grid"><label>原点经度 / °<input aria-label="原点经度" v-model="longitude" type="number" step="any"></label><label>原点纬度 / °<input aria-label="原点纬度" v-model="latitude" type="number" step="any"></label><label>原点WGS84椭球高 / m<input aria-label="原点椭球高" v-model="originHeight" type="number" step="any"></label></div>
    <label>原点高度资料依据<input aria-label="原点高度依据" v-model="originEvidence" placeholder="测量记录/文件及点位，不能用天线离地高代替"></label>
    <div class="height-form-grid"><label>西边界EN​​U东坐标 / m<input aria-label="西边界" v-model="lowerEast" type="number" step="any"></label><label>南边界ENU北坐标 / m<input aria-label="南边界" v-model="lowerNorth" type="number" step="any"></label><label>竖向区域起点U / m<input aria-label="竖向区域起点" v-model="lowerUp" type="number" step="any"></label></div>
    <p>水平范围 {{rule?.scene_width_m}} × {{rule?.scene_height_m}} m；竖向范围 {{rule?.scene_vertical_extent_m}} m。</p>
    <label>ENU U高度层 / m<input aria-label="显式高度层" v-model="layers" placeholder="按实际任务填写升序数值，以逗号分隔"></label>
    <label>竖向与评分定义依据<select aria-label="高度定义依据类别" v-model="definitionBasis"><option value="engineering_declared">工程声明，官方规则待确认</option><option value="official">已有官方规定资料</option></select></label>
    <label>竖向层、5格高度及取值方式的资料依据<input aria-label="评分空间定义依据" v-model="definitionEvidence"></label>
    <table><thead><tr><th>格</th><th>i（向东）</th><th>j（向北）</th><th>ENU U / m</th><th>取值方式</th></tr></thead><tbody><tr v-for="cell in cells" :key="cell.cell_id"><td>{{cell.cell_id}}</td><td><input :aria-label="cell.cell_id+' 网格i'" v-model="cell.grid_i" type="number" min="0"></td><td><input :aria-label="cell.cell_id+' 网格j'" v-model="cell.grid_j" type="number" min="0"></td><td><input :aria-label="cell.cell_id+' 高度'" v-model="cell.z_m" type="number" step="any"></td><td><select v-model="cell.value_method"><option value="cell_center">该高度格心值</option><option value="specified_point">该高度格内指定点</option></select><div v-if="cell.value_method==='specified_point'"><input v-model="cell.x_m" placeholder="ENU东坐标m" type="number" step="any"><input v-model="cell.y_m" placeholder="ENU北坐标m" type="number" step="any"></div></td></tr></tbody></table>
    <p>格心值对应10m网格中心；指定点须位于该格内。两种方式均不表示面积/体积平均，缺层不借用邻层。</p>
  </template>
</details>
</template>
<style scoped>
.height-form-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;}
table input{min-width:60px;max-width:140px;}td{vertical-align:top;}
.height-enabled{display:flex;align-items:center;gap:8px;}.height-enabled input{width:auto;}
@media(max-width:850px){.height-form-grid{grid-template-columns:1fr;}}
</style>
