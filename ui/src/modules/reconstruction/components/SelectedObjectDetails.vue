<script setup lang="ts">
/** 选中对象的真实字段；缺失误差、高度、速度与身份不作推断。 */
import { computed } from 'vue';
import { pct, timestamp, type Row } from '../../../shared/services/http';
import {fieldPointRows} from '../../../shared/maps/fieldScene';
const props = defineProps<{
    object: Row | null;
    kind: string;
}>();
const entries = computed(() => {
    const object = props.object;
    if (!object)
        return [];
    const rows: [
        string,
        unknown
    ][] = [];
    if(props.kind==='field'&&object.grid_i===undefined)return fieldPointRows(object);
    const add = (label: string, value: unknown) => { if (value !== undefined && value !== null && value !== '')
        rows.push([label, value]); };
    if (props.kind === 'occupancy' && object.occupied_s !== undefined) {
        add('测站', object.station_id);
        add('信道', object.frequency_low_hz / 1e6 + '—' + object.frequency_high_hz / 1e6 + ' MHz');
        add('占用 / 有效', object.occupied_s + ' / ' + object.valid_s + ' s');
        add('有效观测内占用率', pct(object.channel_occupancy_ratio));
        add('统计窗口', object.window_s + ' s');
        add('窗口覆盖率', pct(object.observation_coverage_ratio));
    }
    else if (object.grid_i !== undefined) {
        add('网格', object.grid_i + ', ' + object.grid_j);
        add('坐标 / m', object.query_position_enu_m?.map((value: any) => value ?? '未知').join(', '));
        add('场强', object.value_dbv_per_m == null ? '无有效值' : Number(object.value_dbv_per_m).toFixed(3) + ' dBV/m');
        add('适用状态', object.state_label || ({ 0: '无有效值', 1: '测量位置后验', 2: '测量支撑估计', 3: '模型外推' } as Row)[object.field_state] || (object.supported ? '有测量支撑' : '无有效支撑'));
        add('支撑点数', object.support_count);
        add('最近距离', object.nearest_m == null ? null : Number(object.nearest_m).toFixed(1) + ' m');
        add('时刻', timestamp(object.time_ns));
    }
    else {
        add('记录编号', object.record_id || object.observation_id);
        add('判决状态', ({ OCCUPIED: '占用', IDLE: '空闲', INVALID: '不可判', UNOBSERVED: '未观测' } as Row)[object.state]);
        add('区间开始', object.start_ns ? timestamp(object.start_ns) : null);
        add('区间结束', object.end_ns ? timestamp(object.end_ns) : null);
        add('轨迹', object.track_id);
        add('分段', object.segment_id);
        add('设备', object.station_id);
        add('时刻', object.time_ns ? timestamp(object.time_ns) : null);
        add('坐标 / m', (object.position_enu_m || object.position_m)?.map((value: any) => value == null ? '未知' : Number(value).toFixed(2)).join(', '));
        if (object.longitude_deg != null)
            add('接收经纬度', object.longitude_deg + ', ' + object.latitude_deg);
        add('场强', object.field_dbv_per_m == null ? null : Number(object.field_dbv_per_m).toFixed(3) + ' dBV/m');
        add('原始接收量', object.value == null ? null : object.value + ' ' + object.unit);
        add('辐射源',object.source_id);
        add('身份', ({ candidate: '候选，未确认', ambiguous: '身份歧义', confirmed: '已确认',external_confirmed:'外部依据已确认' } as Row)[object.fix_identity_state] || object.fix_identity_state);
        add('点类型', object.point_label || ({disabled_no_validated_covariance:'原始定位（无可信协方差，未滤波）',filtered_with_provided_covariance:'按所提供协方差滤波'} as Row)[object.filter_state] || object.filter_state);
        add('关联定位', object.location_fix_id);
        add('天线离地高', object.antenna_height_agl_m == null ? null : object.antenna_height_agl_m + ' m（' + (object.antenna_height_agl_basis === 'engineering_assumed' ? '工程假设' : object.antenna_height_agl_basis || '依据待核验') + '）');
        add('校准依据', object.calibration_basis === 'engineering_assumed' ? '工程假设' : object.calibration_basis);
        add('时间依据', object.relative_time_only ? '相对时序；绝对时刻未核验' : ({device_epoch_milliseconds_nominal:'设备名义时钟，绝对同步未核验',filename_Asia_Shanghai_engineering:'文件名工程时轴，同步未核验'} as Row)[object.time_basis]||object.time_basis);
        add('定位误差', object.position_error_m == null ? null : object.position_error_m + ' m');
        add('高度', object.verified_height_m == null ? null : object.verified_height_m + ' m');
    }
    add('质量位', object.quality);
    return rows;
});
const identifierLabels=new Set(['记录编号','轨迹','分段','关联定位']);
function displayValue(label:string,value:unknown){
 const content=String(value);
 return identifierLabels.has(label)&&content.length>24?content.slice(0,8)+'…'+content.slice(-8):content;
}
</script>
<template>
  <div class="object-details">
    <dl v-if="object">
      <template v-for="([label,value]) in entries" :key="label">
        <dt>
          {{label}}
        </dt>
        <dd :title="String(value)">
          {{displayValue(label,value)}}
        </dd>
      </template>
    </dl>
    <p v-else>
      点击图上的测点、网格或轨迹点查看详情。
    </p>
  </div>
</template>
