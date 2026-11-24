<script setup lang="ts">
import {computed} from 'vue';
import {algorithmFor} from '../algorithmDescriptions';
import type {Row} from '../api';
const props=defineProps<{task:string,version?:string,event?:Row|null}>();
const route=computed(()=>algorithmFor(props.task,props.version||''));
</script>
<template><section class="recognition-algorithm" aria-label="算法与技术路线" data-testid="algorithm-route">
 <h4>算法与技术路线 <span>{{route.title}}</span></h4>
 <dl><dt>算法名称</dt><dd>{{route.name}}</dd><dt>处理流程</dt><dd class="algorithm-flow">{{route.flow}}</dd><dt>作用说明</dt><dd>{{route.role}}</dd></dl>
 <details><summary>输入、输出与适用范围</summary><p><b>当前版本：</b>{{version||'未选择'}}</p><p><b>输入：</b>{{route.input}}</p><p><b>输出：</b>{{route.output}}</p><p>{{route.note}}</p><p v-if="task==='signal'&&event?.modulation_model?.version">选中事件调制模型：{{event.modulation_model.version}}</p><p v-if="task==='signal'&&event?.signal_type_model?.version">选中事件类型模型：{{event.signal_type_model.version}}</p><p class="algorithm-source">代码依据：<br/><span v-for="path in route.sources" :key="path">{{path}}<br/></span></p></details>
</section></template>
