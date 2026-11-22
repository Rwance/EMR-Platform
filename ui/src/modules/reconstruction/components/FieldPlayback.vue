<script setup lang="ts">
/** 真实场图的时间回放；只切换已发布切片，空档保留，不驱动后端重算。 */
import {computed,onBeforeUnmount,ref,watch} from 'vue';
import {compatibleReplayFrames,replaySelection,type ReplaySlice} from '../../../shared/maps/fieldReplay';
import {timestamp} from '../../../shared/services/http';
const props=defineProps<{items:ReplaySlice[],selectedIndex:number,busy:boolean}>();
const emit=defineEmits<{select:[index:number],gap:[value:boolean]}>();
const active=computed(()=>props.items.find(item=>item.index===props.selectedIndex)?.slice);
const frames=computed(()=>compatibleReplayFrames(props.items,active.value));
const start=computed(()=>BigInt(frames.value[0]?.slice.time_ns??0));
const end=computed(()=>BigInt(frames.value.at(-1)?.slice.time_ns??0));
const elapsed=ref(0),playing=ref(false),speed=ref(30);
const clock=computed(()=>start.value+BigInt(Math.round(elapsed.value*1e9)));
const duration=computed(()=>Number(end.value-start.value)/1e9);
const cadence=computed(()=>active.value?.temporal_basis==='engineering_window_quasi_static'?2*(active.value.model?.configuration?.engineering_window_half_width_s??0):0);
const state=computed(()=>frames.value.length?replaySelection(frames.value,clock.value,cadence.value):null);
let timer:ReturnType<typeof setInterval>|undefined,lastTick=0,requested=-1;
function stop(){playing.value=false;if(timer)clearInterval(timer);timer=undefined;}
function seek(seconds:number){stop();elapsed.value=Math.max(0,Math.min(duration.value,seconds));apply();}
function apply(){
 if(!state.value)return;
 emit('gap',state.value.gap);
 if(state.value.current.index!==props.selectedIndex){requested=state.value.current.index;emit('select',requested);}
}
function play(){
 if(playing.value){stop();return;}
 if(elapsed.value>=duration.value)seek(0);
 playing.value=true;lastTick=performance.now();
 timer=setInterval(()=>{
  const now=performance.now(),difference=now-lastTick;lastTick=now;
  if(props.busy)return;
  elapsed.value=Math.min(duration.value,elapsed.value+difference/1000*speed.value);apply();
  if(elapsed.value>=duration.value)stop();
 },250);
}
function step(direction:number){
 const index=Math.max(0,Math.min(frames.value.length-1,frames.value.findIndex(item=>item.index===props.selectedIndex)+direction));
 seek(Number(BigInt(frames.value[index].slice.time_ns)-start.value)/1e9);
}
const signature=computed(()=>frames.value.map(item=>item.slice.slice_id).join('|'));
watch(signature,()=>{stop();elapsed.value=active.value?Number(BigInt(active.value.time_ns)-start.value)/1e9:0;emit('gap',false);},{immediate:true});
watch(()=>props.selectedIndex,index=>{
 if(index===requested){requested=-1;return;}
 stop();elapsed.value=active.value?Number(BigInt(active.value.time_ns)-start.value)/1e9:0;emit('gap',false);
});
onBeforeUnmount(()=>{stop();emit('gap',false);});
</script>
<template>
 <div class="field-playback" :data-playing="playing" :data-gap="state?.gap||false">
  <button :disabled="frames.length<2" @click="play">{{playing?'暂停场强回放':'播放场强变化'}}</button>
  <button :disabled="!frames.length" aria-label="上一张场图" @click="step(-1)">‹</button>
  <div class="field-replay-slider"><div><b>{{timestamp(String(clock))}}</b><span>{{props.busy?'正在读取场图':state?.gap?'缺少可用场图；保留上一帧作参考':'显示已计算场图'}} · {{frames.length}} 帧</span></div>
   <input aria-label="场强回放时间轴" type="range" min="0" :max="duration" step=".25" :value="elapsed" @input="seek(Number(($event.target as HTMLInputElement).value))">
  </div>
  <button :disabled="!frames.length" aria-label="下一张场图" @click="step(1)">›</button>
  <select aria-label="场强回放速度" v-model.number="speed"><option :value="1">1倍</option><option :value="30">30倍</option><option :value="60">60倍</option><option :value="120">120倍</option></select>
  <button v-if="state?.gap&&state.next" @click="seek(Number(BigInt(state.next.slice.time_ns)-start)/1e9)">跳到下一有效时刻</button>
 </div>
</template>
