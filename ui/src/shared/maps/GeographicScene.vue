<script setup lang="ts">
/** 实际地理态势视图。输入已发布点/网格，输出图上选择与原米坐标查询；不估计身份和物理量。 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import * as L from 'leaflet';
import { type Row, timestamp } from '../services/http';
import { localToGeographic, geographicToLocal, rasterMesh,displayRecordLocation, type Origin, type GeodeticConfiguration } from './geographicDisplay';
import { placePointCards, hasConfirmedIdentity } from '../lib/resultNavigation';
import { GeographicRaster } from './geographicRaster';
import {workspaceLocation, updateDisplayLocation, BASEMAP_LOAD_TIMEOUT_MS} from '../lib/workspaceLocation';
import FieldPointFacts from './FieldPointFacts.vue';
import {paletteColor} from './fieldDisplay';
export type MapFieldRaster = {
    image: HTMLCanvasElement;
    geometry: Row;
    lines: {
        coords: number[][];
        value: number;
    }[];
    limits: number[];
    palette: string[];
    statePalette: string[];
    unit: string;
    categorical: boolean;
    values: (number | null)[][];
    stride: number;
    measurementLimits?:number[];
    supportBoundary?:{coords:number[][],value:number}[];
    stateValues?:(number|null)[][];
};
const props = defineProps<{
    origin: Origin;
    points: Row[];
    taskKind: string;
    raster: MapFieldRaster | null;
    selected: Row | null;
    pinned: Row[];
    playbackNs: string;
    measurements: boolean;
}>();
const emit = defineEmits<{
    select: [
        record: Row
    ];
    close: [
        record: Row
    ];
    pin: [
    ];
    query: [
        position: number[]
    ];
    hover: [
        position: number[]
    ];
    failure: [
        reason: unknown
    ];
}>();
const container = ref<HTMLElement | null>(null), mapElement = ref<HTMLElement | null>(null), configuration = shallowRef<Row | null>(null);
const basemapPreferenceKey = 'geographic_basemap_' + props.taskKind;
const requestedBasemap = workspaceLocation(window.location.search).basemap;
const basemap = ref(requestedBasemap || sessionStorage.getItem(basemapPreferenceKey) || 'satellite'), basemapState = ref('loading'), tileCount = ref(0), tileFailures=ref(0), opacity = ref(.7), cardPositions = ref<Row[]>([]), dismissed = ref<string[]>([]);
let basemapDeadline: ReturnType<typeof setTimeout> | undefined;
let map: L.Map | undefined, tileLayer: L.TileLayer | undefined, rasterLayer: GeographicRaster | undefined, observer: ResizeObserver | undefined, destroyed = false, initialFit = false;
const markers = new Map<string, L.CircleMarker>(), lines = new Map<string, L.Polyline>();
let selectionMarker: L.CircleMarker | undefined, currentMarker: L.CircleMarker | undefined, contours: L.LayerGroup | undefined;
const markerGeometry = new Map<string, {
    record: Row;
    location: L.LatLng;
}>();
const key = (record: Row) => String(record.record_id || record.observation_id || record.display_key);
const geodesy = computed(() => configuration.value?.wgs84 as GeodeticConfiguration | undefined);
const geometryUp = computed(() => props.taskKind === 'field' ? props.raster?.geometry.layer_z_m ?? null : null);
function positionFor(record:Row):L.LatLng{
 const location=displayRecordLocation(record,props.origin,geodesy.value!,geometryUp.value);
 return L.latLng(location.latitude_deg,location.longitude_deg);
}
function visible(record: Row) { return props.taskKind !== 'trajectory' || !record.time_ns || BigInt(record.time_ns) <= BigInt(props.playbackNs); }
function tooltip(record: Row, location: L.LatLng) {
    const element = document.createElement('div');
    element.textContent = (record.short_label || key(record).slice(-8)) + ' · ' + (record.station_id || record.source_id || '候选身份') + '\n' + (record.time_ns ? timestamp(record.time_ns) : '采集时刻见证据') + '\n' + location.lng.toFixed(6) + ', ' + location.lat.toFixed(6);
    element.style.whiteSpace = 'pre-line';
    return element;
}
function pointClick(record: Row) { emit('select', record); }
function rebuildPoints() {
    if (!map || !geodesy.value)
        return;
    for (const marker of markers.values())
        marker.remove();
    markers.clear();
    markerGeometry.clear();
    for (const record of props.points) {
        try {
            const location = positionFor(record), identifier = key(record);
            markerGeometry.set(identifier, { record, location });
            const pointColor=props.taskKind==='field'&&record.field_dbv_per_m!=null&&props.raster?.unit==='dBV/m'?'rgb('+paletteColor(record.field_dbv_per_m,props.raster.measurementLimits||props.raster.limits,props.raster.palette).join(',')+')':record.point_type==='forecast'?'#cfadff':'#36d6e7';
            const marker = L.circleMarker(location, { radius: props.taskKind === 'field' ? 8 : 5, weight: 2, color: '#d8fbff', fillColor: pointColor, fillOpacity: 1, bubblingMouseEvents: false });
            marker.on('click', () => pointClick(record));
            if (props.taskKind === 'field') {
                const label = document.createElement('span');
                label.textContent = record.short_label || record.station_id || identifier.slice(-8);
                marker.bindTooltip(label, { permanent: true, direction: 'top', className: 'receiver-point-label' });
            }
            else
                marker.bindTooltip(tooltip(record, location), { direction: 'top', className: 'geographic-point-tooltip' });
            markers.set(identifier, marker);
        }
        catch (reason) {
            emit('failure', reason);
        }
    }
    for (const line of lines.values())
        line.remove();
    lines.clear();
    if (props.taskKind === 'trajectory')
        for (const segment of new Set(props.points.map(record => record.segment_id))) {
            const records = props.points.filter(record => record.segment_id === segment);
            const line = L.polyline([], { color: records.some(record=>record.point_type==='forecast')?'#cfadff':'#51e2ee', weight: 3, opacity: .95, dashArray: records.some(record=>record.point_type==='forecast')||!records.every(hasConfirmedIdentity) ? '8 7' : undefined, interactive: false }).addTo(map);
            lines.set(String(segment), line);
        }
    updatePlayback();
    updateSelection();
    fitInitial();
}
function updatePlayback() {
    if (!map)
        return;
    for (const [identifier, marker] of markers) {
        const record = markerGeometry.get(identifier)!.record;
        const shown = visible(record) && (props.taskKind !== 'field' || props.measurements);
        if (shown && !map.hasLayer(marker))
            marker.addTo(map);
        if (!shown && map.hasLayer(marker))
            marker.remove();
        if (shown)
            marker.getElement()?.setAttribute('data-record-id', identifier);
    }
    if (props.taskKind === 'trajectory') {
        for (const [segment, line] of lines) {
            line.setLatLngs(props.points.filter(record => String(record.segment_id) === segment && visible(record)).map(record => markerGeometry.get(key(record))!.location));
        }
        const last = props.points.filter(visible).at(-1);
        if (last) {
            const location = markerGeometry.get(key(last))!.location;
            if (!currentMarker)
                currentMarker = L.circleMarker(location, { radius: 10, color: '#fff0ad', weight: 2, fillColor: '#5ce4e9', fillOpacity: .4, interactive: false }).bindTooltip('当前', { permanent: true, direction: 'bottom', className: 'receiver-point-label' }).addTo(map);
            else
                currentMarker.setLatLng(location);
        }
    }
    updateCards();
}
function updateSelection() {
    if (!map || !geodesy.value)
        return;
    if (selectionMarker) {
        selectionMarker.remove();
        selectionMarker = undefined;
    }
    if (props.selected && (props.selected.position_m || Number.isFinite(props.selected.longitude_deg)) && visible(props.selected))
        selectionMarker = L.circleMarker(positionFor(props.selected), { radius: 12, color: '#ffcf85', weight: 2, fillOpacity: 0, interactive: false }).addTo(map);
    updateCards();
}
function updateCards() {
    if (!map || !container.value || !geodesy.value)
        return;
    let chosen = [...props.pinned];
    if (props.selected && (props.selected.position_m || Number.isFinite(props.selected.longitude_deg)) && !chosen.some(record => key(record) === key(props.selected!)))
        chosen.push(props.selected);
    if (!chosen.length) {
        const candidates = props.points.filter(visible);
        if (candidates.length)
            chosen = [candidates[0], ...(candidates.length > 1 ? [props.taskKind === 'field' ? candidates[1] : candidates.at(-1)!] : [])];
    }
    const width = container.value.clientWidth, height = container.value.clientHeight;
    const positions = chosen.filter(record => visible(record) && !dismissed.value.includes(key(record))).map(record => { const location = positionFor(record); return { record, location, anchor: map!.latLngToContainerPoint(location) }; }).filter(point => point.anchor.x >= 0 && point.anchor.y >= 0 && point.anchor.x <= width && point.anchor.y <= height);
    const layout = placePointCards(positions.map(point => ({ x: point.anchor.x, y: point.anchor.y - 62 })), Math.max(280, width - (props.raster ? 140 : 20)), Math.max(180, height - 162), props.taskKind==='field'?290:170).map(layout => ({ ...layout, top: layout.top + 62 }));
    cardPositions.value = positions.map((point, index) => ({ ...point, ...layout[index] }));
}
function closeCard(record: Row) { dismissed.value.push(key(record)); emit('close', record); updateCards(); }
function escapeHtml(value: string) { const element = document.createElement('span'); element.textContent = value; return element.innerHTML; }
function changeBasemap() {
    if (!map || !configuration.value)
        return;
    if (basemapDeadline) clearTimeout(basemapDeadline);
    tileLayer?.off();
    tileLayer?.remove();
    tileLayer = undefined;
    tileCount.value = 0;tileFailures.value=0;
    if (basemap.value === 'none') {
        basemapState.value = 'offline';
        return;
    }
    const provider = basemap.value === 'custom' ? configuration.value.custom_basemap : configuration.value.satellite;
    if (!provider) {
        basemapState.value = 'unavailable';
        return;
    }
    basemapState.value = 'loading';
    const credit = escapeHtml(provider.attribution_text);
    const attribution = /^https:\/\//.test(provider.attribution_url || '') ? '<a href="' + escapeHtml(provider.attribution_url) + '" target="_blank" rel="noopener noreferrer">' + credit + '</a>' : credit;
    tileLayer = L.tileLayer(provider.url, { maxNativeZoom: provider.maximum_native_zoom, maxZoom: provider.maximum_zoom, attribution, noWrap: true, keepBuffer: 1 });
    tileLayer.on('loading',()=>{
        basemapState.value='loading';
        if (basemapDeadline) clearTimeout(basemapDeadline);
        basemapDeadline = setTimeout(() => {
            basemapState.value = tileCount.value ? 'partial' : 'unavailable';
        }, BASEMAP_LOAD_TIMEOUT_MS);
    });
    tileLayer.on('tileload',()=>{tileCount.value++;});
    tileLayer.on('load',()=>{
        if (basemapDeadline) clearTimeout(basemapDeadline);
        basemapState.value=tileCount.value?(tileFailures.value?'partial':'ready'):'unavailable';
    });
    tileLayer.on('tileerror', () => { tileFailures.value++;if (!tileCount.value)
        basemapState.value = 'unavailable'; });
    tileLayer.addTo(map);
}
function updateRaster() {
    if (!map || !geodesy.value)
        return;
    const raster = props.raster;
    if (!raster) {
        rasterLayer?.remove();
        rasterLayer = undefined;
        contours?.remove();
        return;
    }
    const mesh = rasterMesh(raster.geometry as any, props.origin, geodesy.value, configuration.value!.mesh_subdivisions);
    if (!rasterLayer)
        rasterLayer = new GeographicRaster(raster.image, mesh, opacity.value,configuration.value!.mesh_seam_overlap_px).addTo(map);
    else
        rasterLayer.update(raster.image, mesh);
    contours?.remove();
    contours = L.layerGroup(raster.lines.map(line => L.polyline(line.coords.map(position => { const location = localToGeographic(position, props.origin, geodesy.value!, geometryUp.value); return [location.latitude_deg, location.longitude_deg] as L.LatLngTuple; }), { color: '#e9f9ff', weight: 1, opacity: .6, interactive: false }))).addTo(map);
    for(const segment of raster.supportBoundary||[]){
        L.polyline(segment.coords.map(position=>{const location=localToGeographic(position,props.origin,geodesy.value!,geometryUp.value);return [location.latitude_deg,location.longitude_deg] as L.LatLngTuple;}),{color:'#79efc5',weight:1.5,opacity:.9,interactive:false}).addTo(contours);
    }
    fitInitial();
}
function fitInitial() {
    if (!map || !geodesy.value || initialFit)
        return;
    // 隐藏容器尚无布局时先不锁定范围，待ResizeObserver得到实际尺寸再定位
    if (!container.value || container.value.clientWidth <= 180 || container.value.clientHeight <= 180)
        return;
    const locations = [...markerGeometry.values()].map(point => point.location);
    if (props.raster) {
        const mesh = rasterMesh(props.raster.geometry as any, props.origin, geodesy.value, 1);
        locations.push(...mesh.vertices.map(vertex => L.latLng(vertex.location.latitude_deg, vertex.location.longitude_deg)));
    }
    if (!locations.length || (props.taskKind === 'field' && !props.raster && props.points.some(record => record.field_dbv_per_m != null)))
        return;
    initialFit = true;
    map.fitBounds(L.latLngBounds(locations), { padding: [85, 85], maxZoom: configuration.value!.initial_maximum_zoom, animate: false });
    updateCards();
}
function resetView() { initialFit = false; fitInitial(); }
function inspectTrack() { if (!map || !markerGeometry.size)
    return; map.fitBounds(L.latLngBounds([...markerGeometry.values()].map(point => point.location)), { padding: [100, 100], maxZoom: 21, animate: false }); updateCards(); }
watch(() => props.points, () => { try {
    rebuildPoints();
}
catch (reason) {
    emit('failure', reason);
} });
watch(() => props.raster, () => { try {
    updateRaster();
}
catch (reason) {
    emit('failure', reason);
} });
watch(() => props.playbackNs, () => { updatePlayback(); updateSelection(); });
watch(() => props.selected, () => { if (props.selected)
    dismissed.value = dismissed.value.filter(identifier => identifier !== key(props.selected!)); updateSelection(); });
watch(() => props.pinned, updateCards, { deep: true });
watch(() => props.measurements, updatePlayback);
watch(opacity, value => rasterLayer?.setOpacity(value));
watch(basemap, value => { sessionStorage.setItem(basemapPreferenceKey, value); updateDisplayLocation('basemap',value); changeBasemap(); });
onMounted(async () => {
    try {
        const response = await fetch('/map-display.json', {cache:'no-store'});
        if (!response.ok)
            throw Error('地图配置读取失败');
        configuration.value = await response.json();
        if (destroyed)
            return;
        basemap.value = requestedBasemap || sessionStorage.getItem(basemapPreferenceKey) || configuration.value!.default_basemap;
        map = L.map(mapElement.value!, { crs: L.CRS.EPSG3857, center: [props.origin[1], props.origin[0]], zoom: 15, maxZoom: 22, minZoom: 2, zoomControl: false, attributionControl: true, preferCanvas: false, fadeAnimation:false });
        L.control.zoom({ position: 'topright' }).addTo(map);
        L.control.scale({ position: 'bottomright', imperial: false }).addTo(map);
        map.attributionControl.setPrefix('Leaflet · WGS84 / EPSG:3857');
        map.on('move zoom resize', updateCards);
        map.on('click', (event: L.LeafletMouseEvent) => { if (props.taskKind === 'field')
            emit('query', geographicToLocal(event.latlng.lng, event.latlng.lat, props.origin, geodesy.value!, geometryUp.value)); });
        map.on('mousemove', (event: L.LeafletMouseEvent) => { if (props.taskKind === 'field')
            emit('hover', geographicToLocal(event.latlng.lng, event.latlng.lat, props.origin, geodesy.value!, geometryUp.value)); });
        changeBasemap();
        rebuildPoints();
        updateRaster();
        observer = new ResizeObserver(() => { map?.invalidateSize({ pan: false }); fitInitial(); updateCards(); });
        observer.observe(container.value!);
        await nextTick();
        map.invalidateSize({ pan: false });
    }
    catch (reason) {
        emit('failure', reason);
    }
});
onBeforeUnmount(() => { destroyed = true; if (basemapDeadline) clearTimeout(basemapDeadline); observer?.disconnect(); tileLayer?.off(); map?.off(); map?.remove(); map = undefined; markers.clear(); lines.clear(); });
defineExpose({ resetView });
</script>
<template>
  <div ref="container" class="geographic-scene" data-coordinate-reference="WGS84" :data-basemap-status="basemapState" :data-geographic-point-count="markerGeometry.size">
    <div ref="mapElement" class="geographic-map" aria-label="地理态势地图">
    </div>
    <div class="geographic-basemap-tools">
      <select aria-label="地理底图" v-model="basemap">
        <option value="satellite">
          卫星影像
        </option>
        <option v-if="configuration?.custom_basemap" value="custom">
          {{configuration.custom_basemap.name}}
        </option>
        <option value="none">
          仅数据图层（离线）
        </option>
      </select>
      <span>
        {{basemapState==='ready'?'影像已加载':basemapState==='partial'?'部分底图未加载':basemapState==='loading'?'正在加载底图':basemapState==='offline'?'离线数据图层':'底图暂不可用 · 数据仍可查看'}}
      </span>
      <button v-if="taskKind==='trajectory'" @click="inspectTrack">
        放大航迹
      </button>
      <button @click="resetView">
        定位数据
      </button>
      <button v-if="basemapState==='unavailable'||basemapState==='partial'" @click="changeBasemap">重试底图</button>
    </div>
    <div class="geographic-compass">
      N
      <span>
        ↑
      </span>
    </div>
    <div class="geographic-card-layer">
      <svg>
        <line v-for="card in cardPositions" :key="key(card.record)" :x1="card.anchor.x" :y1="card.anchor.y" :x2="card.anchor.x>card.left+card.width/2?card.left+card.width:card.left" :y2="card.top+card.height/2"/>
      </svg>
      <article v-for="card in cardPositions" :key="key(card.record)" class="geographic-callout" :style="{left:card.left+'px',top:card.top+'px',width:card.width+'px'}">
        <div>
          <b>
            {{card.record.short_label||key(card.record).slice(-8)}}
          </b>
          <button aria-label="关闭地图信息卡" @click="closeCard(card.record)">
            ✕
          </button>
        </div>
        <span>
          {{card.record.grid_i!==undefined?'估计网格':card.record.station_id||'航迹 '+card.record.track_id?.slice(-8)}}
        </span>
        <span>
          {{card.record.time_ns?timestamp(card.record.time_ns):'观测时刻见详情'}}
        </span>
        <span>
          {{card.location.lng.toFixed(6)}}
          °E ·
          {{card.location.lat.toFixed(6)}}
          °N
        </span>
        <strong>
          {{card.record.field_dbv_per_m!=null?card.record.field_dbv_per_m.toFixed(3)+' dBV/m':taskKind==='field'?(card.record.value!=null?card.record.value+' '+card.record.unit+'（未换算场强）':'暂无合格场强换算值'):hasConfirmedIdentity(card.record)?'身份依据已确认':'候选身份，未确认'}}
        </strong>
        <FieldPointFacts v-if="taskKind==='field'&&card.record.grid_i===undefined" :point="card.record"/>
        <button @click="pointClick(card.record)">
          查看数据详情 →
        </button>
      </article>
    </div>
    <div v-if="raster" class="geographic-field-legend">
      <b>
        {{raster.unit}}
      </b><small v-if="raster.unit==='dBV/m'">网格与测点共用</small>
      <template v-if="!raster.categorical">
        <i :style="{background:'linear-gradient(to top,'+raster.palette.join(',')+')'}">
        </i>
        <span>
          {{raster.limits[1].toFixed(1)}}
        </span>
        <span>
          {{raster.limits[0].toFixed(1)}}
        </span>
      </template>
      <ul v-else>
        <li v-for="(label,index) in ['无有效值','测量位置后验','测量支撑估计','模型外推']" :key="label">
          <em :style="{background:raster.statePalette[index]}">
          </em>
          {{label}}
        </li>
      </ul>
      <label>
        图层透明度
        <input aria-label="场图透明度" type="range" min="0.15" max="1" step="0.05" v-model.number="opacity">
      </label>
    </div>
    <div class="geographic-basis-note" title="按本版本WGS84计算基准配准，不代表高度或现场配准精度已核验">
      WGS84计算配准
      <span v-if="basemap==='satellite'">
        · EOX 2016 · 约10 m · 非实时影像
      </span>
    </div>
  </div>
</template>
