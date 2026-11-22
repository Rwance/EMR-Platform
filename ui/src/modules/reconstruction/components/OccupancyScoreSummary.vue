<script setup lang="ts">
/** 展示后端三项评分摘要和规范依据；不在浏览器计算占用度、误差或得分。 */
import type {Row} from '../../../shared/services/http';

defineProps<{summary:Row}>();
const statusLabels:Record<string,string>={
  calculated:'已计算', partial:'受限对照', pending_reference:'待基准对照',
  diagnostic_only:'仅诊断', pending_conditions:'待评分', invalid_reference:'基准不匹配',
};
function formatScore(value:number|null|undefined):string{
  return value==null?'—':value.toFixed(2);
}
</script>

<template>
  <section class="occupancy-score-summary" aria-labelledby="occupancy-score-title">
    <div class="score-heading">
      <h3 id="occupancy-score-title">比赛占用度评分</h3>
      <span>规范窗口 {{summary.scoring_window_s}} 秒 · 当前窗口 {{summary.observed_window_s??'未知'}} 秒</span>
    </div>
    <div class="score-cards">
      <article v-for="card in summary.cards" :key="card.key" :data-score-key="card.key" :data-score-status="card.status">
        <h4>{{card.title}}</h4>
        <div class="score-value">{{formatScore(card.value)}}<small v-if="card.value!=null">分</small></div>
        <span class="score-status" :class="card.status">{{statusLabels[card.status]||card.status}}</span>
        <p>{{card.explanation}}</p>
      </article>
    </div>
    <p class="score-formula">{{summary.formula}}</p>
    <p class="score-reference">{{summary.reference_notice}}</p>
    <p v-if="summary.rules_origin!=='run_snapshot'" class="score-reference">旧版本未保存规则快照，本摘要的规则说明来自当前配置；原评分结果未重算。</p>
    <details>
      <summary>评分依据与基准数量</summary>
      <p>{{summary.rule_source}} · {{summary.rule_version}}</p>
      <p>辐射源基准 {{summary.source_reference_count}} 项；频点基准 N={{summary.frequency_reference_count??'未提供'}}；误差达标频点 M={{summary.valid_frequency_count??'待比较'}}。</p>
      <p>信道评分：<span v-for="step in summary.rule_details.channel_error_steps" :key="step.error_limit">{{step.label}}；</span>其余0分。</p>
      <p>{{summary.rule_details.band_rule}}。</p>
      <p>占用判决：信号严格高于背景噪声 {{summary.rule_details.threshold_db}} dB。</p>
      <p>{{summary.rule_details.error_interpretation}}</p>
      <p>以上为规范原式分值，10分制换算未明确，不自行缩放。</p>
    </details>
  </section>
</template>

<style scoped>
.occupancy-score-summary{margin:20px 0;padding:22px;border:1px solid #b6d1d5;border-radius:14px;background:linear-gradient(130deg,#f2faf9,#f7fafc)}
.score-heading{display:flex;justify-content:space-between;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:16px}
.score-heading h3{margin:0;font-size:19px;color:#183b49}.score-heading>span{font-size:13px;color:#536f7a}
.score-cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
article{padding:20px;background:#fff;border:1px solid #dce7ea;border-radius:10px}
article:last-child{border-color:#8cbab8;background:#fafffe}h4{margin:0;font-size:15px;color:#244653}
.score-value{margin:12px 0 10px;color:#164e56;font-size:34px;font-weight:650;font-variant-numeric:tabular-nums}
.score-value small{font-size:13px;margin-left:7px;font-weight:400;color:#58717a}
.score-status{display:inline-block;padding:3px 9px;border-radius:12px;font-size:12px;background:#edf1f4;color:#526a76}
.score-status.calculated{background:#dff3ea;color:#226647}.score-status.partial,.score-status.invalid_reference{background:#fff1da;color:#84581c}
article p{font-size:13px;line-height:1.7;color:#576f79;margin:12px 0 0}
.score-formula{padding:12px 14px;background:#e6f2f1;border-radius:6px;font-size:14px;color:#204a51;line-height:1.7}
.score-reference{font-size:13px;line-height:1.7;color:#617680}details{font-size:13px;color:#536d79}summary{cursor:pointer;padding:5px 0}details p{line-height:1.7}
@media(max-width:1000px){.score-cards{grid-template-columns:1fr}.occupancy-score-summary{padding:16px}.score-value{font-size:29px}}
</style>
