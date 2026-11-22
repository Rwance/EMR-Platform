<script setup lang="ts">
/** 总平台实验引用编辑器；只保存版本ID，不操作业务算法或结果。 */
import PanelDrawer from '../shared/components/PanelDrawer.vue';
import {type Row} from '../shared/services/http';
import {dataTasks,dataTaskLabels} from '../shared/contracts/platform';
defineProps<{open:boolean,draft:{name:string,occupancy:string,field:string,trajectory:string},history:Row[],error:string,saving:boolean}>();
const emit=defineEmits<{close:[],save:[]}>();
</script>
<template><PanelDrawer :open="open" title="实验与结果关联" @close="emit('close')"><div class="experiment-editor"><p>工作区保存你明确选入的版本；跨会话关联仍待核实，不代表同源或可以叠图。</p><p v-if="error" role="alert">{{error}}</p><label>实验名称<input v-model="draft.name" maxlength="150"/></label><label v-for="task in dataTasks" :key="task">{{dataTaskLabels[task]}}版本<select :aria-label="dataTaskLabels[task]+'关联版本'" v-model="draft[task]"><option value="">尚未关联（不使用其他实验的最新结果）</option><option v-for="run in history.filter(row=>row.task==='raw_compute'&&row.config.task_kind===task)" :key="run.id" :value="run.id">{{run.config.name}} · {{run.id.slice(-8)}}</option></select></label><button :disabled="saving||!draft.name||![draft.occupancy,draft.field,draft.trajectory].some(Boolean)" @click="emit('save')">{{saving?'保存中…':'保存实验关联'}}</button></div></PanelDrawer></template>
