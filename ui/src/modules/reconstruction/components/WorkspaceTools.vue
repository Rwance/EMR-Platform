<script setup lang="ts">
/** 重建域上下文与导航；只发送版本引用，不替识别/预测域管理页面。 */
import {computed} from 'vue';
import type {Row} from '../../../shared/services/http';
import type {StageId} from '../../../shared/contracts/platform';
import {eligibleRecognitionEvidence} from '../../../shared/lib/experimentContext';
const props=defineProps<{task:string,context:Row|null,selection:Row|null,workspace:Readonly<Row>|null}>();
const emit=defineEmits<{activities:[],evidence:[identifier:string],navigate:[stage:StageId],task:[value:string],settings:[]}>();
const record=computed(()=>props.selection?.record||null);
const name=computed(()=>record.value?.short_label||record.value?.source_id||record.value?.track_id||
 (record.value?.record_kind==='SignalEvent'?'活动事件 '+record.value.record_id?.slice(-8):record.value?.channel_id?'所选信道':'尚未选择对象'));
</script>
<template><section class="workspace-tools" data-testid="workspace-tools"><div class="section-label">实验关联</div><p class="workspace-source">历史依据 <b>{{context?.run?.id.slice(-8)||'无对应版本'}}</b></p><h3>{{name}}</h3><p v-if="record">{{eligibleRecognitionEvidence(record)?'活动事件，尚未证明辐射源身份':'对象信息取自当前历史版本'}}</p><div class="workspace-actions"><button v-if="task==='occupancy'" @click="emit('activities')">选择活动事件</button><button v-if="record?.record_id" @click="emit('evidence',record.record_id)">查看原始证据</button></div><div class="workspace-actions"><button @click="emit('navigate','recognition')">识别与参数 →</button><button @click="emit('navigate','prediction')">基于此历史预测 →</button></div><div class="linked-results"><div class="section-label">本实验关联结果</div><button v-for="(label,kind) in {occupancy:'频谱占用',field:'无线电地图',trajectory:'定位轨迹'}" :key="kind" :class="{selected:task===kind}" @click="emit('task',kind)"><span>{{label}}</span><small>{{workspace?.runs?.[kind]?.slice(-8)||'尚未关联'}}</small></button></div><button class="workspace-settings-link" @click="emit('settings')">管理实验与关联版本</button></section></template>
