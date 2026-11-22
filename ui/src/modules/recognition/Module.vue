<script setup lang="ts">
/** 第二阶段独立UI入口；平台只提供实验引用，本域自行管理数据集/版本/event_key。 */
import {onActivated,onMounted} from 'vue';
import type {ModuleContext,ModulePresentation} from '../../shared/contracts/platform';
import RecognitionWorkspace from './components/RecognitionWorkspace.vue';
import './styles.css';
defineProps<{context:ModuleContext}>();
const emit=defineEmits<{presentation:[value:ModulePresentation]}>();
function present(){emit('presentation',{stage:'recognition',scope:'识别结果按数据集与实验版本管理',versionLabel:'独立业务结果视图'});}
onMounted(present);onActivated(present);
</script>
<template><RecognitionWorkspace :workspace-key="context.workspaceKey"/></template>
