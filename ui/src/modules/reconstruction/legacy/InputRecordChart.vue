<script setup lang="ts">
import {nextTick,onBeforeUnmount,ref,watch} from 'vue';
import * as echarts from 'echarts';
import {api,type Row} from '../api';
const props=defineProps<{record:Row,runId:string,fileId:string}>();
const chartElement=ref<HTMLElement|null>(null),error=ref('');
let chart:echarts.ECharts|undefined,requestGeneration=0;
async function renderRecord() {
  const generation=++requestGeneration;error.value='';await nextTick();
  if(!chartElement.value)return;
  chart?.dispose();chart=undefined;
  const record=props.record;
  let xValues:number[]=record.frequency_sample_hz||[],yValues:number[]=record.received_native_values||[];
  let unit=record.value_unit||'原生接收量';
  if(record.array_references) {
    const prefix=`/workbench/runs/${props.runId}/files/${props.fileId}/arrays/${record.record_index}/`;
    const [frequencies,power]=await Promise.all([api(prefix+'frequency_hz'),api(prefix+'psd')]);
    if(generation!==requestGeneration)return;
    xValues=frequencies.values;yValues=power.values.map((value:number)=>value>0?record.display_power_db_factor*Math.log10(value):null);
    unit='数字PSD / dB';
  }
  if(!xValues.length || generation!==requestGeneration)return;
  chart=echarts.init(chartElement.value);
  chart.setOption({animation:false,tooltip:{trigger:'axis',renderMode:'richText'},grid:{left:68,right:30,top:35,bottom:40},
    xAxis:{type:'value',name:'MHz',scale:true},yAxis:{type:'value',name:unit,scale:true},
    series:[{type:'line',showSymbol:false,lineStyle:{color:'#168f9d',width:1.5},data:xValues.map((frequency,index)=>[frequency/1e6,yValues[index]])}]});
}
watch(()=>[props.record,props.runId,props.fileId],()=>void renderRecord().catch(reason=>error.value=String(reason)),{immediate:true});
onBeforeUnmount(()=>{++requestGeneration;chart?.dispose();});
</script>
<template><div v-if="record.array_references||record.frequency_sample_hz"><div ref="chartElement" class="workbench-input-chart"></div><p>当前真实记录的显示采样；不以渲染重采样进行比赛计算。</p><p v-if="error" role="alert">{{error}}</p></div></template>
