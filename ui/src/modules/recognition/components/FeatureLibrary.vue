<script setup lang="ts">
/** SQL参考、自建库、候选证据与独立精度分开展示；本组件不生成身份标签。 */
import {computed,ref,watch} from 'vue';
import {type Row} from '../../../shared/services/http';
import ControlledExperiments from './ControlledExperiments.vue';
import IdentityConfidence from './IdentityConfidence.vue';
import {confidenceForEvents} from '../confidenceAdapter';
const props=defineProps<{events:Row[],references:Row[],candidates:Row[],evaluation:Row,eventKey:string,zone:'UTC'|'Beijing',controlled:Row[],confidencePacks:Row[]}>();
const emit=defineEmits<{select:[value:string],detail:[value:Row]}>();
const tab=ref('matching'),search=ref(''),station=ref(''),kind=ref(''),frequencyMin=ref(''),frequencyMax=ref(''),multi=ref(''),quality=ref(''),page=ref(1);
const confidenceVersion=ref('');
const realPack=computed(()=>props.confidencePacks.filter(r=>r.data_domain==='real_iq').at(-1));
const realRecords=computed(()=>confidenceForEvents(props.events,realPack.value,props.candidates));
const confidencePack=computed(()=>props.confidencePacks.find(r=>r.algorithm_version+':'+r.data_domain===confidenceVersion.value));
watch(()=>props.confidencePacks,()=>{if(!confidencePack.value)confidenceVersion.value=props.confidencePacks[0]?props.confidencePacks[0].algorithm_version+':'+props.confidencePacks[0].data_domain:'';},{immediate:true});
const pageSize=30,eventPage=ref(1),candidatePage=ref(1);
const visibleEvents=computed(()=>props.events.slice((eventPage.value-1)*pageSize,eventPage.value*pageSize));
const visibleCandidates=computed(()=>candidates.value.slice((candidatePage.value-1)*pageSize,candidatePage.value*pageSize));
watch(()=>props.eventKey,()=>{candidatePage.value=1;const index=props.events.findIndex(event=>event.event_key===props.eventKey);if(index>=0)eventPage.value=Math.floor(index/pageSize)+1;},{immediate:true});
const filtered=computed(()=>props.references.filter(row=>(!search.value||String(row.station_key||'').includes(search.value))&&(!station.value||String(row.station_id)===station.value)&&(!kind.value||row.target_type===kind.value)&&(!quality.value||JSON.stringify(row.label_quality).includes(quality.value))&&(!multi.value||(row.working_frequencies_hz?.length>1) === (multi.value==='yes'))&&(!frequencyMin.value||row.reference_center_frequency_hz>=Number(frequencyMin.value)*1e6)&&(!frequencyMax.value||row.reference_center_frequency_hz<=Number(frequencyMax.value)*1e6)));
const selected=computed(()=>props.events.find(event=>event.event_key===props.eventKey));
const candidates=computed(()=>props.candidates.filter(row=>row.event_id===selected.value?.event_id));
const pageRows=computed(()=>filtered.value.slice((page.value-1)*pageSize,page.value*pageSize));
const firstCandidate=computed(()=>candidates.value.slice().sort((a,b)=>(a.rank??Infinity)-(b.rank??Infinity))[0]);
watch([search,station,kind,frequencyMin,frequencyMax,multi,quality],()=>page.value=1);
const coverage=computed(()=>props.events.length?new Set(props.candidates.map(row=>row.event_id)).size/props.events.length:null);
const unknown=computed(()=>props.events.length?props.events.filter(row=>!row.identity_state||row.identity_state==='unknown').length/props.events.length:null);
const display=(value:any)=>value==null?'—':typeof value==='object'?JSON.stringify(value):String(value);
</script>
<template>
 <div class="feature-content"><nav class="domain-tabs"><button :class="{selected:tab==='library'}" @click="tab='library'">A 自建特征库</button><button :class="{selected:tab==='matching'}" @click="tab='matching'">B 事件身份匹配</button><button :class="{selected:tab==='evaluation'}" @click="tab='evaluation'">C 精度评估</button><button :class="{selected:tab==='controlled'}" @click="tab='controlled'">D 受控实验</button><button :class="{selected:tab==='confidence'}" @click="tab='confidence'">E 置信度校准</button></nav>
 <template v-if="tab==='library'"><div class="domain-filters"><input v-model="search" placeholder="日期键，例如20260828" aria-label="参考日期键"/><input v-model="station" placeholder="StationID"/><select v-model="kind"><option value="">全部目标类型</option><option value="fixed">固定</option><option value="mobile">移动</option></select><input v-model="frequencyMin" type="number" placeholder="最低MHz"/><input v-model="frequencyMax" type="number" placeholder="最高MHz"/><select v-model="multi"><option value="">全部工作频率</option><option value="yes">多工作频率</option><option value="no">单频/未知</option></select><input v-model="quality" placeholder="标签质量"/></div>
 <div class="domain-table"><table><thead><tr><th>日期键station_key</th><th>StationID / 类型</th><th>参考中心频率 / MHz</th><th>正式工作频率集合 / Hz</th><th>参考带宽 / 定义</th><th>SQL信号类型 / 调制</th><th>原始时间区间</th><th>标签质量 / 来源</th></tr></thead><tbody><tr v-for="row in pageRows" :key="row.station_key" @click="emit('detail',row)"><td>{{row.station_key}}</td><td>{{row.station_id}} / {{row.target_type}}</td><td>{{row.reference_center_frequency_hz==null?'—':(row.reference_center_frequency_hz/1e6).toFixed(6)}}</td><td>{{display(row.working_frequencies_hz)}}</td><td>{{display(row.reference_bandwidth_hz)}} Hz / {{display(row.bandwidth_definition)}}</td><td>{{display(row.sql_signal_type_code)}} {{display(row.sql_signal_type_name)}} / {{display(row.sql_modulation_code)}} {{display(row.sql_modulation_name)}}</td><td>{{row.start_time_raw||'—'}}<br/>{{row.end_time_raw||'—'}}<small>{{row.time_basis||'时间基准未确认'}}</small></td><td>{{display(row.label_quality)}} / {{display(row.source_file)}}</td></tr></tbody></table><div v-if="!filtered.length" class="domain-empty">尚无已导入的固定/移动数据库参考目标。IQ分类结果不会自动生成SQL参考库。</div></div><div class="domain-pagination"><button :disabled="page===1" @click="page--">上一页</button><span>{{filtered.length}}条 · 第{{page}}页</span><button :disabled="page*pageSize>=filtered.length" @click="page++">下一页</button></div></template>
 <template v-else-if="tab==='matching'"><p class="domain-note">置信度版本 {{realPack?.algorithm_version||'尚未导入'}} · 请导入算法输出的confidence_real_iq.json。匹配按原事件键和IQ文件关联。</p><IdentityConfidence :records="realRecords" :candidates="props.candidates" :selected-key="eventKey" @select="value=>emit('select',value)" @detail="value=>emit('detail',value)"/></template>
 <template v-else-if="tab==='evaluation'"><div class="evaluation-banner"><h2>{{evaluation.accuracy==null?'真实身份准确率：不可评估（缺少独立真值）':`导入评估准确率 ${(evaluation.accuracy*100).toFixed(2)}%`}}</h2><p>{{evaluation.reason||'外部评估结果；独立性声明及标签来源见下方，平台未重新执行模型评估'}}</p></div><div class="domain-metrics"><div><small>候选覆盖率（非准确率）</small><b>{{coverage==null?'—':(coverage*100).toFixed(2)+'%'}}</b></div><div><small>身份unknown比例（非调制unknown）</small><b>{{unknown==null?'—':(unknown*100).toFixed(2)+'%'}}</b></div><div><small>待复核事件</small><b>{{events.filter(row=>row.identity_state!=='confirmed').length}}</b></div></div><dl class="domain-facts"><template v-for="(value,key) in evaluation" :key="key"><dt>{{key}}</dt><dd>{{display(value)}}</dd></template></dl><p class="domain-note">候选覆盖、unknown与待复核数不替代真实准确率。SQL匹配产生的标签不能用于评价同一批SQL匹配。</p></template>
 <template v-else-if="tab==='confidence'"><label>置信度数据域与版本<select v-model="confidenceVersion" aria-label="置信度数据版本"><option v-if="!confidencePacks.length" value="">尚未导入</option><option v-for="r in confidencePacks" :key="r.algorithm_version+':'+r.data_domain" :value="r.algorithm_version+':'+r.data_domain">{{r.algorithm_version}} · {{r.data_domain==='real_iq'?'真实IQ':'合成受控域'}}</option></select></label><p v-if="!confidencePack" class="domain-empty">通过“导入已有结果”选择confidence_real_iq.json或confidence_synthetic.json；仅保存模块本地结果，不更改后端/runtime。</p><IdentityConfidence v-else :records="confidencePack.predictions" :synthetic="confidencePack.data_domain==='synthetic_controlled'" @detail="value=>emit('detail',value)"/></template>
 <ControlledExperiments v-else :versions="controlled"/>
 </div>
</template>
