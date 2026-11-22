<script setup lang="ts">
/** 第三阶段独立UI入口；只消费公开历史版本引用，不导入第一阶段UI代码。 */
import {onActivated,onMounted} from 'vue';
import type {ModuleContext,ModulePresentation,DataTask} from '../../shared/contracts/platform';
import PredictionWorkspace from './components/PredictionWorkspace.vue';
import './styles.css';
defineProps<{context:ModuleContext}>();
const emit=defineEmits<{presentation:[value:ModulePresentation],'task-change':[value:DataTask]}>();
function present(){emit('presentation',{stage:'prediction',scope:'历史输入 → 未来1～5分钟',versionLabel:'独立业务结果视图'});}
onMounted(present);onActivated(present);
</script>
<template><PredictionWorkspace :task="context.taskSelection" :workspace-key="context.workspaceKey" :workspace-runs="context.workspaceRuns" @module="value=>emit('task-change',value as DataTask)"/></template>
