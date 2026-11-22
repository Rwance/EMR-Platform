<script setup lang="ts">
import {nextTick,onBeforeUnmount,ref,watch} from 'vue';
import * as echarts from 'echarts';
import type {Row} from '../../../shared/services/http';
const props=defineProps<{records:Row[],taskKind:string}>();
const element=ref<HTMLElement|null>(null);
const pointCount=ref(0);
let chart:echarts.ECharts|undefined;
async function renderPositions() {
  const positions:Row[]=[];
  for(const record of props.records) {
    const observations=props.taskKind==='field' && record.receivers ? record.receivers : [record];
    for(const observation of observations) {
      if(Number.isFinite(observation.longitude_deg)&&Number.isFinite(observation.latitude_deg)&&observation.longitude_deg!==0&&observation.latitude_deg!==0) {
        positions.push({value:[observation.longitude_deg,observation.latitude_deg],name:record.reference_only?'参考位置（身份待确认）':props.taskKind==='field'?'接收测量位置（未标定）':'设备定位候选',
          itemStyle:{color:record.reference_only?'#b49a64':props.taskKind==='field'?'#af9357':'#168a9a'}});
      }
    }
  }
  pointCount.value=positions.length;await nextTick();
  chart?.dispose();chart=undefined;
  if(!element.value||!positions.length)return;
  chart=echarts.init(element.value);
  chart.setOption({animation:false,tooltip:{trigger:'item',renderMode:'richText'},grid:{left:85,right:35,top:30,bottom:45},
    xAxis:{type:'value',name:'经度 / °',scale:true,axisLabel:{formatter:(value:number)=>value.toFixed(5)}},
    yAxis:{type:'value',name:'纬度 / °',scale:true,axisLabel:{formatter:(value:number)=>value.toFixed(5)}},
    series:[{type:'scatter',symbolSize:8,data:positions}]});
}
watch(()=>[props.records,props.taskKind],()=>void renderPositions(),{immediate:true});
onBeforeUnmount(()=>chart?.dispose());
</script>
<template><div v-if="pointCount" class="workbench-spatial-preview"><h3>{{taskKind==='field'?'原始接收测量位置':'原始定位 / 参考位置'}} · {{pointCount}} 条</h3><div ref="element" class="workbench-input-chart"></div><p>原始经纬度显示，不计算米制距离。{{taskKind==='field'?'这是测量点预览，不是场强网格。':'这是所选窗口的原始点预览，不进行身份确认或跨缺测连线。'}}</p></div></template>
