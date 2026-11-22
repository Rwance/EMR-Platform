<script setup lang="ts">
/** 冻结场图模型说明；显示后端统计，不执行物理或质量判定。 */
import {type Row,pct} from '../../../shared/services/http';
defineProps<{slice:Row}>();
</script>
<template>
<section v-if="slice?.model" class="model-summary">
  <h3>{{slice.model.algorithm==='matern_5_2_residual_gp'?'无线电地图模型':'空间估计基线'}}</h3>
  <p v-if="slice.model.algorithm==='matern_5_2_residual_gp'">{{slice.model.mean_model?.kind==='source_log_distance'?'传播均值＋残差高斯过程':'训练常数均值＋高斯过程'}} · Matérn 5/2 · {{slice.model.training_point_count}} 个独立位置</p>
  <p>测量支撑估计 {{pct(slice.measurement_supported_fraction)}} · 模型外推 {{pct(slice.model_extrapolated_fraction)}} · 返回估值 {{pct(slice.supported_fraction)}}</p>
  <p>外推比例与适用状态单独标注，颜色只表示数值。条件标准差尚非现场置信区间。</p>
  <p v-if="slice.model.measurement_uncertainty_basis?.includes('engineering_initialization_unverified')">部分测量未提供标准不确定度，使用已记录的工程初值。</p>
  <details><summary>查看模型、先验与参数来源</summary><pre>{{JSON.stringify(slice.model,null,2)}}</pre></details>
</section>
</template>
<style scoped>
.model-summary{padding:16px;border:1px solid #b9d2d7;background:#f5fafb;border-radius:8px;margin:14px 0}.model-summary p{font-size:13px;line-height:1.7}pre{max-height:300px;overflow:auto;white-space:pre-wrap}
</style>
