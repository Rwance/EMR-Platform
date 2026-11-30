<script setup lang="ts">
/** Version-bound Top-1 evaluation and closed-set decisions; event candidates retain their original data/version. */
import {computed,ref,watch} from 'vue';
import type {Row} from '../api';
import frozen from '../frozenIdentityEvaluation.json';
import {top1Evaluation} from '../identityResults';
import {identityResults,downloadIdentity,downloadIdentityJSON} from '../identityResults';
const props=defineProps<{events:Row[],references:Row[],candidates:Row[],eventKey:string,confidencePacks:Row[],source?:Row}>();
const emit=defineEmits<{select:[key:string],detail:[row:Row]}>();
const tab=ref('matching'),search=ref(''),page=ref(1),libraryPage=ref(1),station=ref(''),kind=ref(''),frequencyMin=ref(''),frequencyMax=ref(''),labelQuality=ref('');
const evaluationVersion=ref<string>('');
const evaluation=computed(()=>top1Evaluation(frozen,evaluationVersion.value));
watch(()=>props.source?.experiment_version,()=>{evaluationVersion.value='';});
const rows=computed(()=>identityResults(props.events.map(e=>({...e,dataset_id:props.source?.dataset_id??e.dataset_id,reference_library:props.references[0]?.source_file??null,reference_library_version:props.references[0]?.reference_library_version??null})),props.candidates,props.confidencePacks));
const filtered=computed(()=>rows.value.filter(r=>!search.value||[r.event_id,r.iq_file,r.top1_station_id,r.top2_station_id,r.top3_station_id].join(' ').toLowerCase().includes(search.value.toLowerCase())));
const selected=computed(()=>rows.value.find(r=>r.event_key===props.eventKey));
const selectedEvent=computed(()=>props.events.find(r=>r.event_key===props.eventKey));
const pageSize=20;
const visible=computed(()=>filtered.value.slice((page.value-1)*pageSize,page.value*pageSize));
const references=computed(()=>props.references.filter(r=>(!station.value||String(r.station_key||r.station_id).includes(station.value))&&(!kind.value||r.target_type===kind.value)&&(!frequencyMin.value||r.reference_center_frequency_hz>=Number(frequencyMin.value)*1e6)&&(!frequencyMax.value||r.reference_center_frequency_hz<=Number(frequencyMax.value)*1e6)&&(!labelQuality.value||JSON.stringify(r.label_quality).includes(labelQuality.value))));
const libraryRows=computed(()=>references.value.slice((libraryPage.value-1)*30,libraryPage.value*30));
watch([search,()=>props.events],()=>{page.value=1;});
watch([station,kind,frequencyMin,frequencyMax,labelQuality],()=>{libraryPage.value=1;});
const filename=(v:unknown)=>String(v||'').split(/[\\/]/).pop();
const display=(v:unknown)=>v==null||v===''?'未提供':typeof v==='object'?JSON.stringify(v):String(v);
function detail(candidate:Row){emit('detail',{...selectedEvent.value,...candidate});}
</script>
<template><div class="feature-content identity-accuracy" data-testid="identity-accuracy">
 <label class="domain-filters">Top-1评估版本<select v-model="evaluationVersion" aria-label="Top-1评估版本"><option value="">当前事件版本未关联评估</option><option :value="frozen.experiment_version">{{frozen.experiment_version}}（独立合成受控测试）</option></select></label>
 <section class="identity-metric-cards" aria-label="Top-1唯一评价指标" data-testid="identity-evaluation-cards">
  <article class="identity-metric identity-metric-primary" data-testid="top1-accuracy"><small>Top-1识别准确率</small><template v-if="evaluation"><strong>{{evaluation.display}}</strong><span>{{evaluation.correct}} / {{evaluation.total}}</span><p>独立合成受控测试</p></template><p v-else>暂无Top-1评估结果</p></article>
 </section>
 <div class="identity-scope"><p>91.11%来源于合成受控实验，真实IQ身份正确率尚未验证；不是实际竞赛成绩。</p><p>识别模式：闭集Top-1。有效事件有有效候选时强制输出第一名，不启用身份unknown拒识；不代表真实身份已确认。</p></div>
 <details v-if="evaluation" class="identity-provenance"><summary>冻结结果来源与版本</summary><dl class="domain-facts"><dt>实验版本</dt><dd>{{frozen.experiment_version}}</dd><dt>预选方法</dt><dd>{{frozen.method}}</dd><dt>冻结时间</dt><dd>{{frozen.frozen_at}}</dd><dt>指标源文件</dt><dd>{{frozen.source_file}}</dd><dt>源文件SHA-256</dt><dd>{{frozen.source_sha256}}</dd><dt>模型SHA-256</dt><dd>{{frozen.model_sha256}}</dd></dl></details>
 <nav class="domain-tabs" aria-label="身份识别结果视图"><button :class="{selected:tab==='matching'}" @click="tab='matching'">事件身份候选</button><button :class="{selected:tab==='library'}" @click="tab='library'">自建参考特征库</button></nav>
 <template v-if="tab==='matching'">
  <div class="domain-filters"><input v-model="search" aria-label="身份事件搜索" placeholder="搜索事件 / IQ文件 / StationID"/><button :disabled="!filtered.length" @click="downloadIdentity(filtered)">导出候选CSV</button><button :disabled="!filtered.length" @click="downloadIdentityJSON(filtered)">导出闭集JSON</button><small>内部闭集识别结果</small></div>
  <div class="identity-result-layout"><section class="identity-event-picker" aria-label="事件候选选择">
   <button v-for="row in visible" :key="row.event_key" :class="{selected:row.event_key===eventKey}" @click="emit('select',row.event_key)"><b>{{row.event_id}}</b><small>{{filename(row.iq_file)}}</small><span>{{row.predicted_top1_identity||row.prediction_status}}</span></button>
   <p v-if="!visible.length" class="domain-empty">当前筛选无事件结果</p>
   <div class="domain-pagination"><button :disabled="page===1" @click="page--">上一页</button><span>第{{page}}页 · {{filtered.length}}条</span><button :disabled="page*pageSize>=filtered.length" @click="page++">下一页</button></div>
  </section>
  <section class="identity-result-details" aria-label="所选事件身份候选"><template v-if="selected">
   <header><div><h2>{{selected.event_id}}</h2><p :title="selected.iq_file">{{filename(selected.iq_file)}}</p></div><span class="identity-state">{{selected.identity_status}}</span></header>
   <div class="closed-set-prediction"><b>Top-1预测StationID：{{selected.predicted_top1_identity||'unavailable'}}</b><p>闭集Top-1 · {{selected.prediction_status==='unavailable'?'无法处理：'+selected.unavailable_reason:'模型预测，未独立验证'}}</p><p>实测中心频率：{{selected.measured_center_frequency_hz==null?'未提供':(selected.measured_center_frequency_hz/1e6).toFixed(6)+' MHz'}}</p><p v-if="selected.tied_top1">{{selected.tie_status}}；沿用原排名，同排名按身份ID稳定排序。</p></div>
   <ol class="identity-ranked-list" aria-label="Top-1至Top-3候选"><li v-for="candidate in selected.candidates.slice(0,3)" :key="candidate.rank+':'+candidate.station_id"><span class="identity-rank">Top-{{candidate.rank}}</span><div><button class="identity-station" @click="detail(candidate)">{{candidate.station_id}}</button><p>{{candidate.station_type==='fixed'?'固定目标':candidate.station_type==='mobile'?'移动目标':'目标类型未提供'}} · {{candidate.reference_frequency_hz==null?'参考频率未提供':(Number(candidate.reference_frequency_hz)/1e6).toFixed(6)+' MHz'}}</p></div><button @click="detail(candidate)">查看来源</button></li></ol>
   <p v-if="!selected.candidates.length" class="domain-empty">当前事件没有已保存的StationID候选；不补造身份。</p>
   <details class="identity-source-details"><summary>事件与候选完整来源</summary><dl class="domain-facts"><dt>参考库来源 / 版本</dt><dd>{{selected.reference_library||'未提供'}} / {{selected.reference_library_version||'未提供'}}</dd><dt>IQ完整路径</dt><dd>{{selected.iq_file}}</dd><dt>事件版本</dt><dd>{{selected.experiment_version}}</dd><dt>事件结果文件</dt><dd>{{selected.source_results_csv||selected.source_result_file||source?.source_name||'未提供'}}</dd><dt>导入源SHA-256</dt><dd>{{source?.source_sha256||'未提供'}}</dd></dl><div v-for="c in selected.candidates" :key="c.rank+':'+c.station_id"><b>Top-{{c.rank}} {{c.station_id}}</b><p>{{c.candidate_source}}</p><p>来源版本：{{c.algorithm_version||selected.experiment_version}} · 身份状态：{{c.identity_status}}</p></div></details>
  </template><p v-else class="domain-empty">选择真实IQ事件查看闭集输出；评估仅绑定明确的合成实验版本。</p></section></div>
 </template>
 <template v-else>
  <p class="domain-note">SQL StationID是数据库目标标签；参考字段不能替代IQ模型预测或实测参数。</p>
  <div class="domain-filters"><input v-model="station" aria-label="参考日期键或StationID" placeholder="日期键 / StationID"/><select v-model="kind" aria-label="参考目标类型"><option value="">全部目标类型</option><option value="fixed">固定</option><option value="mobile">移动</option></select><input v-model="frequencyMin" type="number" placeholder="最低MHz"/><input v-model="frequencyMax" type="number" placeholder="最高MHz"/><input v-model="labelQuality" placeholder="标签质量"/></div>
  <div class="domain-table"><table><thead><tr><th>日期键 / StationID</th><th>目标类型</th><th>参考频率MHz / 工作频率集合Hz</th><th>参考带宽及定义</th><th>SQL信号类型 / 调制代码</th><th>原始时间区间</th><th>标签质量 / 来源</th></tr></thead><tbody><tr v-for="row in libraryRows" :key="row.station_key" @click="emit('detail',row)"><td>{{row.station_key}}<small>{{row.station_id}}</small></td><td>{{row.target_type}}</td><td>{{row.reference_center_frequency_hz==null?'—':(Number(row.reference_center_frequency_hz)/1e6).toFixed(6)}}<small>{{display(row.working_frequencies_hz)}}</small></td><td>{{display(row.reference_bandwidth_hz)}} Hz<small>{{display(row.bandwidth_definition)}}</small></td><td>{{display(row.sql_signal_type_code)}} {{row.sql_signal_type_name}} / {{display(row.sql_modulation_code)}} {{row.sql_modulation_name}}</td><td>{{row.start_time_raw||'—'}}<br/>{{row.end_time_raw||'—'}}<small>{{row.time_basis||'时间基准未确认'}}</small></td><td>{{display(row.label_quality)}}<small>{{display(row.source_file)}}</small></td></tr></tbody></table><p v-if="!references.length" class="domain-empty">当前版本无已导入的SQL参考记录。</p></div>
  <div class="domain-pagination"><button :disabled="libraryPage===1" @click="libraryPage--">上一页</button><span>{{references.length}}条 · 第{{libraryPage}}页</span><button :disabled="libraryPage*30>=references.length" @click="libraryPage++">下一页</button></div>
 </template>
</div></template>
