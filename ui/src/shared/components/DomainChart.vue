<script setup lang="ts">
/** 仅渲染调用者传入的真实结果；生命周期内监听容器变化并清理图表。 */
import {ref,onMounted,onBeforeUnmount,watch} from 'vue';
import * as echarts from 'echarts';
const props=defineProps<{option:any,equalAxes?:boolean}>();
const emit=defineEmits<{select:[value:any]}>();
const element=ref<HTMLElement|null>(null);let chart:echarts.ECharts|undefined,observer:ResizeObserver|undefined;
function update(){
 if(!chart)return;
 let option={...props.option,animation:false};
 if(props.equalAxes){const edge=Math.max(80,Math.min(chart.getWidth()-130,chart.getHeight()-120));option={...option,grid:{width:edge,height:edge,left:(chart.getWidth()-edge)/2,top:45,containLabel:false}};}
 chart.setOption(option,true);
}
onMounted(()=>{chart=echarts.init(element.value!,'dark',{renderer:'canvas'});chart.on('click',value=>emit('select',value));observer=new ResizeObserver(()=>{chart?.resize();update();});observer.observe(element.value!);update();});
watch(()=>props.option,update,{deep:true});
onBeforeUnmount(()=>{observer?.disconnect();chart?.dispose();});
</script>
<template><div class="domain-chart" ref="element"/></template>
