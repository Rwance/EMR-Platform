<script setup lang="ts">
/** 同一冻结场图的朝北平面概览；点击还原原米坐标，不插值或生成新场强。 */
import {computed} from 'vue';
import type {MapFieldRaster} from './GeographicScene.vue';
import type {Row} from '../services/http';
import {overviewGridFrame,overviewPixelForPosition,overviewPositionAtPixel} from './fieldScene';
const props=defineProps<{raster:MapFieldRaster,points:Row[],measurements:boolean,heightLabel:string}>();
const emit=defineEmits<{query:[position:number[]],select:[record:Row]}>();
const extent=240,margin=24;
const geometry=computed(()=>props.raster.geometry);
const frame=computed(()=>overviewGridFrame(geometry.value as any,extent,margin));
const imageUri=computed(()=>props.raster.image.toDataURL('image/png'));
function mapPoint(position:number[]){
 return overviewPixelForPosition(position,geometry.value as any,extent,margin);
}
const markers=computed(()=>props.points.flatMap(record=>{
 const position=record.position_enu_m||record.position_m;
 if(!position?.slice(0,2).every(Number.isFinite))return [];
 const pixel=mapPoint(position);
 return overviewPositionAtPixel(pixel,geometry.value as any,extent,margin)?[{record,pixel}]:[];
}));
function query(event:MouseEvent){
 const bounds=event.currentTarget instanceof SVGSVGElement?event.currentTarget.getBoundingClientRect():null;
 if(!bounds)return;
 const east=(event.clientX-bounds.left)/bounds.width*extent;
 const south=(event.clientY-bounds.top)/bounds.height*extent;
 const position=overviewPositionAtPixel([east,south],geometry.value as any,extent,margin);
 if(position)emit('query',position);
}
</script>
<template>
 <aside class="field-plane-overview" aria-label="同一切片平面概览">
  <header><b title="与主图是同一组接收点，不增加设备数量">同组测点概览</b><span>北 ↑</span></header>
  <svg viewBox="0 0 240 240" aria-label="平面场图网格查询" @click="query">
   <rect :x="frame.left" :y="frame.top" :width="frame.width" :height="frame.height" class="overview-grid-background"/>
   <image :href="imageUri" :x="frame.left" :y="frame.top" :width="frame.width" :height="frame.height" preserveAspectRatio="none"/>
   <path v-for="(line,index) in raster.supportBoundary||[]" :key="index" :d="line.coords.map((point,index)=>(index?'L':'M')+mapPoint(point).join(',')).join(' ')" fill="none" stroke="#b2ffe0" stroke-width="1.1"/>
   <g v-if="measurements"><g v-for="marker in markers" :key="marker.record.record_id" class="overview-marker" role="button" tabindex="0" :aria-label="'概览测点 '+marker.record.short_label" @click.stop="emit('select',marker.record)" @keydown.enter="emit('select',marker.record)">
    <circle :cx="marker.pixel[0]" :cy="marker.pixel[1]" r="6" fill="#0b243b" stroke="#eafaff" stroke-width="1.5"/>
    <text :x="marker.pixel[0]+8" :y="marker.pixel[1]-5">{{marker.record.short_label}}</text>
   </g></g>
   <text :x="margin" y="233">{{geometry.x_min_m}} E</text><text x="216" y="233" text-anchor="end">{{geometry.x_min_m+geometry.shape[1]*geometry.grid_size_m}} m</text>
  </svg>
  <footer>{{heightLabel}} · 点击查格值</footer>
 </aside>
</template>
