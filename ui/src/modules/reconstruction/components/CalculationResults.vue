<script setup lang="ts">
/** 主图、点位卡片与分析面板。只读取已发布结果，不在浏览器重算算法或评分。 */
import { computed, shallowRef, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import * as echarts from 'echarts';
import { rasterPixels, gridIndexAt, contourSegments, jointFieldColorLimits,DEFAULT_STANDARD_DEVIATION_LIMITS_DB } from '../../../shared/maps/fieldDisplay';
import { api, type Row, fmt, pct, timestamp } from '../api';
import { readRecordPages, ObsoleteResultRequest, compareNanoseconds, boundedPlayback, metricBounds, placePointCards, timelineRecords,hasConfirmedIdentity } from '../../../shared/lib/resultNavigation';
import FieldHeightSummary from './FieldHeightSummary.vue';
import FieldModelSummary from './FieldModelSummary.vue';
import OccupancyScoreSummary from './OccupancyScoreSummary.vue';
import FieldWorkflowSummary from './FieldWorkflowSummary.vue';
import SelectedObjectDetails from './SelectedObjectDetails.vue';
import PanelDrawer from '../../../shared/components/PanelDrawer.vue';
import GeographicScene,{type MapFieldRaster} from '../../../shared/maps/GeographicScene.vue';
import {isGeographicOrigin,type Origin} from '../../../shared/maps/geographicDisplay';
import {initialSceneMode, updateDisplayLocation, DISPLAY_PREFERENCES_VERSION} from '../../../shared/lib/workspaceLocation';
import ThreeDimensionalFieldScene from '../../../shared/maps/ThreeDimensionalFieldScene.vue';
import FieldPlayback from './FieldPlayback.vue';
import {sameFieldFrame,nearbyPublishedGrid,fieldMeasurementPoints} from '../../../shared/maps/fieldScene';
const props = defineProps<{
    result: Row;
    runId: string;
    taskKind: string;
    workspaceKey?:string;
}>();
const sceneMode=ref<string>(isGeographicOrigin(props.result.origin_lon_lat_alt)?'geographic':'local');
const geographicScene=ref<InstanceType<typeof GeographicScene>|null>(null);
const geographicRaster=shallowRef<MapFieldRaster|null>(null);
const volumeLayers=shallowRef<MapFieldRaster[]>([]);
const volumeScene=ref<InstanceType<typeof ThreeDimensionalFieldScene>|null>(null);
const geographicAvailable=computed(()=>isGeographicOrigin(props.result.origin_lon_lat_alt));
const emit = defineEmits<{
    revised: [
        identifier: string
    ];
    versions: [];
    selection: [context:Row];
    view: [context:Row];
}>();
echarts.registerTheme('situation', {
    backgroundColor: 'transparent', color: ['#50dbed', '#a8bfff', '#f6bc78', '#87ddb2'], textStyle: { color: '#b5cadb' },
    title: { textStyle: { color: '#e0eef8' }, subtextStyle: { color: '#91a9bf' } }, legend: { textStyle: { color: '#bed1df' } },
    tooltip: { backgroundColor: '#10283e', borderColor: '#355675', textStyle: { color: '#e3f2fc' } },
    valueAxis: { axisLine: { lineStyle: { color: '#62829d' } }, axisLabel: { color: '#a7bed2' }, splitLine: { lineStyle: { color: '#1c354b' } } },
    categoryAxis: { axisLine: { lineStyle: { color: '#62829d' } }, axisLabel: { color: '#a7bed2' }, splitLine: { lineStyle: { color: '#1c354b' } } },
    visualMap: { textStyle: { color: '#c2d6e7' } }, dataZoom: { borderColor: '#36546d', fillerColor: 'rgba(55,172,198,.18)', textStyle: { color: '#aac1d5' } }
});
const chartElement = ref<HTMLElement | null>(null), spectrumElement = ref<HTMLElement | null>(null), frequencyElement = ref<HTMLElement | null>(null), spatialContainer = ref<HTMLElement | null>(null);
const records = ref<Row[]>([]), totalRecords = ref(0), events = ref<Row[]>([]), recordsLoading = ref(false), error = ref('');
const selectedObject = ref<Row | null>(null), evidence = ref<Row | null>(null), evidenceId = ref(''), detailPanel = ref('');
const identitySource = ref(''), identityReason = ref(''), recordSearch = ref('');
const fieldCell = ref<Row | null>(null), fieldProfile = ref<Row | null>(null), fieldHovered = ref<Row | null>(null);
const fieldLayerMode = ref('values'), fieldScaleMode = ref('run'), fieldSmooth = ref(true), fieldContours = ref(true), fieldMeasurements = ref(true);
const spectrumTime = ref(''), frequencyGrid = ref(''), frequencyRows = ref<Row[]>([]), selectedLayer = ref('all'), fieldFrequency = ref('all');
const selectedStation = ref('');
const sliceIndex = ref(0), channel = ref(''), elapsedSeconds = ref(0), playing = ref(false), playbackSpeed = ref(1), showWholeWindow = ref(false);
const scaleBar=ref({width:0,label:''});
const pinnedPoints = ref<Row[]>([]), cardPositions = ref<Row[]>([]), zoomState = ref([{ start: 0, end: 100 }, { start: 0, end: 100 }]);
let chart: echarts.ECharts | undefined, spectrum: echarts.ECharts | undefined, frequencyChart: echarts.ECharts | undefined;
let playTimer: ReturnType<typeof setInterval> | undefined, resizeObserver: ResizeObserver | undefined;
let generation = 0, fieldRenderGeneration = 0, spectrumGeneration = 0, frequencyGeneration = 0, recordGeneration = 0, evidenceGeneration = 0, destroyed = false;
let spatialSceneReady=false;
const fieldRenderPending=ref(false),fieldReplayGap=ref(false);
let sceneRenderRequest=0;
let fieldMouseMove: ((event: any) => void) | null = null;
const arrayCache = new Map<string, Promise<Row>>();
const viewStorageKey = 'situation_view_' + props.taskKind + '_' + props.runId;
function savedPreferences(): Row { try {
    return JSON.parse(sessionStorage.getItem(viewStorageKey) || '{}');
}
catch {
    return {};
} }
type FieldSlice = Row & {
    x_min_m: number;
    y_min_m: number;
    grid_size_m: number;
    shape: number[];
};
const selectedFieldSlice = computed<FieldSlice | undefined>(() => props.result.slices?.[sliceIndex.value]);
const weakFieldGeometry = computed(() => !!selectedFieldSlice.value &&
    (selectedFieldSlice.value.measurement_positions_m?.length < 3 || !selectedFieldSlice.value.measurement_supported_fraction));
const measurementColorLimits=computed(()=>{
    const profile=fieldProfile.value;if(!profile)return [];
    return fieldScaleMode.value==='absolute'?profile.configuration.absolute_limits_dbv_per_m:
        jointFieldColorLimits(profile.run_limits_dbv_per_m,(props.result.slices||[]).flatMap((slice:Row)=>slice.measurement_values_dbv_per_m||[]),profile.configuration.color_limit_step_db);
});
const fieldVisibleLimits = computed(() => fieldLayerMode.value === 'state' ? [] : fieldLayerMode.value === 'latent_standard_deviation_db' ?
    selectedFieldSlice.value?.model?.configuration?.gp?.standard_deviation_color_limits_db || DEFAULT_STANDARD_DEVIATION_LIMITS_DB :measurementColorLimits.value);
const fieldSliceStatistics = computed(() => fieldProfile.value?.slice_statistics?.find((row: Row) => row.slice_id === selectedFieldSlice.value?.slice_id));
const heightLayers = computed(() => [...new Set((props.result.slices || []).filter((slice: Row) => slice.layer_z_m != null).map((slice: Row) => String(slice.layer_z_m)))]);
const fieldFrequencies = computed(() => [...new Set((props.result.slices || []).map((slice: Row) => String(slice.frequency_hz)))]);
const visibleFieldSlices = computed(() => (props.result.slices || []).map((slice: Row, index: number) => ({ slice, index })).filter((item: Row) => (selectedLayer.value === 'all' || String(item.slice.layer_z_m) === selectedLayer.value) && (fieldFrequency.value === 'all' || String(item.slice.frequency_hz) === fieldFrequency.value)));
const orderedSummaries = computed<Row[]>(() => [...(props.result.summaries || [])].sort((left, right) => left.frequency_low_hz - right.frequency_low_hz || String(left.station_id).localeCompare(String(right.station_id))));
const visibleSummaries = computed(() => orderedSummaries.value.filter(summary => (!channel.value || summary.channel_id === channel.value) && (!selectedStation.value || summary.station_id === selectedStation.value)));
const selectedSummary = computed(() => visibleSummaries.value[0]);
function selectSummary(summary: Row) {
    selectedStation.value=summary.station_id;channel.value=summary.channel_id;
    const matchingGrid=props.result.point_statistics?.find((grid:Row)=>grid.station_id===summary.station_id&&
      (grid.frequency_low_hz==null||summary.frequency_low_hz>=grid.frequency_low_hz)&&
      (grid.frequency_high_hz==null||summary.frequency_high_hz<=grid.frequency_high_hz));
    if(matchingGrid)frequencyGrid.value=matchingGrid.grid_id;
}
const origin = computed(() => props.result.origin_lon_lat_alt);
const coordinateDescription = computed(() => origin.value ? '本地米制坐标 · 原点 lon ' + origin.value[0] + ', lat ' + origin.value[1] + ' · 高程基准见详情' : '原始米制坐标 · 原点与投影基准未声明；按原值显示');
const timeRecords = computed(() => records.value.filter(row => row.time_ns || row.start_ns));
const earliestNs = computed(() => timeRecords.value.length ? timeRecords.value.reduce((minimum, row) => BigInt(row.time_ns || row.start_ns) < minimum ? BigInt(row.time_ns || row.start_ns) : minimum, BigInt(timeRecords.value[0].time_ns || timeRecords.value[0].start_ns)) : 0n);
const latestNs = computed(() => timeRecords.value.length ? timeRecords.value.reduce((maximum, row) => BigInt(row.time_ns || row.end_ns) > maximum ? BigInt(row.time_ns || row.end_ns) : maximum, BigInt(timeRecords.value[0].time_ns || timeRecords.value[0].end_ns)) : 0n);
const duration = computed(() => Number(latestNs.value - earliestNs.value) / 1e9);
const playbackNs = computed(() => earliestNs.value + BigInt(Math.round(elapsedSeconds.value * 1e9)));
const visiblePointRecords = computed(() => records.value.filter(row => Array.isArray(row.position_m) && row.position_m.length >= 2 && row.position_m.slice(0, 2).every(Number.isFinite)));
const fieldPoints = computed<Row[]>(() => {
    const slice = selectedFieldSlice.value;
    if (!slice)
        return [];
    return fieldMeasurementPoints([{geometry:slice}],records.value).map(point=>({...point,
        nearby_grid:geographicRaster.value?.geometry.slice_id===slice.slice_id?nearbyPublishedGrid(point.position_m,geographicRaster.value):null}));
});
const volumePoints=computed<Row[]>(()=>{
 const layers=volumeLayers.value.length?volumeLayers.value:geographicRaster.value?[geographicRaster.value]:[];
 return fieldMeasurementPoints(layers,records.value).map(point=>({...point,
  nearby_grid:nearbyPublishedGrid(point.position_m,layers.find(layer=>layer.geometry.slice_id===point.field_context.slice_id))}));
});
const geographicPoints=computed<Row[]>(()=>props.taskKind==='field'?(selectedFieldSlice.value?fieldPoints.value:records.value.filter(row=>Number.isFinite(row.longitude_deg)&&Number.isFinite(row.latitude_deg))):visiblePointRecords.value.map((record,index)=>({...record,short_label:'P'+(index+1)})));
const searchableRecords = computed(() => records.value.filter(row => !recordSearch.value || JSON.stringify([row.record_id, row.observation_id, row.station_id, row.track_id, row.time_ns]).includes(recordSearch.value)));
const tableOffset = ref(0), tablePageSize = 50;
const analysisTab = ref(props.taskKind === 'occupancy' ? 'channels' : props.taskKind === 'field' ? 'field' : 'records');
function openAnalysis(tab: string) { analysisTab.value = tab; detailPanel.value = 'analysis'; if (tab === 'events')
    void loadEvents().catch(fail); }
const tableRecords = computed(() => searchableRecords.value.slice(tableOffset.value, tableOffset.value + tablePageSize));
const scoreNames: Row = { engineering_estimate_unverified: '工程估计 · 现场精度未验证', unverified_no_reference: '待独立基准对照', invalid_reference: '参考不匹配', diagnostic_unscaled: '已比较 · 官方缩放待确认', fixed_reference_evaluated: '已计算指定参考点分项', height_definition_pending_official: '官方高度 / 取值待确认' };
const stateNames: Row = { OCCUPIED: '占用', IDLE: '空闲', INVALID: '不可判', UNOBSERVED: '未观测' };
const stateColors: Row = { OCCUPIED: '#44d7e8', IDLE: '#487897', INVALID: '#e9ae66', UNOBSERVED: '#24384b' };
function sliceHeight(slice: Row) {
    if (slice.layer_z_m != null)
        return 'ENU U=' + slice.layer_z_m + ' m';
    if(sceneMode.value==='volume')return '测量高度待核实 · 三维显示采用暂定高度';
    if (slice.calibration_basis === 'engineering_assumed')
        return '假定离地高 ' + slice.height_m + ' m · 空间高度未知';
    return '高度 ' + slice.height_m + ' m / ' + (slice.height_datum || '基准未明确');
}
function missingFieldReason(value: string | null) { return ({ missing_height_slice: '该高度无切片', unsupported_cell_or_point: '无有效支撑', ambiguous_height_slice: '高度切片有歧义', missing_slice: '无切片', unsupported_cell: '无有效支撑', ambiguous_slice: '切片有歧义' } as Row)[value || ''] || value || '有效'; }
function fail(reason: unknown) { if (!(reason instanceof ObsoleteResultRequest) && !destroyed)
    error.value = String(reason); }
async function array(reference: Row): Promise<Row> {
    const key = props.runId + ':' + reference.uri + ':' + reference.sha256;
    if (!arrayCache.has(key))
        arrayCache.set(key, api('/compute/runs/' + props.runId + '/arrays?' + new URLSearchParams({ uri: reference.uri, checksum: reference.sha256 })).catch(reason => { arrayCache.delete(key); throw reason; }));
    return arrayCache.get(key)!;
}
async function fetchRecords(kind: string, extra: Row = {}, isCurrent = () => !destroyed) {
    const runId = props.runId;
    return readRecordPages(offset => api('/compute/runs/' + runId + '/records?' + new URLSearchParams({ kind, offset: String(offset), limit: '200', ...extra })), () => isCurrent() && !destroyed && runId === props.runId);
}
async function loadRecords() {
    const request = ++recordGeneration, runId = props.runId;
    recordsLoading.value = true;
    try {
        const fieldKind = props.result.readiness?.accepted_field_count === 0 ? 'ReceiverFieldObservation' : 'CalibratedFieldObservation';
        const kind = props.taskKind === 'trajectory' ? 'TrackPoint' : props.taskKind === 'field' ? fieldKind : 'OccupancyDecision';
        const rows = await fetchRecords(kind, props.taskKind === 'occupancy' && channel.value ? { channel_id: channel.value } : {}, () => request === recordGeneration);
        if (request !== recordGeneration || runId !== props.runId)
            return;
        records.value = (props.taskKind === 'occupancy' && selectedStation.value ? rows.filter(row => row.station_id === selectedStation.value) : rows).sort((left, right) => compareNanoseconds(left.time_ns || left.start_ns || '0', right.time_ns || right.start_ns || '0'));
        totalRecords.value = records.value.length;
        tableOffset.value = 0;
        if (props.taskKind === 'trajectory')
            elapsedSeconds.value = duration.value;
        await nextTick();
        await render();
    }
    finally {
        if (request === recordGeneration)
            recordsLoading.value = false;
    }
}
function pointTooltip(record: Row) { return (record.short_label || record.record_id?.slice(-8) || '观测点') + '\n' + (record.time_ns ? timestamp(record.time_ns) : '采集时刻见证据') + '\n' + (record.field_dbv_per_m != null ? record.field_dbv_per_m.toFixed(3) + ' dBV/m' : record.source_id || '身份未确认'); }
function selectPoint(record: Row) { selectedObject.value = record; evidenceId.value = record.record_id || record.observation_id || ''; evidence.value = null; updateCards(); }
function pointKey(record: Row) { return record.record_id || record.observation_id || record.display_key; }
function closeCard(record: Row) { pinnedPoints.value = pinnedPoints.value.filter(point => pointKey(point) !== pointKey(record)); if (selectedObject.value && pointKey(selectedObject.value) === pointKey(record))
    selectedObject.value = null; updateCards(); }
function pinSelected() {
    const point = selectedObject.value;
    if (!point?.position_m)
        return;
    if (pinnedPoints.value.some(row => pointKey(row) === pointKey(point)))
        return;
    if (pinnedPoints.value.length >= 3)
        pinnedPoints.value.shift();
    pinnedPoints.value.push(point);
    updateCards();
}
function updateCards() {
    if (!chart || !spatialContainer.value||!spatialSceneReady){scaleBar.value={width:0,label:''};cardPositions.value=[];return;}
    const width = spatialContainer.value.clientWidth, height = spatialContainer.value.clientHeight;
    const first=chart.convertFromPixel({xAxisIndex:0,yAxisIndex:0},[80,60]) as unknown as number[];
    const second=chart.convertFromPixel({xAxisIndex:0,yAxisIndex:0},[180,60]) as unknown as number[];
    const span=Math.abs(second[0]-first[0]);
    if(Number.isFinite(span)&&span>0){const exponent=10**Math.floor(Math.log10(span));const leading=span/exponent;const length=(leading>=5?5:leading>=2?2:1)*exponent;scaleBar.value={width:100*length/span,label:length>=1000?length/1000+' km':Number(length.toPrecision(3))+' m'};}

    const chosen = [...pinnedPoints.value];
    if (selectedObject.value?.position_m && !chosen.some(point => pointKey(point) === pointKey(selectedObject.value!)))
        chosen.push(selectedObject.value);
    const points = chosen.filter(point=>props.taskKind!=='trajectory'||!point.time_ns||BigInt(point.time_ns)<=playbackNs.value).map(point => ({ point, pixel: chart!.convertToPixel({ xAxisIndex: 0, yAxisIndex: 0 }, point.position_m) as unknown as number[] })).filter(item => item.pixel?.every(Number.isFinite) && item.pixel[0] >= 0 && item.pixel[0] <= width && item.pixel[1] >= 0 && item.pixel[1] <= height);
    const positions = placePointCards(points.map(item => ({ x: item.pixel[0], y: item.pixel[1] })), width, height);
    cardPositions.value = points.map((item, index) => ({ ...positions[index], anchor: item.pixel, record: item.point }));
}
function spatialZoomOptions() { return zoomState.value.map((state, index) => ({ type: 'inside', ...(index === 0 ? { xAxisIndex: 0 } : { yAxisIndex: 0 }), filterMode: 'none', ...state })); }
function resetView() { if(sceneMode.value==='volume'){volumeScene.value?.resetView();return;}if(sceneMode.value==='geographic'){geographicScene.value?.resetView();return;}zoomState.value = [{ start: 0, end: 100 }, { start: 0, end: 100 }]; void render().catch(fail); }
/** 地图点击还原原网格索引；不在前端计算场强或支撑。 */
async function queryGeographicCell(position:number[]){
 const slice=selectedFieldSlice.value;if(!slice)return;
 const indices=gridIndexAt(position[0],position[1],slice);if(!indices)return;
 const runId=props.runId,selectedSlice=sliceIndex.value;
 const value=await api('/compute/runs/'+runId+'/field-support?'+new URLSearchParams({slice_index:String(selectedSlice),grid_i:String(indices[0]),grid_j:String(indices[1])}));
 if(destroyed||runId!==props.runId||selectedSlice!==sliceIndex.value)return;
 fieldCell.value=value;evidenceId.value='';selectedObject.value={...value,position_m:value.query_position_enu_m?.slice(0,2),field_dbv_per_m:value.value_dbv_per_m,display_key:'grid:'+value.grid_i+','+value.grid_j,short_label:'格 '+value.grid_i+','+value.grid_j};
}
function hoverGeographicCell(position:number[]){
 const raster=geographicRaster.value,slice=selectedFieldSlice.value;if(!raster||!slice)return;
 const indices=gridIndexAt(position[0],position[1],slice);if(!indices){fieldHovered.value=null;return;}
 fieldHovered.value={east_m:position[0],north_m:position[1],grid_i:indices[0],grid_j:indices[1],value:raster.values[Math.floor(indices[1]/raster.stride)]?.[Math.floor(indices[0]/raster.stride)]??null,unit:raster.unit,stride:raster.stride};
}
/** 只读取已发布的支撑mask，以网格中心过渡提取边界，不以颜色判断支撑或扩大有效域。 */
async function supportBoundaryFor(slice:Row){
 const reference=slice.array_references.measurement_supported_mask||slice.array_references.valid_mask;
 if(!reference)return [];
 const response=await array(reference);
 if(response.stride!==1)return [];
 const mask=response.values.map((row:unknown[])=>row.map(value=>value===true||value===1?1:0));
 return contourSegments(mask,[.5],slice as any);
}
/** 仅加载当前时刻/频率/测量定义一致的已计算高度层，不合并异时或异频地图。 */
async function loadVolumeLayers(request:number){
 const current=selectedFieldSlice.value,raster=geographicRaster.value,profile=fieldProfile.value;
 if(!current||!raster||!profile)return;
 volumeLayers.value=[raster];
 const loaded=[raster];
 for(const [index,slice] of (props.result.slices||[]).entries()){
  if(slice.slice_id===current.slice_id||!sameFieldFrame(current,slice))continue;
  const fieldName=slice.array_references[fieldLayerMode.value]?fieldLayerMode.value:'values';
  const response=await array(slice.array_references[fieldName]);
  if(destroyed||request!==fieldRenderGeneration||sceneMode.value!=='volume')return;
  const limits=fieldName==='latent_standard_deviation_db'?(slice.model?.configuration?.gp?.standard_deviation_color_limits_db||raster.limits):raster.limits;
  const texture=rasterPixels(response.values,limits,profile.configuration,fieldSmooth.value,fieldName==='state');
  const image=document.createElement('canvas');image.width=texture.width;image.height=texture.height;
  image.getContext('2d')!.putImageData(new ImageData(texture.pixels,texture.width,texture.height),0,0);
  const levels=Array.from({length:profile.configuration.contour_intervals-1},(_,level)=>limits[0]+(level+1)*(limits[1]-limits[0])/profile.configuration.contour_intervals);
  const lines=fieldContours.value&&fieldName!=='state'&&response.stride===1?contourSegments(response.values,levels,slice):[];
  const supportBoundary=await supportBoundaryFor(slice);
  const stateValues=slice.array_references.state?(await array(slice.array_references.state)).values:undefined;
  if(destroyed||request!==fieldRenderGeneration||sceneMode.value!=='volume')return;
  loaded.push({...raster,image,geometry:{...slice,display_slice_index:index},limits,values:response.values,stride:response.stride,lines,supportBoundary,stateValues});
 }
 if(request===fieldRenderGeneration&&!destroyed)volumeLayers.value=loaded;
}
async function queryVolumeCell(value:{position:number[],sliceIndex:number}){
 if(value.sliceIndex!==sliceIndex.value){sliceIndex.value=value.sliceIndex;await nextTick();}
 await queryGeographicCell(value.position);
}
function downloadFieldMap() { if (!chart)
    return; const link = document.createElement('a'); link.href = chart.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#0b1b2b' }); link.download = '场强地图_' + props.runId + '_' + sliceIndex.value + '_' + fieldLayerMode.value + '.png'; link.click(); }
/** 按模块分派绘图；重绘只使用已有结果与数组缓存。 */
async function render() {
    await nextTick();
    if (!chartElement.value || destroyed)
        return;
    chart = chart || echarts.init(chartElement.value, 'situation');
    if (props.taskKind === 'field'){
        const current=++sceneRenderRequest;fieldRenderPending.value=true;
        try{await renderFieldScene(chart);}finally{if(current===sceneRenderRequest)fieldRenderPending.value=false;}
    }
    else if (props.taskKind === 'trajectory')
        renderTrajectoryScene(chart);
    else
        renderOccupancyTimeline(chart);
    chart.off('datazoom');
    chart.on('datazoom', () => {
        const options = chart!.getOption() as Row;
        zoomState.value = (options.dataZoom || []).map((zoom: Row) => ({ start: zoom.start, end: zoom.end }));
        updateCards();
    });
    chart.resize();
    updateCards();
}
/** 复用既有色彩、透明掩膜、等值线及支撑查询，不扩展网格有效域。 */
async function renderFieldScene(activeChart: echarts.ECharts) {
    const request = ++fieldRenderGeneration, runId = props.runId;
    const slice = selectedFieldSlice.value;
    if (!slice) {
        spatialSceneReady=false;activeChart.clear();
        return;
    }
    if (!fieldProfile.value || fieldProfile.value.run_id !== runId) {
        const profile = await api('/compute/runs/' + runId + '/field-display');
        if (request !== fieldRenderGeneration || runId !== props.runId)
            return;
        fieldProfile.value = { ...profile, run_id: runId };
    }
    const profile = fieldProfile.value!, configuration = profile.configuration;
    const fieldArrayName = slice.array_references[fieldLayerMode.value] ? fieldLayerMode.value : 'values';
    const response = await array(slice.array_references[fieldArrayName]);
    if (request !== fieldRenderGeneration || runId !== props.runId)
        return;
    const measurementLimits=measurementColorLimits.value;
    let limits = measurementLimits;
    if (fieldArrayName === 'latent_standard_deviation_db')
        limits = slice.model?.configuration?.gp?.standard_deviation_color_limits_db || DEFAULT_STANDARD_DEVIATION_LIMITS_DB;
    const categorical = fieldArrayName === 'state';
    const unit = fieldArrayName === 'values' ? 'dBV/m' : fieldArrayName === 'state' ? '适用状态' : 'dB';
    const raster = rasterPixels(response.values, limits, configuration, fieldSmooth.value, categorical);
    const image = document.createElement('canvas');
    image.width = raster.width;
    image.height = raster.height;
    image.getContext('2d')!.putImageData(new ImageData(raster.pixels, raster.width, raster.height), 0, 0);
    const eastSpanM = slice.shape[1] * slice.grid_size_m, northSpanM = slice.shape[0] * slice.grid_size_m;
    const pixelsPerMeter = Math.min((activeChart.getWidth() - 175) / eastSpanM, (activeChart.getHeight() - 125) / northSpanM);
    const plotWidthPx = eastSpanM * pixelsPerMeter, plotHeightPx = northSpanM * pixelsPerMeter;
    const plotLeftPx = Math.max(70, (activeChart.getWidth() - plotWidthPx - 115) / 2), plotTopPx = 45;
    const levels = Array.from({ length: configuration.contour_intervals - 1 }, (_, index) => limits[0] + (index + 1) * (limits[1] - limits[0]) / configuration.contour_intervals);
    const lines = fieldContours.value && !categorical && response.stride === 1 ? contourSegments(response.values, levels, slice) : [];
    const supportBoundary=await supportBoundaryFor(slice);
    const stateValues=slice.array_references.state?(await array(slice.array_references.state)).values:undefined;
    if(destroyed||request!==fieldRenderGeneration||runId!==props.runId)return;
    geographicRaster.value={image,geometry:{...slice,display_slice_index:sliceIndex.value},lines,supportBoundary,limits,palette:configuration.palette,statePalette:configuration.state_palette,unit,categorical,values:response.values,stride:response.stride,measurementLimits,stateValues};
    if(sceneMode.value==='volume') await loadVolumeLayers(request);
    const mapTitle = fieldArrayName === 'values' ? '区域场强分布' : fieldArrayName === 'state' ? '区域适用状态' : '模型条件标准差';
    const geometry = { xAxisIndex: 0, yAxisIndex: 0 };
    const valueAtEvent = (event: any) => {
        const position = activeChart!.convertFromPixel(geometry, [event.offsetX, event.offsetY]) as number[];
        const indices = gridIndexAt(position[0], position[1], slice);
        if (!indices)
            return null;
        return { east_m: position[0], north_m: position[1], grid_i: indices[0], grid_j: indices[1],
            value: response.values[Math.floor(indices[1] / response.stride)]?.[Math.floor(indices[0] / response.stride)] ?? null, unit, stride: response.stride };
    };
    activeChart.off('click');
    activeChart.on('click', (event: any) => {
        if (event.seriesName === '接收测点') {
            selectPoint(event.data.record);
            return;
        }
        if (!['估计网格', '场强等值线'].includes(event.seriesName))
            return;
        const cell = valueAtEvent(event.event);
        if (!cell)
            return;
        void api('/compute/runs/' + runId + '/field-support?' + new URLSearchParams({ slice_index: String(sliceIndex.value),
            grid_i: String(cell.grid_i), grid_j: String(cell.grid_j) })).then(value => { if (runId !== props.runId || request !== fieldRenderGeneration)
            return; fieldCell.value = value; evidenceId.value = ''; selectedObject.value = { ...value, position_m: value.query_position_enu_m?.slice(0, 2), field_dbv_per_m: value.value_dbv_per_m, display_key: 'grid:' + value.grid_i + ',' + value.grid_j, short_label: '格 ' + value.grid_i + ',' + value.grid_j }; updateCards(); }).catch(reason => error.value = String(reason));
    });
    if (fieldMouseMove)
        activeChart.getZr().off('mousemove', fieldMouseMove);
    fieldMouseMove = (event: any) => { fieldHovered.value = valueAtEvent(event); };
    activeChart.getZr().on('mousemove', fieldMouseMove);
    const renderer = (_parameters: any, context: any) => {
        const topLeft = context.coord([slice.x_min_m, slice.y_min_m + northSpanM]);
        const bottomRight = context.coord([slice.x_min_m + eastSpanM, slice.y_min_m]);
        return { type: 'image', style: { image, x: topLeft[0], y: topLeft[1], width: bottomRight[0] - topLeft[0], height: bottomRight[1] - topLeft[1] } };
    };
    const scientificNotes = [timestamp(slice.time_ns), slice.frequency_hz / 1e6 + ' MHz', sliceHeight(slice),
        (props.result.engineering_estimate ? '工程估计 · ' : '') + '模型外推 ' + pct(slice.model_extrapolated_fraction)];
    const ticks: any[] = categorical ? [] : Array.from({ length: configuration.colorbar_ticks }, (_, index) => ({ type: 'text', left: plotLeftPx + plotWidthPx + 57,
        top: plotTopPx + index * plotHeightPx / (configuration.colorbar_ticks - 1) - 5,
        style: { text: (limits[1] - index * (limits[1] - limits[0]) / (configuration.colorbar_ticks - 1)).toFixed(1), fontSize: 12, fill: '#b5cadb' } }));
    if (!categorical)
        ticks.push({ type: 'text', left: plotLeftPx + plotWidthPx + 25, top: plotTopPx - 22, style: { text: unit, fontSize: 12, fill: '#b5cadb' } });
    activeChart.setOption({ animation: false, backgroundColor: 'transparent', title: { show: false },
        grid: { left: plotLeftPx, width: plotWidthPx, top: plotTopPx, height: plotHeightPx, show: true, borderColor: '#2b4a63', borderWidth: 1 },
        tooltip: { renderMode: 'richText', formatter: (event: any) => event.seriesName === '接收测点' ? pointTooltip(event.data.record) : event.seriesName + ' ' + Number(event.seriesName === '场强等值线' ? event.value : event.value[2]).toFixed(2) + ' ' + unit },
        xAxis: { type: 'value', name: origin.value?'东 / m':'X / m', nameLocation: 'middle', nameGap: 32, axisLine: { onZero: false, lineStyle: { color: '#87a7c2' } }, splitLine: { show: false }, min: slice.x_min_m, max: slice.x_min_m + eastSpanM },
        yAxis: { type: 'value', name: origin.value?'北 / m':'Y / m', nameLocation: 'middle', nameGap: 45, axisLine: { onZero: false, lineStyle: { color: '#87a7c2' } }, splitLine: { show: false }, min: slice.y_min_m, max: slice.y_min_m + northSpanM },
        graphic: ticks,
        visualMap: categorical ? { type: 'piecewise', seriesIndex: [1], dimension: 2, bottom: 8, left: 'center', orient: 'horizontal', pieces: [
                { value: 0, label: '无法计算', color: configuration.state_palette[0] }, { value: 1, label: '测量位置后验', color: configuration.state_palette[1] },
                { value: 2, label: '测量支撑估计', color: configuration.state_palette[2] }, { value: 3, label: '模型外推', color: configuration.state_palette[3] }
            ] } :
            { type: 'continuous', min: limits[0], max: limits[1], seriesIndex: [1], dimension: 2, top: plotTopPx, left: plotLeftPx + plotWidthPx + 30, padding: 0, itemHeight: plotHeightPx, itemWidth: 18,
                calculable: false, orient: 'vertical', precision: 1, text: [], inRange: { color: configuration.palette } },
        dataZoom: spatialZoomOptions(), series: [{ name: '估计网格', type: 'custom', renderItem: renderer, clip: true, data: [[slice.x_min_m, slice.y_min_m, 0]], tooltip: { show: false }, z: 0 },
            { type: 'custom', renderItem: () => null, data: [[slice.x_min_m, slice.y_min_m, limits[0]], [slice.x_min_m, slice.y_min_m, limits[1]]], silent: true },
            { name: '场强等值线', type: 'lines', coordinateSystem: 'cartesian2d', data: lines, lineStyle: { color: '#fff', width: .8, opacity: .55 }, z: 2 },
            { name: '接收测点', type: 'scatter', symbolSize: 9, itemStyle: { color: '#fff', borderColor: '#172e3b', borderWidth: 1.8 }, z: 3,
                data: fieldMeasurements.value ? fieldPoints.value.map((record, index) => ({ value: [...record.position_m, slice.measurement_values_dbv_per_m[index]], record })) : [], label: { show: true, formatter: (event: any) => event.data.record.short_label, color: '#c4f4ff', position: 'top', fontSize: 12 } }]
    }, true);
    spatialSceneReady=true;
}
/** 准备的点对象只在版本/记录改变时重建，回放使用有界前缀。 */
const trajectoryPointData=computed<Row[]>(()=>visiblePointRecords.value.map((record,index)=>({value:record.position_m,record:{...record,short_label:'P'+(index+1)}})));
const trajectoryGroups=computed(()=>{
 const groups=new Map<string,Row[]>();
 for(const point of trajectoryPointData.value){const identifier=point.record.segment_id;const points=groups.get(identifier)||[];points.push(point);groups.set(identifier,points);}
 return groups;
});
function visiblePrefix(points:Row[]):Row[]{
 let lower=0,upper=points.length;
 while(lower<upper){const middle=Math.floor((lower+upper)/2);if(BigInt(points[middle].record.time_ns)<=playbackNs.value)lower=middle+1;else upper=middle;}
 return points.slice(0,lower);
}
function trajectoryPlaybackSeries():Row[]{
 const endpoints:Row[]=[],series:Row[]=[];
 for(const [identifier,points] of trajectoryGroups.value){
  const visible=visiblePrefix(points);series.push({id:'segment-'+identifier,data:visible});
  if(!visible.length)continue;
  const last=visible.at(-1)!,endLabel=visible.length===points.length?'终':'当前';
  endpoints.push({value:visible[0].value,record:{...visible[0].record,short_label:'起'},label:{formatter:'起'}},
   {value:last.value,record:{...last.record,short_label:endLabel},label:{formatter:endLabel}});
 }
 const selected=selectedObject.value;
 series.push({id:'history-points',data:visiblePrefix(trajectoryPointData.value)},
  {id:'segment-endpoints',data:endpoints},{id:'selected-point',data:selected?.position_m&&selected.time_ns&&BigInt(selected.time_ns)<=playbackNs.value?[{value:selected.position_m,record:selected}]:[]});
 return series;
}
/** 仅更新可见数据前缀；不请求API、不改变坐标边界或用户缩放。 */
function updateTrajectoryPlayback(){
 if(!chart||props.taskKind!=='trajectory'||destroyed||!spatialSceneReady)return;
 chart.setOption({series:trajectoryPlaybackSeries()},false);updateCards();
}
/** 初次装载/容器变化时设置米制边界；不同分段始终分开绘制。 */
function renderTrajectoryScene(activeChart:echarts.ECharts){
 const plotWidth=Math.max(100,activeChart.getWidth()-130),plotHeight=Math.max(100,activeChart.getHeight()-110);
 const bounds=metricBounds(visiblePointRecords.value.map(row=>row.position_m),plotWidth,plotHeight);
 if(!bounds){spatialSceneReady=false;activeChart.clear();return;}
 const series:Row[]=[...trajectoryGroups.value].map(([identifier,points],index)=>({id:'segment-'+identifier,
  name:'分段 '+identifier.slice(-6),type:'line',showSymbol:false,connectNulls:false,
  lineStyle:{width:2,type:points.every(point=>hasConfirmedIdentity(point.record))?'solid':'dashed'},
  data:[],color:['#57daeb','#a8bfff','#efbf79'][index%3]}));
 series.push({id:'history-points',name:'历史定位点',type:'scatter',symbolSize:7,data:[],
  itemStyle:{color:'#5cd9e9',borderColor:'#0a2337',borderWidth:1},z:4},
  {id:'segment-endpoints',name:'分段端点',type:'scatter',symbol:'diamond',symbolSize:14,
   label:{show:true,position:'top',color:'#d5f6ff'},data:[],z:5},
  {id:'selected-point',name:'选中点',type:'scatter',symbolSize:19,
   itemStyle:{color:'transparent',borderColor:'#ffce88',borderWidth:2},data:[],z:6});
 activeChart.off('click');activeChart.on('click',(event:any)=>{if(event.data?.record)selectPoint(event.data.record);});
 const axisLabels={showMinLabel:false,showMaxLabel:false,hideOverlap:true,formatter:(value:number)=>Number(value.toFixed(2)).toString()};
 activeChart.setOption({animation:false,grid:{left:80,right:50,top:40,bottom:70},
  tooltip:{renderMode:'richText',formatter:(event:any)=>event.data?.record?pointTooltip(event.data.record):''},
  xAxis:{type:'value',name:origin.value?'东 / m':'X / m',nameLocation:'middle',nameGap:35,min:bounds.eastMinimum,max:bounds.eastMaximum,scale:true,axisLabel:axisLabels},
  yAxis:{type:'value',name:origin.value?'北 / m':'Y / m',nameLocation:'middle',nameGap:55,min:bounds.northMinimum,max:bounds.northMaximum,scale:true,axisLabel:axisLabels},
  dataZoom:spatialZoomOptions(),series},true);
 spatialSceneReady=true;updateTrajectoryPlayback();
}
/** 四态时间条展示真实区间及观测空隙，不修改后端占用判决。 */
function renderOccupancyTimeline(activeChart: echarts.ECharts) {
    const windowStart = BigInt(props.result.window_start_ns || selectedSummary.value?.start_ns || earliestNs.value);
    const windowEnd = BigInt(props.result.window_end_ns || selectedSummary.value?.end_ns || latestNs.value);
    const start = showWholeWindow.value ? windowStart : earliestNs.value, end = showWholeWindow.value ? windowEnd : latestNs.value;
    const cells = timelineRecords(records.value, String(windowStart), String(windowEnd)).map(row => ({ value: [Number(BigInt(row.start_ns) - windowStart) / 1e9, Number(BigInt(row.end_ns) - windowStart) / 1e9, 0], record: row, itemStyle: { color: stateColors[row.state] || stateColors.INVALID } }));
    activeChart.off('click');
    activeChart.on('click', (event: any) => { if (event.data?.record)
        selectPoint(event.data.record); });
    activeChart.setOption({ animation: false, grid: { left: 80, right: 40, top: 20, bottom: 40 }, tooltip: { renderMode: 'richText', formatter: (event: any) => event.data?.record ? stateNames[event.data.record.state] + '\n' + timestamp(event.data.record.start_ns) + '\n' + timestamp(event.data.record.end_ns) : '未观测' },
        xAxis: { type: 'value', name: 's', min: Number(start - windowStart) / 1e9, max: Math.max(Number(end - windowStart) / 1e9, Number(start - windowStart) / 1e9 + .001) },
        yAxis: { type: 'category', data: ['时间状态'], axisTick: { show: false } },
        series: [{ type: 'custom', name: '逐帧状态', clip: true, renderItem: (_parameters: any, context: any) => {
                    const left = context.coord([context.value(0), 0]), right = context.coord([context.value(1), 0]);
                    return { type: 'rect', shape: { x: left[0], y: left[1] - 12, width: Math.max(.3, right[0] - left[0]), height: 24 }, style: context.style() };
                }, data: cells }],
        graphic: [] }, true);
}
async function renderSpectrum() {
    if (props.taskKind !== 'occupancy' || !spectrumElement.value)
        return;
    const request = ++spectrumGeneration;
    const selectedRun = props.runId;
    const query = new URLSearchParams({ kind: 'SpectrumPreview', limit: '1' });
    if (frequencyGrid.value)
        query.set('grid_id', frequencyGrid.value);
    const response = await api('/compute/runs/' + props.runId + '/records?' + query);
    if (request !== spectrumGeneration || selectedRun !== props.runId)
        return;
    if (!response.rows.length) {
        spectrum?.clear();
        spectrumTime.value = '所选网格无频谱预览';
        return;
    }
    spectrumTime.value = timestamp(response.rows[0].time_ns);
    const references = response.rows[0].array_references;
    const frequencies = await array(references.frequency_hz);
    const series: any[] = [];
    const physicalUnit = response.rows[0].value_unit;
    const logarithmicUnit = physicalUnit === 'mW/Hz' || physicalUnit === 'W/Hz' ? 'dBm/Hz' : 'dB(数字幅度平方/Hz)';
    const conversion = props.result.metadata.configuration.effective_settings.algorithm.calculation;
    for (const [key, title] of [['psd', '观测PSD'], ['background_psd', '实测环境背景（含已有信号）'], ['noise_psd', '判决噪声底'], ['threshold_psd', '逐频点3dB参考线']]) {
        if (!references[key])
            continue;
        const values = await array(references[key]);
        series.push({ name: title, type: 'line', showSymbol: false, connectNulls: false,
            data: frequencies.values.map((frequency: number, index: number) => { const value = values.values[index]; return [frequency / 1e6, value !== null && value > 0 ? conversion.logarithmic_power_factor * Math.log10(value) + (physicalUnit === 'W/Hz' ? conversion.dbm_to_watt_db : 0) : null]; }) });
    }
    if (request !== spectrumGeneration || selectedRun !== props.runId)
        return;
    const minimumHz = frequencies.values[0], maximumHz = frequencies.values[frequencies.values.length - 1];
    const matchingSummaries = (channel.value ? visibleSummaries.value : orderedSummaries.value).filter(row => row.frequency_low_hz >= minimumHz && row.frequency_high_hz <= maximumHz);
    if (series.length && matchingSummaries.length)
        series[0].markArea = { silent: true, itemStyle: { color: 'rgba(229,171,66,0.20)' }, data: [[{ name: channel.value ? '当前信道' : '占用统计范围', xAxis: matchingSummaries[0].frequency_low_hz / 1e6 }, { xAxis: matchingSummaries[matchingSummaries.length - 1].frequency_high_hz / 1e6 }]] };
    spectrum = spectrum || echarts.init(spectrumElement.value, 'situation');
    spectrum.setOption({ animation: false, grid: { left: 95, right: 40, top: 70, bottom: 50 }, color: ['#5be0ef', '#f5b971', '#a49aff', '#f379a0'], legend: { type: 'scroll', top: 8, textStyle: { color: '#c0d5e6', fontSize: 12 } }, tooltip: { renderMode: 'richText', trigger: 'axis' },
        xAxis: { type: 'value', name: 'MHz', scale: true }, yAxis: { type: 'value', name: 'PSD / ' + logarithmicUnit, scale: true }, series }, true);
}
async function renderFrequencyCounts() {
    if (!frequencyElement.value || !props.result.point_statistics?.length || !frequencyGrid.value)
        return;
    const request = ++frequencyGeneration;
    const runId = props.runId;
    const selectedGrid = frequencyGrid.value;
    const rows: Row[] = [];
    let total = 1;
    while (rows.length < total) {
        const response = await api('/compute/runs/' + runId + '/frequency-points?' + new URLSearchParams({ grid_id: selectedGrid, offset: String(rows.length), limit: '200' }));
        if (request !== frequencyGeneration || runId !== props.runId || selectedGrid !== frequencyGrid.value)
            return;
        total = response.total;
        rows.push(...response.rows);
        if (!response.rows.length)
            break;
    }
    frequencyRows.value = rows;
    frequencyChart = frequencyChart || echarts.init(frequencyElement.value, 'situation');
    frequencyChart.setOption({ animation: false, grid: { left: 85, right: 40, top: 45, bottom: 85 }, tooltip: { renderMode: 'richText', trigger: 'axis' },
        xAxis: { type: 'value', name: 'MHz', scale: true }, yAxis: { type: 'value', name: '频点次数占用率', min: 0, max: 1, axisLabel: { formatter: (value: number) => String(value * 100) + '%' } },
        dataZoom: [{ type: 'inside' }, { type: 'slider' }],
        series: [{ type: 'line', showSymbol: false, connectNulls: false, data: rows.map(row => [row.frequency_hz / 1e6, row.occupancy_ratio]) }] }, true);
}
async function showEvidence(identifier = evidenceId.value) {
    if (!identifier)
        return;
    if (identifier !== evidenceId.value) {
        evidenceId.value = identifier;
        const record = [...records.value, ...events.value].find(row => row.record_id === identifier || row.observation_id === identifier);
        if (record)
            selectedObject.value = record;
    }
    const request = ++evidenceGeneration, runId = props.runId;
    detailPanel.value = 'evidence';
    evidence.value = null;
    const response = await api('/compute/runs/' + runId + '/evidence/' + encodeURIComponent(identifier));
    if (request === evidenceGeneration && !destroyed && runId === props.runId)
        evidence.value = response;
}
async function reviseIdentity() {
    const point = records.value.find(record => record.record_id === evidenceId.value);
    if (!point?.location_fix_id || !identitySource.value.trim() || !identityReason.value.trim())
        throw Error('请选择轨迹点并填写可信源编号及身份依据');
    const created = await api('/compute/runs/' + props.runId + '/identity-revisions', { mappings: [{ observation_id: point.location_fix_id, source_id: identitySource.value }], reason: identityReason.value });
    emit('revised', created.id);
}
async function loadEvents() { events.value = await fetchRecords('SignalEvent'); }
function stopPlayback() { playing.value = false; if (playTimer)
    clearInterval(playTimer); }
function play() {
    if (playing.value) {
        stopPlayback();
        return;
    }
    if (elapsedSeconds.value >= duration.value)
        elapsedSeconds.value = 0;
    playing.value = true;
    playTimer = setInterval(() => {
        elapsedSeconds.value = boundedPlayback(elapsedSeconds.value, .25 * playbackSpeed.value, duration.value);
        if (elapsedSeconds.value >= duration.value)
            stopPlayback();
    }, 250);
}
async function load() {
    const current = ++generation;
    spatialSceneReady=false;chart?.clear();
    stopPlayback();
    error.value = '';
    records.value = [];
    selectedObject.value = null;
    evidence.value = null;
    evidenceId.value = '';
    pinnedPoints.value = [];
    cardPositions.value = [];
    channel.value = orderedSummaries.value[0]?.channel_id || '';
    selectedStation.value = orderedSummaries.value[0]?.station_id || '';
    frequencyGrid.value = props.result.point_statistics?.[0]?.grid_id || '';
    const preferences = savedPreferences();
    sceneMode.value = initialSceneMode(geographicAvailable.value, window.location.search, preferences, props.taskKind==='field');
    updateDisplayLocation('view', sceneMode.value);
    if (props.taskKind === 'occupancy' && orderedSummaries.value.some(row => row.channel_id === preferences.channel))
        selectSummary(orderedSummaries.value.find(row => row.channel_id === preferences.channel && (!preferences.selectedStation || row.station_id === preferences.selectedStation)) || orderedSummaries.value[0]);
    if (props.result.point_statistics?.some((row: Row) => row.grid_id === preferences.frequencyGrid))
        frequencyGrid.value = preferences.frequencyGrid;
    if (props.taskKind === 'field') {
        if (props.result.slices?.[preferences.sliceIndex])
            sliceIndex.value = preferences.sliceIndex;
        if (['values', 'state', 'latent_standard_deviation_db'].includes(preferences.fieldLayerMode))
            fieldLayerMode.value = preferences.fieldLayerMode;
        else
            fieldLayerMode.value = weakFieldGeometry.value ? 'state' : 'values';
        if (['run', 'absolute'].includes(preferences.fieldScaleMode))
            fieldScaleMode.value = preferences.fieldScaleMode;
        for (const [key, setting] of [['fieldSmooth', fieldSmooth], ['fieldContours', fieldContours], ['fieldMeasurements', fieldMeasurements]] as const)
            if (typeof preferences[key] === 'boolean')
                setting.value = preferences[key];
    }
    await nextTick();
    await loadRecords();
    if (props.taskKind === 'trajectory' && Number.isFinite(preferences.elapsedSeconds))
        elapsedSeconds.value = boundedPlayback(preferences.elapsedSeconds, 0, duration.value);
    if (current !== generation || destroyed)
        return;
    await Promise.all([renderSpectrum(), renderFrequencyCounts()]);
}
watch([() => props.runId, () => props.result], () => void load().catch(fail), { immediate: true });
watch(elapsedSeconds,()=>{try{updateTrajectoryPlayback();}catch(reason){fail(reason);}});
watch([sliceIndex, fieldLayerMode, fieldScaleMode, fieldSmooth, fieldContours, fieldMeasurements, showWholeWindow], () => void render().catch(fail));
watch(frequencyGrid,()=>{
 const grid=props.result.point_statistics?.find((row:Row)=>row.grid_id===frequencyGrid.value);
 const belongsToGrid=(summary:Row)=>summary.station_id===grid?.station_id&&
   (grid.frequency_low_hz==null||summary.frequency_low_hz>=grid.frequency_low_hz)&&
   (grid.frequency_high_hz==null||summary.frequency_high_hz<=grid.frequency_high_hz);
 if(grid&&!orderedSummaries.value.some(summary=>summary.channel_id===channel.value&&summary.station_id===selectedStation.value&&belongsToGrid(summary))){
  const summary=orderedSummaries.value.find(belongsToGrid);if(summary)selectSummary(summary);
 }
 void Promise.all([renderFrequencyCounts(),renderSpectrum()]).catch(fail);
});
watch([selectedLayer, fieldFrequency], () => { if (visibleFieldSlices.value.length)
    sliceIndex.value = visibleFieldSlices.value[0].index; });
watch(sliceIndex, () => { selectedObject.value = null; pinnedPoints.value = []; fieldCell.value = null; zoomState.value = [{ start: 0, end: 100 }, { start: 0, end: 100 }]; });
watch([channel, selectedStation], (values, previous) => { if (!previous[0] || values.every((value, index) => value === previous[index]))
    return; selectedObject.value = null; void Promise.all([loadRecords(), renderSpectrum()]).catch(fail); });
watch(selectedObject, () => { if (props.taskKind === 'trajectory')
    void render().catch(fail); });
watch(sceneMode,value=>{
    sessionStorage.setItem(viewStorageKey,JSON.stringify({...savedPreferences(),displayPreferencesVersion:DISPLAY_PREFERENCES_VERSION,fieldVolumeViewVersion:1,sceneMode:value}));
    updateDisplayLocation('view',value);
    if(value==='volume')void render().catch(fail);
});
watch(recordSearch, () => tableOffset.value = 0);
onMounted(() => {
    resizeObserver = new ResizeObserver(() => { spectrum?.resize(); frequencyChart?.resize(); chart?.resize(); if (props.taskKind !== 'occupancy')
        void render().catch(fail); });
    for (const element of [chartElement.value, spectrumElement.value, frequencyElement.value])
        if (element)
            resizeObserver.observe(element);
});
watch([selectedObject,selectedSummary],([object,summary])=>emit('selection',{workspace_id:props.workspaceKey,run_id:props.runId,record:object||summary||null}),{immediate:true});
watch([selectedFieldSlice,selectedSummary],([slice,summary])=>emit('view',{workspace_id:props.workspaceKey,run_id:props.runId,time_ns:slice?.time_ns||summary?.start_ns,frequency_hz:slice?.frequency_hz,frequency_low_hz:summary?.frequency_low_hz,frequency_high_hz:summary?.frequency_high_hz,height_m:slice?.height_m}),{immediate:true});
defineExpose({showEvidence,openActivities:()=>{openAnalysis('events');void loadEvents().catch(fail);}});
onBeforeUnmount(() => { sessionStorage.setItem(viewStorageKey, JSON.stringify({displayPreferencesVersion:DISPLAY_PREFERENCES_VERSION,fieldVolumeViewVersion:1,sceneMode:sceneMode.value, channel: channel.value, selectedStation: selectedStation.value, frequencyGrid: frequencyGrid.value, sliceIndex: sliceIndex.value, fieldLayerMode: fieldLayerMode.value, fieldScaleMode: fieldScaleMode.value, fieldSmooth: fieldSmooth.value, fieldContours: fieldContours.value, fieldMeasurements: fieldMeasurements.value, elapsedSeconds: elapsedSeconds.value })); destroyed = true; ++generation; ++recordGeneration; ++evidenceGeneration; ++fieldRenderGeneration; ++spectrumGeneration; ++frequencyGeneration; stopPlayback(); resizeObserver?.disconnect(); chart?.dispose(); spectrum?.dispose(); frequencyChart?.dispose(); arrayCache.clear(); });
</script>

<template>
  <div class="result-workspace">
    <div v-if="error" class="result-error" role="alert">
      {{error}}
      <button @click="error=''">
        关闭
      </button>
    </div>
    <div class="scene-toolbar">
      <div class="scene-heading">
        <span class="scene-status-dot">
        </span>
        <b>
          {{taskKind==='occupancy'?'频谱与占用态势':taskKind==='field'?'场强无线电地图':'定位与分段航迹'}}
        </b>
      </div>
      <template v-if="taskKind==='occupancy'">
        <label>
          频率网格
          <select aria-label="频率网格" v-model="frequencyGrid">
            <option v-for="grid in result.point_statistics" :key="grid.grid_id" :value="grid.grid_id">
              {{grid.station_id}}
              ·
              {{grid.frequency_low_hz!=null?grid.frequency_low_hz/1e6+'—'+grid.frequency_high_hz/1e6+' MHz':'频谱网格'}}
            </option>
          </select>
        </label>
        <button @click="openAnalysis('scores')">
          评分状态
        </button>
      </template>
      <template v-if="taskKind==='field'">
        <label>
          频率
          <select aria-label="场强频率" v-model="fieldFrequency">
            <option value="all">
              全部频率
            </option>
            <option v-for="frequency in fieldFrequencies" :value="frequency">
              {{Number(frequency)/1e6}}
              MHz
            </option>
          </select>
        </label>
        <label>
          切片
          <select aria-label="场强切片" v-model.number="sliceIndex">
            <option v-for="item in visibleFieldSlices" :key="item.index" :value="item.index" :title="timestamp(item.slice.time_ns)+' · '+sliceHeight(item.slice)">
              {{timestamp(item.slice.time_ns).replace(' 北京时间','')}}
              ·
              {{item.slice.bandwidth_hz/1e3}}
              kHz
            </option>
          </select>
        </label>
        <label>
          图层
          <select aria-label="场图结果图层" v-model="fieldLayerMode">
            <option value="values">
              场强 dBV/m
            </option>
            <option v-if="selectedFieldSlice?.array_references?.latent_standard_deviation_db" value="latent_standard_deviation_db">
              模型条件标准差 dB
            </option>
            <option v-if="selectedFieldSlice?.array_references?.state" value="state">
              适用状态
            </option>
          </select>
        </label>
        <label v-if="heightLayers.length">
          高度
          <select aria-label="场强高度层" v-model="selectedLayer">
            <option value="all">
              全部高度
            </option>
            <option v-for="height in heightLayers" :value="height">
              U=
              {{height}}
              m
            </option>
          </select>
        </label>
        <button @click="downloadFieldMap" :disabled="!selectedFieldSlice">
          PNG ↓
        </button>
      </template>
      <template v-if="taskKind==='trajectory'">
        <span class="toolbar-caption">
          {{result.tracks?.length||0}}
          条航迹 ·
          {{result.segments?.length||0}}
          个分段
        </span>
        <button @click="openAnalysis('records')">
          记录与身份复核
        </button>
      </template>
    </div>
    <template v-if="taskKind==='occupancy'">
      <section v-if="selectedSummary" class="observation-audit-banner" data-testid="occupancy-observation-scope">
        <strong>有效观测 {{selectedSummary.valid_s}} s / 窗口 {{selectedSummary.window_s}} s · 覆盖 {{pct(selectedSummary.observation_coverage_ratio)}}</strong>
        <span>当前信道 {{selectedSummary.frequency_low_hz/1e6}}—{{selectedSummary.frequency_high_hz/1e6}} MHz；按当前判决，窗口总体占用范围 {{pct(selectedSummary.window_occupancy_lower_bound)}}—{{pct(selectedSummary.window_occupancy_upper_bound)}}，不是置信区间。</span>
        <span v-if="result.observation_scope">任务分析 {{result.observation_scope.analysis_frequency_low_hz/1e6}}—{{result.observation_scope.analysis_frequency_high_hz/1e6}} MHz · 接收带宽 {{result.observation_scope.receiver_bandwidths_hz.map((width:number)=>width/1e6+' MHz').join('、')||'未提供'}}；有效通带另按原帧掩码，所列信道不代表接收全带或源级占用。</span>
        <span v-for="reference in result.observation_scope?.backgrounds||[]" :key="reference.iq_source_file_id">背景设置{{reference.settings_match_status==='matched'?'匹配':'未匹配'}} · 噪声可比性未验证 · 时间差 {{reference.age_s?.toFixed(1)??'未知'}} s · 扫描有效 {{reference.valid_scan_count??'未知'}} / {{reference.scan_count??'未知'}}，无效 {{reference.invalid_scan_count??'未知'}} · 步进 {{reference.step_hz==null?'未知':(reference.step_hz/1e3).toFixed(2)}} kHz / RBW {{reference.rbw_hz==null?'未知':reference.rbw_hz/1e3}} kHz。插值不提高原始背景分辨率。</span>
      </section>
      <div class="spectrum-context">
        <span>
          实际预览时刻
          <b>
            {{spectrumTime||'读取中'}}
          </b>
        </span>
        <span>
          单时刻频谱预览 · 非动态瀑布图
        </span>
      </div>
      <div ref="spectrumElement" class="primary-spectrum">
      </div>
      <div class="channel-strip-heading">
        <strong>
          有效观测内占用率
        </strong>
        <span>
          点击信道查看时序与分子分母
        </span>
        <button @click="openAnalysis('channels')">
          完整信道统计 ↗
        </button>
      </div>
      <div class="channel-strip" aria-label="信道占用率选择">
        <button v-for="summary in orderedSummaries" :key="summary.station_id+summary.channel_id" :class="{selected:channel===summary.channel_id&&selectedStation===summary.station_id}" @click="selectSummary(summary)" :title="summary.station_id+' · '+summary.frequency_low_hz/1e6+'—'+summary.frequency_high_hz/1e6+' MHz'">
          <span>
            {{(summary.frequency_low_hz/1e6).toFixed(3)}}
          </span>
          <b>
            {{pct(summary.channel_occupancy_ratio)}}
          </b>
          <i>
            <em :style="{width:Math.min(100,(summary.channel_occupancy_ratio||0)*100)+'%'}">
            </em>
          </i>
        </button>
      </div>
      <div class="timeline-heading">
        <div class="state-legend">
          <span v-for="(label,key) in stateNames" :key="key">
            <i :style="{background:stateColors[key]}">
            </i>
            {{label}}
          </span>
        </div>
        <label>
          <input type="checkbox" v-model="showWholeWindow">
          查看完整统计窗口
        </label>
        <span>
          {{recordsLoading?'正在读取全部帧':records.length+' 条判决 · 当前信道'}}
        </span>
      </div>
      <div ref="chartElement" class="occupancy-timeline">
      </div>
      <div class="spectrum-footnote">
        未观测区间不计为空闲；占用率的分母为有效观测时长。当前测站缺少可靠空间位置，使用频谱视图。
      </div>
    </template>
    <template v-else>
      <div class="spatial-meta">
        <span class="coordinate-badge" :title="coordinateDescription">
          {{sceneMode==='volume'?'三维空间场图 · ENU高度轴':sceneMode==='geographic'?'地理态势视图 · WGS84':origin?'本地坐标视图 · 米制':'原始米制视图 · 坐标基准待明确'}}
        </span>
        <span v-if="taskKind==='field'&&selectedFieldSlice" class="assumption-badge">
          {{result.engineering_estimate?'工程估计 · 现场精度未验证':'校准依据随版本保存'}}
          ·
          {{sliceHeight(selectedFieldSlice)}}
        </span>
        <span v-if="taskKind==='trajectory'" class="assumption-badge">
          候选身份以虚线显示 ·
          {{records.some(row=>row.relative_time_only)?'绝对时刻未核验':'时间依据见证据'}}
        </span>
        <label class="scene-mode-picker">视图<select aria-label="空间展示模式" v-model="sceneMode"><option v-if="taskKind==='field'" value="volume">三维空间场图</option><option v-if="geographicAvailable" value="geographic">地理态势地图</option><option value="local">米制分析图</option></select></label>
        <button class="quiet-button" @click="resetView">
          重置视图
        </button>
      </div>
      <section v-if="taskKind==='field'&&selectedFieldSlice" class="field-audit-strip">
        <p v-if="weakFieldGeometry" data-testid="weak-field-notice">当前切片 {{selectedFieldSlice.measurement_positions_m?.length??0}} 个独立位置，或无局部几何支撑。默认展示测点与适用状态；连续外推图需主动选择“场强”或勾选“场强层”，不能据此判断区域均匀。</p>
        <p>{{result.engineering_estimate?'工程估计 · ':''}}现场精度未验证 · {{selectedFieldSlice.reconstruction_dimension==='three_dimensional'?'三维计算':'二维高度层，非体积场'}} · 空间高度{{selectedFieldSlice.spatial_height_verified?'已有依据':'未核实'}} · {{selectedFieldSlice.temporal_basis==='engineering_window_quasi_static'?'准静态时间窗，非瞬时实测':'容差内观测'}} · 最大时偏 {{selectedFieldSlice.data_age_s??'未知'}} s。{{selectedFieldSlice.model?.configuration?.gp?.support_policy?'局部几何支撑不等于精度验证。':'历史全局支撑标签，未按新局部判据重算。'}}</p>
      </section>
      <div ref="spatialContainer" class="spatial-scene">
        <div v-if="taskKind==='field'&&fieldReplayGap" class="field-replay-gap" role="status">此时段缺少可用场图。背景冻结为上一张结果，不能作为当前时刻场强；可拖动时间轴或跳到下一有效时刻。</div>
        <div v-if="taskKind==='field'&&selectedFieldSlice" class="field-coverage-explanation">
          <span>{{selectedFieldSlice.model?.algorithm==='restricted_idw'?'IDW基线':'GP模型'}} · 测量支撑 {{pct(selectedFieldSlice.measurement_supported_fraction??selectedFieldSlice.supported_fraction)}} · 模型外推 {{pct(selectedFieldSlice.model_extrapolated_fraction??0)}} · 无有效值 {{pct(1-(selectedFieldSlice.supported_fraction??0))}}</span>
          <button v-if="selectedFieldSlice.model?.algorithm==='restricted_idw'" @click="emit('versions')">选择GP工程估计版本</button>
        </div>
        <ThreeDimensionalFieldScene v-if="taskKind==='field'&&sceneMode==='volume'" ref="volumeScene" :layers="volumeLayers.length?volumeLayers:geographicRaster?[geographicRaster]:[]" :points="volumePoints.length?volumePoints:geographicPoints" :selected="selectedObject" :origin="origin||null" :vertical="result.vertical_definition||null" :measurements="fieldMeasurements" @select="selectPoint" @query="queryVolumeCell"/>
        <GeographicScene v-if="sceneMode==='geographic'&&geographicAvailable" ref="geographicScene" :origin="origin as Origin" :points="geographicPoints" :task-kind="taskKind" :raster="geographicRaster" :selected="selectedObject" :pinned="pinnedPoints" :playback-ns="String(playbackNs)" :measurements="fieldMeasurements" @select="selectPoint" @close="closeCard" @pin="pinSelected" @query="position=>queryGeographicCell(position).catch(fail)" @hover="hoverGeographicCell" @failure="fail"/>

        <div ref="chartElement" class="main-spatial-chart" :style="sceneMode==='geographic'||sceneMode==='volume'?{visibility:'hidden'}:{}">
        </div>
        <div v-if="taskKind==='field'&&!selectedFieldSlice" class="no-grid-state">
          <h3>
            当前版本未形成可用场图
          </h3>
          <p>
            查看接收观测、测量条件与排除原因。无支撑区域不会填色。
          </p>
          <button @click="openAnalysis('field')">
            查看融合依据
          </button>
        </div>
        <div v-show="sceneMode==='local'" class="north-indicator" aria-hidden="true">
          N
          <span>
            ↑
          </span>
        </div>
        <div v-show="sceneMode==='local'" class="point-card-layer">
          <svg aria-hidden="true">
            <line v-for="card in cardPositions" :key="pointKey(card.record)" :x1="card.anchor[0]" :y1="card.anchor[1]" :x2="card.anchor[0]>card.left+card.width/2?card.left+card.width:card.left" :y2="card.top+card.height/2"/>
          </svg>
          <article v-for="card in cardPositions" :key="pointKey(card.record)" class="point-callout" :style="{left:card.left+'px',top:card.top+'px',width:card.width+'px'}">
            <div>
              <b>
                {{card.record.short_label||card.record.record_id?.slice(-8)}}
              </b>
              <button aria-label="取消固定卡片" @click="closeCard(card.record)">
                ✕
              </button>
            </div>
            <span>
              {{card.record.station_id||(card.record.grid_i!==undefined?'估计网格 · 支撑见详情':'轨迹 '+card.record.track_id?.slice(-8))}}
            </span>
            <span>
              {{card.record.time_ns?timestamp(card.record.time_ns):'时刻见来源记录'}}
            </span>
            <strong>
              {{card.record.field_dbv_per_m!=null?card.record.field_dbv_per_m.toFixed(3)+' dBV/m':card.record.source_id||'候选身份，未确认'}}
            </strong>
            <button class="quiet-button" @click="selectPoint(card.record)">
              查看详情 →
            </button>
          </article>
        </div>
        <div v-if="taskKind==='field'&&selectedFieldSlice" class="map-layer-controls">
          <label>
            <input type="checkbox" aria-label="场图连续色彩" v-model="fieldSmooth">
            连续色彩
          </label>
          <label>
            <input type="checkbox" aria-label="场图等值线" v-model="fieldContours">
            等值线
          </label>
          <label>
            <input type="checkbox" aria-label="场图测量点" v-model="fieldMeasurements">
            测量点
          </label>
          <select aria-label="场图颜色标尺" v-model="fieldScaleMode">
            <option value="run">
              本版本联合色标
            </option>
            <option value="absolute">
              跨版本绝对色标
            </option>
          </select>
        </div>
        <div v-if="scaleBar.width&&sceneMode==='local'" class="metric-scale-bar" :style="{width:scaleBar.width+'px'}"><span>{{scaleBar.label}}</span><i></i></div>
        <div v-show="sceneMode==='local'" class="spatial-coordinate-note" :title="coordinateDescription">
          {{coordinateDescription}}
          <span>
            米制分析底板 · 可切换地理态势地图
          </span>
        </div>
      </div>
      <template v-if="taskKind==='field'">
        <FieldPlayback :key="runId" :items="visibleFieldSlices" :selected-index="sliceIndex" :busy="fieldRenderPending" @select="sliceIndex=$event" @gap="fieldReplayGap=$event"/>
        <div class="field-readout">
          <span v-if="fieldHovered">
            东
            {{fieldHovered.east_m.toFixed(1)}}
            m · 北
            {{fieldHovered.north_m.toFixed(1)}}
            m · 格
            {{fieldHovered.grid_i}}
            ,
            {{fieldHovered.grid_j}}
            ·
            {{fieldHovered.stride===1?'原始格值':'采样预览值'}}
            {{fieldHovered.value===null?'无有效值':Number(fieldHovered.value).toFixed(3)+' '+fieldHovered.unit}}
          </span>
          <span v-else>
            点击接收测点或网格查看支撑与来源 · 无支撑区域保持透明
          </span>
          <span v-if="fieldVisibleLimits?.length">
            固定色标
            {{Number(fieldVisibleLimits[0]).toFixed(1)}}
            —
            {{Number(fieldVisibleLimits[1]).toFixed(1)}}
            {{fieldLayerMode==='values'?'dBV/m':fieldLayerMode==='state'?'状态':'dB'}}
          </span>
        </div>
      </template>
      <div v-if="taskKind==='trajectory'" class="playback-controls">
        <button class="accent-button" :disabled="!records.length||!duration" @click="play">
          {{playing?'Ⅱ 暂停':'▶ 播放'}}
        </button>
        <div class="playback-slider">
          <div>
            <b>
              {{records.length?timestamp(String(playbackNs)):'没有可回放点'}}
            </b>
            <span>
              {{elapsedSeconds.toFixed(1)}}
              /
              {{duration.toFixed(1)}}
              s
            </span>
          </div>
          <input aria-label="轨迹回放时间" type="range" v-model.number="elapsedSeconds" :min="0" :max="duration" step="0.1">
        </div>
        <select aria-label="回放倍速" v-model.number="playbackSpeed">
          <option :value=".5">
            0.5×
          </option>
          <option :value="1">
            1×
          </option>
          <option :value="2">
            2×
          </option>
          <option :value="4">
            4×
          </option>
        </select>
        <button @click="stopPlayback();elapsedSeconds=duration">
          跳到结尾
        </button>
      </div>
    </template>
    <div class="bottom-analysis-bar">
      <span>
        {{recordsLoading?'读取中':taskKind==='occupancy'?'按当前信道完整读取':'完整读取'}}
        {{records.length}}
        /
        {{totalRecords}}
        条记录
      </span>
      <button v-if="taskKind==='occupancy'" @click="openAnalysis('channels')">
        信道统计
      </button>
      <button v-if="taskKind==='occupancy'" @click="openAnalysis('frequency')">
        频点分布
      </button>
      <button v-if="taskKind==='occupancy'" @click="openAnalysis('events')">
        活动事件
      </button>
      <button v-if="taskKind==='field'" @click="openAnalysis('field')">
        融合依据
      </button>
      <button @click="openAnalysis('scores')">
        评分与质量
      </button>
      <button @click="openAnalysis('records')">
        {{taskKind==='trajectory'?'记录与身份':'记录与证据'}}
        ⤢
      </button>
    </div>
    <Teleport to="#result-sidebar">
      <section class="module-summary">
        <div class="section-label">
          {{taskKind==='occupancy'?'当前信道':taskKind==='field'?'融合摘要':'航迹摘要'}}
        </div>
        <template v-if="taskKind==='occupancy'">
          <template v-if="selectedSummary">
            <div class="selected-channel-title">
              {{selectedSummary.station_id}}
              <b>
                {{selectedSummary.frequency_low_hz/1e6}}
                —
                {{selectedSummary.frequency_high_hz/1e6}}
                MHz
              </b>
            </div>
            <div class="metric-pairs occupancy-metrics">
              <div>
                <span>
                  占用时长
                </span>
                <b>
                  {{selectedSummary.occupied_s}}
                  <em>
                    s
                  </em>
                </b>
              </div>
              <div>
                <span>
                  有效时长
                </span>
                <b>
                  {{selectedSummary.valid_s}}
                  <em>
                    s
                  </em>
                </b>
              </div>
              <div>
                <span>
                  有效观测内占用率
                </span>
                <b>
                  {{pct(selectedSummary.channel_occupancy_ratio)}}
                </b>
              </div>
              <div>
                <span>
                  窗口覆盖率
                </span>
                <b>
                  {{pct(selectedSummary.observation_coverage_ratio)}}
                </b>
              </div>
            </div>
            <small>
              统计窗口
              {{selectedSummary.window_s}}
              s · 质量位
              {{selectedSummary.quality}}
            </small>
          </template>
          <p class="assumption-note">
            {{scoreNames[result.scoring?.score_status]||result.scoring?.score_status||'待基准对照'}}
            · 计算完成不等于评分完成
          </p>
          <button @click="openAnalysis('scores')">
            查看三项比赛得分
          </button>
        </template>
        <template v-if="taskKind==='field'">
          <div class="metric-pairs">
            <div>
              <span>
                接收观测
              </span>
              <b>
                {{result.readiness?.raw_receiver_count??'—'}}
              </b>
            </div>
            <div>
              <span>
                累计位置（跨时刻）
              </span>
              <b>
                {{result.readiness?.unique_receiver_positions??'—'}}
              </b>
            </div>
            <div>
              <span>
                可用估值
              </span>
              <b>
                {{result.readiness?.accepted_field_count??'—'}}
              </b>
            </div>
            <div>
              <span>
                切片
              </span>
              <b>
                {{result.readiness?.supported_slice_count??0}}
                /
                {{result.readiness?.slice_count??0}}
              </b>
            </div>
            <div>
              <span>
                测量支撑比例
              </span>
              <b>
                {{pct(selectedFieldSlice?.measurement_supported_fraction)}}
              </b>
            </div>
            <div>
              <span>
                模型外推比例
              </span>
              <b>
                {{pct(selectedFieldSlice?.model_extrapolated_fraction)}}
              </b>
            </div>
          </div>
          <p class="assumption-note">
            {{result.engineering_estimate?'工程估计 · 现场精度未验证':result.readiness?.accepted_field_count>0?'已接入校准观测 · 现场精度见独立验证':'缺少合格校准观测 · 未形成有效场图'}}
          </p>
          <div v-if="selectedFieldSlice" class="field-model-readout">
            <span>当前切片 {{selectedFieldSlice.unique_measurement_points??selectedFieldSlice.model?.training_point_count??'未知'}} 个接收位置；累计坐标数量不表示同时测站数。</span>
            <span v-if="(selectedFieldSlice.measurement_supported_fraction??selectedFieldSlice.supported_fraction)===0" class="assumption-note">当前切片仅 {{selectedFieldSlice.unique_measurement_points??selectedFieldSlice.model?.training_point_count??'未知'}} 个接收位置，没有测量支撑区域；有色区域仅为模型外推。</span>
            <span>{{selectedFieldSlice.model?.mean_model?.kind==='constant'?'常数均值GP · 无合格辐射源先验':selectedFieldSlice.model?.algorithm==='restricted_idw'?'受限IDW基线':'模型依据见详情'}}</span>
            <span>{{selectedFieldSlice.temporal_basis==='engineering_window_quasi_static'?'工程准静态观测窗，非瞬时实测场':'时刻与容差见切片证据'}}</span>
            <span>最大数据年龄 {{selectedFieldSlice.data_age_s?.toFixed(3)??'未知'}} s</span>
          </div>
          <p v-if="selectedFieldSlice" class="assumption-note">
            {{sliceHeight(selectedFieldSlice)}}
          </p>
          <button @click="openAnalysis('field')">
            校准、测点与模型依据
          </button>
        </template>
        <template v-if="taskKind==='trajectory'">
          <div class="metric-pairs">
            <div>
              <span>
                航迹
              </span>
              <b>
                {{result.tracks?.length||0}}
              </b>
            </div>
            <div>
              <span>
                分段
              </span>
              <b>
                {{result.segments?.length||0}}
              </b>
            </div>
            <div>
              <span>
                定位点
              </span>
              <b>
                {{records.length}}
              </b>
            </div>
            <div>
              <span>
                身份
              </span>
              <b>
                {{records.every(hasConfirmedIdentity)&&records.length?'已确认':'候选'}}
              </b>
            </div>
          </div>
          <p>
            虚线为候选航迹；不同分段不连接。
          </p>
        </template>
      </section>
      <section class="selected-object-panel">
        <div class="section-label">
          选中对象
          <span v-if="selectedObject" class="selected-dot">
            ●
          </span>
        </div>
        <SelectedObjectDetails :object="selectedObject" :kind="taskKind==='occupancy'&&selectedObject?.occupied_s!=null?'occupancy':taskKind"/>
        <div v-if="selectedObject" class="workbench-actions">
          <button v-if="selectedObject.position_m" @click="pinSelected">
            固定卡片
          </button>
          <button v-if="evidenceId" @click="showEvidence().catch(fail)">
            来源证据
          </button>
          <button v-if="selectedObject.observation_ids?.length||selectedObject.grid_i!==undefined" @click="detailPanel='support'">
            支撑详情
          </button>
          <button @click="selectedObject=null">
            取消选中
          </button>
        </div>
      </section>
    </Teleport>
    <PanelDrawer :open="detailPanel==='analysis'" title="结果分析" wide @close="detailPanel=''">
      <p v-if="error" class="error" role="alert">
        {{error}}
      </p>
      <div class="analysis-tabs">
        <button v-if="taskKind==='occupancy'" :class="{selected:analysisTab==='channels'}" @click="analysisTab='channels'">
          信道统计
        </button>
        <button v-if="taskKind==='occupancy'" :class="{selected:analysisTab==='frequency'}" @click="analysisTab='frequency';nextTick(()=>frequencyChart?.resize())">
          频点分布
        </button>
        <button v-if="taskKind==='occupancy'" :class="{selected:analysisTab==='events'}" @click="analysisTab='events';loadEvents().catch(fail)">
          活动事件
        </button>
        <button v-if="taskKind==='field'" :class="{selected:analysisTab==='field'}" @click="analysisTab='field'">
          融合依据
        </button>
        <button :class="{selected:analysisTab==='scores'}" @click="analysisTab='scores'">
          评分与质量
        </button>
        <button :class="{selected:analysisTab==='records'}" @click="analysisTab='records'">
          记录与证据
        </button>
      </div>
      <section v-if="taskKind==='occupancy'" v-show="analysisTab==='channels'">
        <h3>
          有效观测内占用率与窗口覆盖率
        </h3>
        <p>
          窗口
          {{selectedSummary?.window_s}}
          s ·
          {{orderedSummaries.length}}
          个信道；点击行联动主图。
        </p>
        <div class="analysis-table">
          <table>
            <thead>
              <tr>
                <th>
                  测站 / 信道 MHz
                </th>
                <th>
                  占用 s
                </th>
                <th>
                  有效 s
                </th>
                <th>
                  有效观测内占用率
                </th>
                <th>
                  窗口覆盖率
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="summary in orderedSummaries" :key="summary.station_id+summary.channel_id" :class="{selected:channel===summary.channel_id&&selectedStation===summary.station_id}" @click="selectSummary(summary)">
                <td>
                  {{summary.station_id}}
                  <small>
                    {{summary.frequency_low_hz/1e6}}
                    —
                    {{summary.frequency_high_hz/1e6}}
                  </small>
                </td>
                <td>
                  {{summary.occupied_s}}
                </td>
                <td>
                  {{summary.valid_s}}
                </td>
                <td>
                  {{pct(summary.channel_occupancy_ratio)}}
                </td>
                <td>
                  {{pct(summary.observation_coverage_ratio)}}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <details v-if="result.source_statistics?.length">
          <summary>
            已确认源级占用
          </summary>
          <pre>
            {{JSON.stringify(result.source_statistics,null,2)}}
          </pre>
        </details>
        <details>
          <summary>
            区域可见性与时频面积统计
          </summary>
          <pre>
            {{JSON.stringify({regional:result.regional,time_frequency_area:result.time_frequency_area},null,2)}}
          </pre>
        </details>
      </section>
      <section v-if="taskKind==='occupancy'" v-show="analysisTab==='frequency'">
        <h3>
          完整频点次数占用率
        </h3>
        <p>
          已读取
          {{frequencyRows.length}}
          个频点；可缩放查询，空分母保持缺失。
        </p>
        <div ref="frequencyElement" class="frequency-analysis-chart">
        </div>
        <details>
          <summary>
            频点分子分母（完整列表）
          </summary>
          <div class="analysis-table">
            <table>
              <thead>
                <tr>
                  <th>
                    MHz
                  </th>
                  <th>
                    占用次数 / 有效次数
                  </th>
                  <th>
                    占用率
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in frequencyRows" :key="row.frequency_hz">
                  <td>
                    {{row.frequency_hz/1e6}}
                  </td>
                  <td>
                    {{row.occupied_count}}
                    /
                    {{row.valid_count}}
                  </td>
                  <td>
                    {{pct(row.occupancy_ratio)}}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </section>
      <section v-if="taskKind==='occupancy'" v-show="analysisTab==='events'">
        <h3>
          活动事件与来源
        </h3>
        <p>
          已读取
          {{events.length}}
          条事件；事件不自动等于辐射源。
        </p>
        <div class="analysis-table">
          <table>
            <thead>
              <tr>
                <th>
                  开始
                </th>
                <th>
                  结束
                </th>
                <th>
                  MHz
                </th>
                <th>
                  身份 / 证据
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="event in events" :key="event.record_id">
                <td>
                  {{timestamp(event.start_ns)}}
                </td>
                <td>
                  {{timestamp(event.end_ns)}}
                </td>
                <td>
                  {{event.frequency_low_hz/1e6}}
                  —
                  {{event.frequency_high_hz/1e6}}
                </td>
                <td>
                  {{event.source_id||'未确认'}}
                  <button @click="showEvidence(event.record_id).catch(fail)">
                    来源
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section v-if="taskKind==='field'" v-show="analysisTab==='field'">
        <FieldWorkflowSummary v-if="result.field_workflow" :workflow="result.field_workflow"/>
        <FieldHeightSummary :result="result"/>
        <FieldModelSummary v-if="selectedFieldSlice" :slice="selectedFieldSlice"/>
        <p v-if="fieldSliceStatistics?.finite_count">
          原始网格范围
          {{fieldSliceStatistics.minimum_dbv_per_m.toFixed(3)}}
          至
          {{fieldSliceStatistics.maximum_dbv_per_m.toFixed(3)}}
          dBV/m。
        </p>
        <details v-if="selectedFieldSlice?.calibration_profiles?.length">
          <summary>
            校准或工程参数
          </summary>
          <pre>
            {{JSON.stringify(selectedFieldSlice.calibration_profiles,null,2)}}
          </pre>
        </details>
        <details v-if="selectedFieldSlice?.coincident_measurement_conflicts?.length">
          <summary>
            同位置设备差异
          </summary>
          <pre>
            {{JSON.stringify(selectedFieldSlice.coincident_measurement_conflicts,null,2)}}
          </pre>
        </details>
        <details>
          <summary>
            本切片独立实测点
          </summary>
          <table>
            <thead>
              <tr>
                <th>
                  位置 m
                </th>
                <th>
                  场强 dBV/m
                </th>
                <th>
                  时间偏移 s
                </th>
                <th>
                  来源
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(point,index) in fieldPoints" :key="point.record_id">
                <td>
                  {{point.position_m}}
                </td>
                <td>
                  {{point.field_dbv_per_m}}
                </td>
                <td>
                  {{selectedFieldSlice?.support_time_offsets_s?.[index]}}
                </td>
                <td>
                  <button @click="selectPoint(point);showEvidence(point.record_id).catch(fail)">
                    来源证据
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </details>
        <details v-if="result.raw_received_measurements?.length">
          <summary>
            原始接收量预览
            {{result.raw_received_measurements.length}}
            /
            {{result.raw_received_measurement_count}}
          </summary>
          <div class="analysis-table">
            <table>
              <thead>
                <tr>
                  <th>
                    接收设备
                  </th>
                  <th>
                    经纬度
                  </th>
                  <th>
                    时刻
                  </th>
                  <th>
                    原始量 dBμV
                  </th>
                  <th>
                    频率 MHz
                  </th>
                  <th>
                    原设备高度 / AGL / U m
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(measurement,index) in result.raw_received_measurements" :key="index">
                  <td>
                    {{measurement.station_id}}
                  </td>
                  <td>
                    {{measurement.longitude_deg}}
                    ,
                    {{measurement.latitude_deg}}
                  </td>
                  <td>
                    {{timestamp(measurement.time_ns)}}
                  </td>
                  <td>
                    {{measurement.received_level_dbuv??'不是dBμV，见记录原单位'}}
                  </td>
                  <td>
                    {{measurement.frequency_hz/1e6}}
                  </td>
                  <td>
                    {{measurement.raw_altitude_m??'未知'}}
                    /
                    {{measurement.antenna_height_agl_m??'未知'}}
                    /
                    {{measurement.position_enu_m?.[2]??'未知'}}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
      </section>
      <section v-show="analysisTab==='scores'">
        <OccupancyScoreSummary v-if="taskKind==='occupancy'&&result.occupancy_scorecard" :summary="result.occupancy_scorecard"/>
        <h3>
          计算与评分状态
        </h3>
        <p>
          {{scoreNames[result.scoring?.score_status]||result.scoring?.score_status}}
          ；没有独立基准时不生成实际得分。
        </p>
        <div v-if="result.competition_validation">
          <p>
            比赛计算条件
            {{result.competition_validation.input_conditions_satisfied?'已满足':'待补齐'}}
          </p>
          <ul>
            <li v-for="gap in result.competition_validation.gaps">
              {{gap}}
            </li>
          </ul>
        </div>
        <details v-if="result.competition_submission?.task_kind==='field'" open>
          <summary>
            指定5格 × 10时刻提交结果
          </summary>
          <p>
            共50项 · 缺失
            {{result.competition_submission.missing_count}}
          </p>
          <div class="analysis-table">
            <table>
              <thead>
                <tr>
                  <th>
                    时刻
                  </th>
                  <th>
                    格 i,j / U m
                  </th>
                  <th>
                    取值方式
                  </th>
                  <th>
                    dBV/m
                  </th>
                  <th>
                    状态
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row,index) in result.competition_submission.records" :key="index">
                  <td>
                    {{timestamp(row.time_ns)}}
                  </td>
                  <td>
                    {{row.grid_i}}
                    ,
                    {{row.grid_j}}
                    /
                    {{row.z_m??'未知'}}
                  </td>
                  <td>
                    {{row.value_method}}
                  </td>
                  <td>
                    {{row.value_dbv_per_m??'缺失'}}
                  </td>
                  <td>
                    {{missingFieldReason(row.missing_reason)}}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
        <div v-if="result.scoring?.rows?.length" class="analysis-table">
<table><thead><tr><th>对照对象</th><th>计算值</th><th>基准值</th><th>误差</th><th>得分</th></tr></thead>
<tbody><tr v-for="(row,index) in result.scoring.rows" :key="index">
<td>{{taskKind==='occupancy'?(row.source_id||row.station_id):row.grid_i+','+row.grid_j+' U='+(row.z_m??'未明确')+' '+timestamp(row.time_ns)}}</td>
<td>{{taskKind==='occupancy'?pct(row.predicted):row.predicted_dbv_per_m??'缺失'}}</td>
<td>{{taskKind==='occupancy'?pct(row.channel_occupancy_ratio):row.reference_value_dbv_per_m}}</td>
<td>{{taskKind==='occupancy'?(row.absolute_error==null?'缺失':(row.absolute_error*100).toFixed(2)+'个百分点'):(row.absolute_error_db==null?'缺失':row.absolute_error_db.toFixed(2)+' dB')}}</td>
<td>{{row.credit}}</td></tr></tbody></table>
</div>
<details>
          <summary>
            评分原始结果与基准对照
          </summary>
          <pre>
            {{JSON.stringify(result.scoring,null,2)}}
          </pre>
        </details>
        <h3>
          质量与适用限制
        </h3>
        <p v-if="origin">
          坐标：本版本使用局部米制坐标；数学原点 lon=
          {{origin[0]}}
          , lat=
          {{origin[1]}}
          , h=
          {{origin[2]}}
          m。历史版本中的名义0 m不代表已核验的椭球高。地理视图按本版本WGS84计算基准配准，卫星背景来源与年份在地图内标明；不据此认定现场配准精度。
        </p>
        <ul>
          <li v-for="limitation in result.limitations">
            {{limitation}}
          </li>
        </ul>
        <details v-if="result.background_reference?.matches?.length">
          <summary>
            实测背景来源与匹配（
            {{result.background_reference.matches.filter((row:Row)=>row.status==='matched').length}}
            /
            {{result.background_reference.matches.length}}
            ）
          </summary>
          <pre>
            {{JSON.stringify(result.background_reference,null,2)}}
          </pre>
        </details>
        <section v-if="result.noise_sensitivity" data-testid="noise-sensitivity-summary">
          <h4>实测背景敏感性诊断（不改原判决）</h4>
          <p>{{result.noise_sensitivity.frame_count}} 帧 · {{result.noise_sensitivity.variant_count}} 个参考模型 · 敏感信道 {{result.noise_sensitivity.sensitive_channel_count}} / {{result.noise_sensitivity.channel_count}} · 固定 {{result.noise_sensitivity.threshold_db}} dB 判决门限。</p>
          <p>{{result.noise_sensitivity.interpretation}}</p>
          <p>仅改变平滑尺度时，敏感信道 {{result.noise_sensitivity.smoothing_sensitive_channel_count??'待诊断'}} / {{result.noise_sensitivity.channel_count}}。±噪声扰动为工程压力测试，不是已测不确定度。</p>
          <a :href="'/api/compute/runs/'+runId+'/noise-sensitivity'">下载逐信道敏感性与背景扫描变化诊断</a>
        </section>
        <section v-if="result.field_generalization" data-testid="field-generalization-summary">
          <h4>逐站与跨时段留出诊断</h4>
          <p>逐站留出 {{result.field_generalization.spatial.evaluation_count}} 项；MAE {{fmt(result.field_generalization.spatial.mae_db)}} dB，RMSE {{fmt(result.field_generalization.spatial.rmse_db)}} dB；≤3 dB {{pct(result.field_generalization.spatial.within_3_db_ratio_all_points)}}，≤6 dB {{pct(result.field_generalization.spatial.within_6_db_ratio_all_points)}}。</p>
          <p>跨时段可预测 {{result.field_generalization.temporal.predicted_count}} / {{result.field_generalization.temporal.evaluation_count}}，缺失保留；RMSE {{fmt(result.field_generalization.temporal.rmse_db)}} dB。</p>
          <p>{{result.field_generalization.interpretation}}</p>
          <a :href="'/api/compute/runs/'+runId+'/field-generalization'">下载完整留出诊断</a>
        </section>
        <details v-if="result.input_failures?.length||result.unsupported_inputs?.length" open>
          <summary>
            输入失败与不支持格式
          </summary>
          <pre>
            {{JSON.stringify({failures:result.input_failures,unsupported:result.unsupported_inputs},null,2)}}
          </pre>
        </details>
        <details v-if="result.excluded?.length||result.issues?.length||result.conflicts?.length">
          <summary>
            排除、异常与身份冲突
          </summary>
          <pre>
            {{JSON.stringify({excluded:result.excluded,issues:result.issues,conflicts:result.conflicts},null,2)}}
          </pre>
        </details>
        <details>
          <summary>
            版本、来源与运行配置
          </summary>
          <pre>
            {{JSON.stringify(result.metadata,null,2)}}
          </pre>
          <pre>
            {{JSON.stringify(result.metrics,null,2)}}
          </pre>
        </details>
      </section>
      <section v-show="analysisTab==='records'">
        <h3>
          {{taskKind==='trajectory'?'定位与轨迹记录':'观测与判决记录'}}
        </h3>
        <p>
          {{taskKind==='occupancy'?'当前选中信道；其他信道请在主图切换。':'已读取全部分页记录。'}}
          记录保留完整编号及证据关联。
        </p>
        <label>
          搜索编号、设备或时刻
          <input v-model="recordSearch" aria-label="搜索记录">
        </label>
        <div class="analysis-table">
          <table>
            <thead>
              <tr>
                <th>
                  记录
                </th>
                <th>
                  时间
                </th>
                <th>
                  状态 / 值
                </th>
                <th>
                  操作
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="record in tableRecords" :key="record.record_id||record.observation_id">
                <td :title="record.record_id||record.observation_id">
                  {{(record.record_id||record.observation_id)?.slice(-12)}}
                  <small>
                    {{record.station_id||record.segment_id?.slice(-8)}}
                  </small>
                </td>
                <td>
                  {{timestamp(record.time_ns||record.start_ns)}}
                </td>
                <td>
                  {{stateNames[record.state]||record.fix_identity_state||(record.field_dbv_per_m??record.value)}}
                </td>
                <td>
                  <button @click="selectPoint(record)">
                    选中
                  </button>
                  <button @click="selectPoint(record);showEvidence().catch(fail)">
                    证据
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="workbench-actions">
          <button :disabled="!tableOffset" @click="tableOffset=Math.max(0,tableOffset-tablePageSize)">
            上一页
          </button>
          <span>
            {{Math.min(tableOffset+1,searchableRecords.length)}}
            —
            {{Math.min(tableOffset+tablePageSize,searchableRecords.length)}}
            /
            {{searchableRecords.length}}
          </span>
          <button :disabled="tableOffset+tablePageSize>=searchableRecords.length" @click="tableOffset+=tablePageSize">
            下一页
          </button>
        </div>
        <div v-if="taskKind==='trajectory'" class="identity-review">
          <h3>
            有依据的身份修订
          </h3>
          <p>
            当前所选记录
            {{evidenceId?.slice(-12)||'未选择'}}
            。修订生成新版本，保留旧版本。
          </p>
          <label>
            可信源编号
            <input aria-label="确认源编号" v-model="identitySource">
          </label>
          <label>
            独立身份依据
            <input aria-label="身份修订依据" v-model="identityReason">
          </label>
          <button @click="reviseIdentity().catch(fail)">
            生成身份修订版本
          </button>
        </div>
      </section>
    </PanelDrawer>
    <PanelDrawer :open="detailPanel==='evidence'" title="来源证据" wide @close="detailPanel=''">
      <p v-if="error" class="error" role="alert">
        {{error}}
      </p>
      <p :title="evidenceId">
        当前版本
        {{runId.slice(-8)}}
        · 记录
        {{evidenceId}}
      </p>
      <SelectedObjectDetails :object="selectedObject" :kind="taskKind"/>
      <pre v-if="evidence">
        {{JSON.stringify(evidence,null,2)}}
      </pre>
      <p v-else>
        正在查询来源证据；错误信息显示在主视图上方。
      </p>
    </PanelDrawer>
    <PanelDrawer :open="detailPanel==='support'" title="网格支撑与测量来源" @close="detailPanel=''">
      <SelectedObjectDetails :object="selectedObject" :kind="taskKind"/>
      <pre>
        {{JSON.stringify(selectedObject,null,2)}}
      </pre>
      <div v-for="identifier in (selectedObject?.observation_ids||[]).flat()" :key="identifier">
        <button :title="identifier" @click="evidenceId=identifier;showEvidence(identifier).catch(fail)">
          观测证据
          {{identifier.slice(-12)}}
        </button>
      </div>
    </PanelDrawer>
  </div>
</template>
