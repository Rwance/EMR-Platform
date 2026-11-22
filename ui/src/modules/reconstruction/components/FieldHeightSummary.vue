<script setup lang="ts">
import type {Row} from '../../../shared/services/http';
defineProps<{result:Row}>();
</script>
<template><section class="field-height-summary">
  <h3>空间位置与高度条件</h3>
  <template v-if="result.height_readiness"><p>原设备高度有值 {{result.height_readiness.raw_altitude_present_count}} 条；三维接收位置已明确 {{result.height_readiness.resolved_receiver_position_count}} 条；空间高度未明确 {{result.height_readiness.unresolved_receiver_position_count}} 条。</p>
    <p>当前计算：按高度层分别进行二维插值，未计算层间三维体积。原设备海拔、天线离地高与ENU U坐标分别保存。</p></template>
  <p v-else>历史版本未保存三维高度核查结果，不能据已有二维图认定空间高度。</p>
  <div v-if="result.vertical_definition"><p>切片高度基准：ENU U（相对原点的上向坐标）；原点WGS84椭球高 {{result.origin_lon_lat_alt[2]}} m。显式层：{{result.vertical_definition.layer_heights_m.join('、')}} m。</p>
    <p>竖向范围 {{result.vertical_definition.region_z_min_m}}—{{result.vertical_definition.region_z_min_m+result.vertical_definition.region_height_m}} m；{{result.vertical_definition.definition_basis==='official'?'按所提供官方资料声明':'工程声明，竖向及评分定义尚待官方确认'}}。</p>
    <details><summary>高度定义依据</summary><p>原点：{{result.vertical_definition.origin_height_evidence}}</p><p>分层与评分：{{result.vertical_definition.definition_evidence}}</p></details>
  </div>
  <p v-else>当前为旧二维高度约定；图中高度字段可能表示天线离地高，不能当作统一空间高度。</p>
</section></template>
<style scoped>.field-height-summary{border-left:3px solid #629ca6;padding-left:15px;margin:18px 0;}</style>
