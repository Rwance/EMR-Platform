<script setup lang="ts">
/** 占用率历史/未来曲线，不将其称为IQ或PSD；缺测用断点并单列历史覆盖和回测分母。 */
import {computed,ref,watch} from 'vue';
import {type Row,pct} from '../../../shared/services/http';
import DomainChart from '../../../shared/components/DomainChart.vue';
import {preciseTime,downloadRows} from '../../../shared/lib/domainTime';
const props=defineProps<{result:Row,minute:number}>();const emit=defineEmits<{select:[value:Row]}>();
const station=ref(''),channel=ref('');
const stations=computed(()=>Array.from(new Set(props.result.predictions.map((row:Row)=>row.station_id))) as string[]);
watch(stations,()=>{if(!stations.value.includes(station.value))station.value=stations.value[0]||'';},{immediate:true});
const channels=computed(()=>props.result.predictions.filter((row:Row)=>row.station_id===station.value&&row.horizon_minutes===1));
watch(channels,()=>{if(!channels.value.some((row:Row)=>row.channel_id===channel.value))channel.value=channels.value[0]?.channel_id||'';},{immediate:true});
const future=computed(()=>props.result.predictions.filter((row:Row)=>row.station_id===station.value&&row.channel_id===channel.value));
const history=computed(()=>props.result.history.filter((row:Row)=>row.station_id===station.value&&row.channel_id===channel.value));
const selected=computed(()=>future.value.find((row:Row)=>row.horizon_minutes===props.minute));watch(selected,value=>{if(value)emit('select',value);},{immediate:true});
const option=computed(()=>{
 const all=[...history.value,...future.value];const labels=all.map((row:Row)=>preciseTime(row.time_ns));
 return {backgroundColor:'transparent',tooltip:{trigger:'axis'},legend:{textStyle:{color:'#dceaf6'}},grid:{left:70,right:30,top:45,bottom:75},xAxis:{type:'category',data:labels,axisLabel:{formatter:(value:string)=>value.slice(11,19)}},yAxis:{type:'value',name:'占用率（有效观测口径）',min:0,max:1,axisLabel:{formatter:(value:number)=>(value*100)+'%'}},series:[{name:'历史有效观测内占用率',type:'line',connectNulls:false,lineStyle:{color:'#52d6e8'},itemStyle:{color:'#52d6e8'},data:all.map((row:Row,index:number)=>({value:index<history.value.length?row.occupancy_ratio:null,record:row}))},{name:'未来占用率 · 保持基线',type:'line',connectNulls:false,lineStyle:{color:'#cfadff',type:'dashed'},itemStyle:{color:'#cfadff'},data:all.map((row:Row,index:number)=>({value:index>=history.value.length?row.occupancy_ratio:null,record:row}))}]};
});
</script>
<template><div class="forecast-view"><div class="domain-toolbar"><label>测站<select v-model="station"><option v-for="value in stations" :key="value">{{value}}</option></select></label><label>信道<select v-model="channel"><option v-for="row in channels" :key="row.channel_id" :value="row.channel_id">{{row.frequency_low_hz/1e6}}—{{row.frequency_high_hz/1e6}} MHz</option></select></label><button @click="downloadRows(future,'occupancy-forecast.csv')">导出CSV</button></div><div class="forecast-chart"><DomainChart :option="option" @select="value=>value.data?.record&&emit('select',value.data.record)"/></div><div class="domain-metrics"><div><small>当前输入分钟覆盖率</small><b>{{pct(future[0]?.history_coverage_ratio)}}</b></div><div><small>保持基线历史回测MAE</small><b>{{result.backtest?.mae==null?'不可计算':result.backtest.mae.toFixed(4)}}</b></div><div><small>回测样本分母（非独立未来测试）</small><b>{{result.backtest?.denominator??0}}</b></div></div><p class="domain-note">只预测未来占用率，不预测原始IQ/PSD。历史有效观测不足一分钟时仍保留实际覆盖率；无相邻有效分钟不计算回测误差。</p><div class="domain-table forecast-table"><table><thead><tr><th>预测时段</th><th>对应时刻</th><th>未来占用率</th><th>输入覆盖率</th><th>模型</th></tr></thead><tbody><tr v-for="row in future" :key="row.time_ns" :class="{selected:row.horizon_minutes===minute}" @click="emit('select',row)"><td>+{{row.horizon_minutes}}分钟</td><td>{{preciseTime(row.time_ns)}}</td><td>{{pct(row.occupancy_ratio)}}</td><td>{{pct(row.history_coverage_ratio)}}</td><td>{{row.model}}</td></tr></tbody></table></div></div></template>
