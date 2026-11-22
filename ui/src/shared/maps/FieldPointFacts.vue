<script setup lang="ts">
/** 同一测点在地图和三维场景显示相同字段；未知高度、工程校准显式保留。 */
import {computed} from 'vue';
import {fieldPointRows} from './fieldScene';
import type {Row} from '../services/http';
const props=defineProps<{point:Row}>();
const entries=computed(()=>fieldPointRows(props.point));
</script>
<template>
 <div class="field-point-facts">
  <dl><template v-for="[label,value] in entries.slice(0,3)" :key="label"><dt>{{label}}</dt><dd :title="value">{{value}}</dd></template></dl>
  <p v-if="point.display_height_basis==='user_provisional'" class="point-height-note">显示高度 {{point.display_height_m}} m（用户暂定）· 原测量空间高度未核实</p>
  <p v-else class="point-height-note">{{entries[4][1]}} · AGL {{point.antenna_height_agl_m??'未知'}} m{{point.antenna_height_agl_basis==='engineering_assumed'?'（假设）':''}}</p>
  <details><summary>测量、换算与来源详情</summary><dl><template v-for="[label,value] in entries.slice(3)" :key="label"><dt>{{label}}</dt><dd :title="value">{{value}}</dd></template></dl></details>
 </div>
</template>
