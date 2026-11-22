<script setup lang="ts">
/** 真实场强七步证据及分组范围；不在前端换算电平或执行插值。 */
import {type Row,timestamp} from '../../../shared/services/http';
defineProps<{workflow:Row}>();
</script>
<template>
<section class="field-workflow">
  <h3>本次场强融合对象与处理结果</h3>
  <p>测量位置来自接收设备采集坐标；目标定位坐标未用于场强测点。</p>
  <p>接收观测 {{workflow.receiver_count}} 条 · 可用估值 {{workflow.accepted_count}} 条 · 同条件分组 {{workflow.groups.length}} 组 · 有估值切片 {{workflow.supported_slice_count}} / {{workflow.slice_count}}</p>
  <p v-if="workflow.receiver_extent_lon_lat">接收位置范围：经度 {{workflow.receiver_extent_lon_lat[0]}} 至 {{workflow.receiver_extent_lon_lat[2]}}；纬度 {{workflow.receiver_extent_lon_lat[1]}} 至 {{workflow.receiver_extent_lon_lat[3]}}。各切片网格由其对应测点确定。</p>
  <p v-if="workflow.time_basis==='device_nominal_not_verified_utc'">{{workflow.time_alignment_policy==='filename_engineering'?'采用文件名工程时轴，DP保留条目相对偏移':'时间按设备名义时钟显示'}}，尚未核验绝对UTC同步；不同频率及带宽分别处理。</p>
  <p v-if="workflow.engineering_parameters">工程估计：理想匹配全向天线 {{workflow.engineering_parameters.antenna_gain_dbi}} dBi，阻抗 {{workflow.engineering_parameters.impedance_ohm}} Ω，线损 {{workflow.engineering_parameters.cable_loss_db}} dB，外置增益 {{workflow.engineering_parameters.receiver_gain_db}} dB。天线离地高假设 {{workflow.engineering_parameters.antenna_height_m}} m；真实空间高度和同步尚未核验。</p>
  <p v-if="workflow.height_fusion_policy==='engineering_common_agl'">当前将测点投影到共同假定1.5m离地高度层；未知地面高程差未补齐，空间高度仍为未知。</p>
  <p v-if="workflow.measurement_compatibility_verified===false">源2采用Welch平均功率；其他设备检波、极化与跨设备幅度一致性尚未确认，当前兼容性属于工程假设。</p>
  <p>{{workflow.conversion_formula}}</p>
  <p v-if="!workflow.supported_slice_count">当前测量条件未形成区域网格支撑。地图保留接收测点，无支撑区域不填色。</p>
  <details open><summary>绘图频率与观测范围</summary><div class="groups"><table><thead><tr><th>频率 / MHz</th><th>带宽 / kHz</th><th>设备</th><th>独立位置</th><th>原设备高度组 / m</th><th>实际记录时间</th></tr></thead><tbody><tr v-for="group in workflow.groups"><td>{{group.frequency_hz/1e6}}</td><td>{{group.bandwidth_hz/1e3}}</td><td>{{group.station_ids.join('、')}}</td><td>{{group.independent_position_count}}</td><td>{{group.engineering_height_stratum==='explicit_common_agl_projection_not_common_spatial_altitude'?'共同假定层':group.engineering_height_stratum??group.height_m}}<small> {{group.height_datum}}</small></td><td>{{timestamp(group.start_ns)}}<br>{{timestamp(group.end_ns)}}</td></tr></tbody></table></div></details>
  <details><summary>七步处理与支撑检查</summary><ol><li v-for="step in workflow.steps"><b>{{step.name}}</b>：{{step.detail}}</li></ol></details>
</section>
</template>
<style scoped>
.field-workflow{margin:18px 0;padding:18px;border:1px solid #c3d9db;border-radius:10px;background:#f5faf9}.field-workflow p,.field-workflow li{font-size:13px;line-height:1.8}.groups{max-height:330px;overflow:auto}summary{cursor:pointer;margin:10px 0}small{display:block;color:#637784}table{width:100%;font-size:12px}th,td{padding:9px;text-align:left;border-bottom:1px solid #dde8e8}
</style>
