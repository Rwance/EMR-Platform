<script setup lang="ts">
/** 已知E/N/U点的正交三维视图；旋转只改变投影，不补高度或预测时间点。 */
import {computed,ref} from 'vue';
import {type Row} from '../../../shared/services/http';
const props=defineProps<{points:Row[]}>();const emit=defineEmits<{select:[value:Row]}>();
const yaw=ref(-30),pitch=ref(25);
const projected=computed(()=>{
 const points=props.points.filter(point=>point.position_m?.length>=3&&point.position_m.every(Number.isFinite));
 if(!points.length)return [];
 const origin=[0,1,2].map(axis=>points.reduce((sum,point)=>sum+point.position_m[axis],0)/points.length);
 const angle=yaw.value*Math.PI/180,elevation=pitch.value*Math.PI/180;
 const transformed=points.map(point=>{const [east,north,up]=point.position_m.map((value:number,axis:number)=>value-origin[axis]);const horizontal=east*Math.cos(angle)-north*Math.sin(angle);const depth=east*Math.sin(angle)+north*Math.cos(angle);return {point,x:horizontal,y:-(up*Math.cos(elevation)-depth*Math.sin(elevation))};});
 const radius=Math.max(1,...transformed.flatMap(value=>[Math.abs(value.x),Math.abs(value.y)]));
 return transformed.map(value=>({...value,x:400+value.x/radius*300,y:300+value.y/radius*220}));
});
const segments=computed(()=>Array.from(new Set(projected.value.map(value=>value.point.segment_id))).map(segment=>projected.value.filter(value=>value.point.segment_id===segment)));
</script>
<template><div class="trajectory-volume"><svg viewBox="0 0 800 600" aria-label="真实高度轨迹三维视图"><g v-for="(segment,index) in segments" :key="index"><polyline :points="segment.map(value=>`${value.x},${value.y}`).join(' ')" fill="none" :stroke="segment.some(value=>value.point.point_type==='forecast')?'#cfadff':'#52d6e8'" :stroke-dasharray="segment.some(value=>value.point.point_type==='forecast')?'8 7':undefined" stroke-width="2"/></g><g v-for="value in projected" :key="value.point.record_id" @click="emit('select',value.point)" class="volume-point"><circle :cx="value.x" :cy="value.y" r="6" :fill="value.point.point_type==='forecast'?'#cfadff':'#52d6e8'"/><title>{{value.point.position_m.join(', ')}} m</title></g></svg><div class="volume-camera"><label>方位<input v-model.number="yaw" type="range" min="-180" max="180"/></label><label>俯仰<input v-model.number="pitch" type="range" min="5" max="85"/></label><span>E/N/U均来自本版本真实输入与模型输出</span></div></div></template>
