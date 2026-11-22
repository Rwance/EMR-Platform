<script setup lang="ts">
/** 第一阶段独立UI入口；本域拥有结果选择、证据、图形上下文和历史入口。 */
import {computed,onActivated,onDeactivated,ref,watch} from 'vue';
import type {ModuleContext,ModulePresentation,DataTask,NavigationIntent,VersionBinding} from '../../shared/contracts/platform';
import {type Row,timestamp} from '../../shared/services/http';
import {linkedRun,selectionBelongs} from '../../shared/lib/experimentContext';
import CalculationWorkbench from './components/CalculationWorkbench.vue';
import ReconstructionContext from './components/WorkspaceTools.vue';
import LegacyApp from './legacy/LegacyApp.vue';
import './styles/base.css';
import './styles/workbench.css';
import './styles/context.css';
const props=defineProps<{context:ModuleContext}>();
const emit=defineEmits<{presentation:[value:ModulePresentation],health:[value:Row],
 'task-change':[value:DataTask],navigate:[value:NavigationIntent],'bind-version':[value:VersionBinding],
 'edit-workspace':[]}>();
const workbench=ref<InstanceType<typeof CalculationWorkbench>|null>(null);
const resultContext=ref<Row|null>(null),selection=ref<Row|null>(null),currentView=ref<Row|null>(null);
const legacy=ref(false),visible=ref(true);
const runId=computed(()=>linkedRun(props.context.workspace,props.context.taskSelection));
watch([()=>props.context.workspaceKey,runId,()=>props.context.taskSelection],()=>{
 resultContext.value=null;selection.value=null;currentView.value=null;
});
function acceptContext(value:Row){
 if(value.task!==props.context.taskSelection)return;
 if(value.run&&value.run.id!==runId.value)return;
 resultContext.value=value;
}
function acceptSelection(value:Row|null){
 if(!value){selection.value=null;return;}
 if(selectionBelongs(value,runId.value,props.context.workspaceKey))selection.value=value;
}
function acceptView(value:Row){if(selectionBelongs(value,runId.value,props.context.workspaceKey))currentView.value=value;}
const presentation=computed<ModulePresentation>(()=>{
 const selected=currentView.value||selection.value?.record||{},result=resultContext.value?.result;
 const frequency=selected.field_context?.frequency_hz||selected.frequency_hz||result?.metadata?.configuration?.options?.field_frequency_hz;
 const frequencyText=selected.frequency_low_hz!=null?`${(selected.frequency_low_hz/1e6).toFixed(3)}—${(selected.frequency_high_hz/1e6).toFixed(3)} MHz`:frequency?frequency/1e6+' MHz':'频率见主图';
 const time=selected.field_context?.time_ns||selected.time_ns||selected.start_ns||result?.window_start_ns||result?.slices?.[0]?.time_ns;
 return {stage:'reconstruction',scope:frequencyText+' · '+(time?timestamp(time):'时刻见主图'),
  versionLabel:resultContext.value?.run?'历史版本 '+resultContext.value.run.id.slice(-8):'本项尚无结果'};
});
watch([presentation,visible],()=>{if(visible.value)emit('presentation',presentation.value);},{immediate:true});
onActivated(()=>visible.value=true);onDeactivated(()=>visible.value=false);
function selectTask(task:string){emit('task-change',task as DataTask);}
</script>
<template><div class="reconstruction-workspace">
 <div v-if="legacy" class="legacy-container"><button class="legacy-return" @click="legacy=false">返回当前实验</button><div class="legacy-results"><LegacyApp/></div></div>
 <CalculationWorkbench v-else ref="workbench" :task-selection="context.taskSelection" :workspace-runs="context.workspaceRuns" :workspace-key="context.workspaceKey" analysis-mode="reconstruction" @module="selectTask" @health="value=>emit('health',value)" @context="acceptContext" @selection="acceptSelection" @view="acceptView" @version="value=>emit('bind-version',value)" @legacy="legacy=true">
  <template #workspace-tools><ReconstructionContext :task="context.taskSelection" :context="resultContext" :selection="selection" :workspace="context.workspace" @navigate="stage=>emit('navigate',{stage,task:context.taskSelection})" @task="selectTask" @activities="workbench?.openActivities()" @evidence="identifier=>workbench?.showEvidence(identifier)" @settings="emit('edit-workspace')"/></template>
 </CalculationWorkbench>
</div></template>
