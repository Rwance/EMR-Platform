<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, reactive, ref, watch} from 'vue';
import InputRecordChart from './InputRecordChart.vue';
import InputSpatialPreview from './InputSpatialPreview.vue';
import {api, type Row, states,timestamp} from '../api';
type TaskKind = 'occupancy' | 'field' | 'trajectory';
const emit = defineEmits(['legacy']);
const taskDefinitions = [
  {id:'occupancy' as TaskKind, number:'01', name:'频谱占用度', subtitle:'计算与分析', mark:'▥',
    description:'从采样数据出发，保留信号、噪声与有效观测的边界。',
    input:'IQ＋XML · SHR · WAV / 文本IQ', output:'频谱帧 / 采集参数 / 扫描记录',
    note:'本阶段准备输入，尚不将片段解析作为600秒比赛占用结果。'},
  {id:'field' as TaskKind, number:'02', name:'区域场强融合', subtitle:'测量与空间支撑', mark:'⊞',
    description:'先厘清测量单位、位置和标定，再建立有支撑的空间场。',
    input:'SHR · DP · 定位明细接收量 · 台站表', output:'接收量 / 测量位置 / 标定缺口',
    note:'dBμV、接收功率与场强分别显示；无标定不生成场强热力图。'},
  {id:'trajectory' as TaskKind, number:'03', name:'辐射源运动轨迹', subtitle:'定位与关联', mark:'⌁',
    description:'区分设备定位、方向观测和参考位置，保留每一个证据。',
    input:'LocDetailData · DP · XLSX · RTK CSV', output:'定位候选 / 测向候选 / 参考位置',
    note:'RTK只作为参考；模板编号不自动等同于辐射源身份。'}
];
const activeTask = ref<TaskKind | null>(null);
const definition = computed(()=>taskDefinitions.find(task=>task.id===activeTask.value));
const configuration = ref<Row | null>(null);
const health = ref<Row>({});
const summary = ref<Row>({file_count:0,total_bytes:0,formats:[]});
const candidates = ref<Row>({rows:[],total:0,limit:50});
const taskRuns = ref<Row[]>([]);
const selectedFiles = reactive<Record<TaskKind,string[]>>({occupancy:[],field:[],trajectory:[]});
const currentRunIds = reactive<Record<TaskKind,string>>({occupancy:'',field:'',trajectory:''});
const taskResults = reactive<Record<TaskKind,Row | null>>({occupancy:null,field:null,trajectory:null});
const search = ref(''), extension = ref(''), pageOffset = ref(0), rootId = ref('0');
const directoryPath = ref(''), directoryEntries = ref<Row[]>([]);
const directoryOffset=ref(0),directoryTotal=ref(0);
const startRecord = ref(0), recordLimit = ref(16), busy = ref(false), error = ref(''), notice = ref('');
const currentManifest = ref<Row | null>(null), selectedRecordIndex = ref(0);
const selectedFileId = ref(''), loadingResult = ref(false);
let pollTimer:ReturnType<typeof setInterval> | undefined;
let searchTimer:ReturnType<typeof setTimeout> | undefined;
let listGeneration = 0;
const currentRun = computed(()=>taskRuns.value.find(run=>run.id===(activeTask.value ? currentRunIds[activeTask.value] : '')));
const currentResult = computed(()=>activeTask.value ? taskResults[activeTask.value] : null);
const activeRuns = computed(()=>taskRuns.value.filter(run=>['running','queued'].includes(run.status)));
const displayedRecord = computed(()=>currentManifest.value?.records.find((record:Row)=>record.record_index===selectedRecordIndex.value));
const selectedCount = computed(()=>activeTask.value ? selectedFiles[activeTask.value].length : 0);
const extensionOptions = computed(()=>configuration.value?.task_extensions[activeTask.value || 'occupancy'] || []);
const selectedRunTask = computed(()=>currentRun.value?.config.task_kind);
function formatSize(value:number) {
  const units=['B','KiB','MiB','GiB'];let unitIndex=0;let scaled=value;
  while(scaled>=1024 && unitIndex<units.length-1){scaled/=1024;unitIndex+=1;}
  return new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2}).format(scaled)+' '+units[unitIndex];
}
const receiverRows=computed(()=>displayedRecord.value?.receivers || (displayedRecord.value?.received_level_dbuv!==undefined ? [displayedRecord.value] : []));
const taskName = (taskKind:string)=>taskDefinitions.find(task=>task.id===taskKind)?.name || '共享目录索引';
const kindNames:Row = {SpectrumFrame:'数字频谱帧',SpectrumSweep:'原生频谱扫描',ReceivedSpectrumObservation:'接收频谱测量',
  ReceiverLevelBundle:'多接收机电平',ReceivedLevelObservation:'接收电平观测',LocationFixCandidate:'设备定位候选',
  BearingObservationCandidate:'设备测向候选',ReferencePosition:'RTK参考位置',StationTableCandidate:'台站/目标报告表',
  UnknownTrackContainer:'待定义轨迹格式',WaveContainer:'WAV容器',TextIQHeader:'文本IQ头',AcquisitionMetadata:'采集元数据',DatabaseSchemaReference:'数据库结构参考'};
const qualityNames:Row = {1:'缺测',2:'无效',4:'未标定',8:'时间待核实',16:'噪声未验证',32:'条件/格式未满足',64:'估计',128:'身份未确认'};
const qualityLabels = (quality:number)=>Object.entries(qualityNames).filter(([bit])=>(quality & Number(bit))!==0).map(([,label])=>label).join(' · ') || '字段校验通过';

async function perform(operation:()=>Promise<unknown>) {
  error.value='';busy.value=true;
  try {await operation();} catch(reason) {error.value=String(reason);} finally {busy.value=false;}
}
async function refreshState() {
  const [healthResponse,summaryResponse,runsResponse]=await Promise.all([api('/health'),api('/workbench/catalog/summary'),api('/workbench/runs')]);
  health.value=healthResponse;summary.value=summaryResponse;taskRuns.value=runsResponse;
  for(const task of taskDefinitions) {
    if(!currentRunIds[task.id]) currentRunIds[task.id]=runsResponse.find((run:Row)=>run.config.task_kind===task.id)?.id || '';
  }
  const taskKind=activeTask.value;
  const run=currentRun.value;
  if(taskKind && run && ['succeeded','partial'].includes(run.status) && taskResults[taskKind]?.metadata?.run_id!==run.id) {
    loadingResult.value=true;
    try {
      const response=await api('/runs/'+run.id+'/result');
      if(activeTask.value===taskKind && currentRunIds[taskKind]===run.id) taskResults[taskKind]=response;
    } finally {loadingResult.value=false;}
  }
}
async function loadCandidateFiles() {
  if(!activeTask.value)return;
  const generation=++listGeneration;
  const query=new URLSearchParams({task_kind:activeTask.value,search:search.value,extension:extension.value,offset:String(pageOffset.value)});
  const response=await api('/workbench/catalog/files?'+query);
  if(generation===listGeneration)candidates.value=response;
}
async function enterTask(taskKind:TaskKind) {
  activeTask.value=taskKind;search.value='';extension.value='';pageOffset.value=0;
  currentManifest.value=null;selectedFileId.value='';startRecord.value=0;
  await Promise.all([loadCandidateFiles(),refreshState()]);
}
function toggleFile(identifier:string) {
  if(!activeTask.value)return;
  const selection=selectedFiles[activeTask.value];
  const position=selection.indexOf(identifier);
  if(position>=0)selection.splice(position,1);else selection.push(identifier);
}
async function scanDirectory() {
  const response=await api('/workbench/catalog/scans',{root_id:rootId.value,relative_path:directoryPath.value});
  notice.value='已建立只读目录任务。仅登记文件和探测头，不复制原始资料。任务 '+response.id.slice(-8);
  await refreshState();
}
async function browseDirectory(relativePath:string,offset=0) {
  directoryPath.value=relativePath;
  const response=await api('/source-tree?'+new URLSearchParams({root_id:rootId.value,relative_path:relativePath,limit:'100',offset:String(offset)}));
  directoryEntries.value=response.entries;directoryOffset.value=offset;directoryTotal.value=response.total;
}
async function submitParse() {
  const taskKind=activeTask.value;
  if(!taskKind)return;
  const response=await api('/workbench/parses',{task_kind:taskKind,catalog_file_ids:selectedFiles[taskKind],start_record:startRecord.value,record_limit:recordLimit.value,name:taskName(taskKind)+'输入'});
  currentRunIds[taskKind]=response.id;taskResults[taskKind]=null;currentManifest.value=null;
  notice.value='仅处理本任务选中的真实文件窗口，任务已进入单工作进程队列。';
  await refreshState();
}
async function controlRun(runId:string,action:string) {
  await api('/workbench/runs/'+runId+'/actions',{action});await refreshState();
}
async function openFileResult(fileId:string) {
  const taskKind=activeTask.value;
  if(!taskKind)return;
  const runId=currentRunIds[taskKind];
  const response=await api(`/workbench/runs/${runId}/files/${fileId}`);
  if(taskKind!==activeTask.value || runId!==currentRunIds[taskKind])return;
  selectedFileId.value=fileId;currentManifest.value=response;
  selectedRecordIndex.value=response.records[0]?.record_index ?? 0;
}
async function selectHistory(runId:string) {
  if(!activeTask.value)return;
  const history=taskRuns.value.find(run=>run.id===runId);
  if(history){selectedFiles[activeTask.value]=[...history.config.catalog_file_ids];startRecord.value=history.config.start_record;recordLimit.value=history.config.record_limit;}
  currentRunIds[activeTask.value]=runId;taskResults[activeTask.value]=null;currentManifest.value=null;await refreshState();
}
function nextWindow() {
  if(!currentManifest.value || !activeTask.value)return;
  startRecord.value=currentManifest.value.next_record;selectedFiles[activeTask.value]=[selectedFileId.value];
  notice.value='下一窗口已填入；确认后点击“解析所选窗口”。';
}
function downloadManifest() {
  if(!currentManifest.value)return;
  const url=URL.createObjectURL(new Blob([JSON.stringify(currentManifest.value,null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='任务输入清单-'+selectedFileId.value.slice(0,8)+'.json';link.click();URL.revokeObjectURL(url);
}
watch([search,extension],()=>{pageOffset.value=0;if(searchTimer)clearTimeout(searchTimer);searchTimer=setTimeout(()=>void perform(loadCandidateFiles),250);});
onMounted(()=>void perform(async()=>{
  const response=await api('/workbench/config');configuration.value=response;recordLimit.value=response.settings.algorithm.resource.default_record_limit;
  await refreshState();await browseDirectory('');
  pollTimer=setInterval(()=>{if(!busy.value)void refreshState().catch(reason=>error.value=String(reason));},response.settings.algorithm.resource.browser_poll_ms);
}));
onBeforeUnmount(()=>{if(pollTimer)clearInterval(pollTimer);if(searchTimer)clearTimeout(searchTimer);});
</script>

<template>
<div class="workbench-shell">
  <aside class="workbench-sidebar">
    <button class="workbench-brand" @click="activeTask=null"><span class="workbench-logo">∿</span><span>电磁态势<small>融合重建工作台</small></span></button>
    <span class="workbench-nav-label">任务空间 / WORKSPACES</span>
    <button class="workbench-nav" :class="{selected:!activeTask}" @click="activeTask=null">◈　任务大厅</button>
    <button v-for="task in taskDefinitions" :key="task.id" class="workbench-nav" :class="{selected:activeTask===task.id}" @click="perform(()=>enterTask(task.id))"><span>{{task.number}}</span>{{task.name}}</button>
    <div class="workbench-sidebar-bottom"><span :class="health.worker_alive?'workbench-online':'workbench-offline'">●</span> {{health.worker_alive?'单工作进程在线':'工作进程未连接'}}<small>本地原始数据 · 只读访问<br>输入独立 / 来源可追溯</small><button @click="emit('legacy')">已有分析与历史结果 ↗</button></div>
  </aside>
  <main class="workbench-main">
    <header class="workbench-topbar"><span>SUİZHOU / ELECTROMAGNETIC ENVIRONMENT</span><div><b>LOCAL</b><span>离线工作空间</span></div></header>
    <div v-if="error" class="workbench-message error" role="alert">{{error}}<button @click="error=''">关闭</button></div>
    <div v-if="notice" class="workbench-message notice" role="status">{{notice}}<button @click="notice=''">关闭</button></div>

    <template v-if="!activeTask">
      <section class="workbench-hero"><div><span class="workbench-overline">电磁态势融合重建 / 数据接入阶段</span><h1>从真实观测，进入三个任务。</h1><p>各任务独立选择资料、解析数据。共享的是只读数据底座，<br>不是一份混合输入，也不是一组预设结果。</p><div class="workbench-hero-tags"><span>原地读取</span><span>单进程处理</span><span>检查点续跑</span></div></div><div class="workbench-radar" aria-hidden="true"><div class="radar-ring"></div><div class="radar-ring second"></div><div class="radar-ring third"></div><div class="radar-axis horizontal"></div><div class="radar-axis vertical"></div><span class="radar-dot first"></span><span class="radar-dot second"></span><span class="radar-dot third"></span><span class="radar-caption">SIGNAL OBSERVATION</span></div></section>
      <div class="workbench-stats"><article><span>共享目录已登记</span><b>{{summary.file_count.toLocaleString()}}<small>个文件</small></b></article><article><span>原始资料索引体积</span><b>{{formatSize(summary.total_bytes)}}</b></article><article><span>当前后台任务</span><b>{{activeRuns.length}}<small>项 / 单工作进程</small></b></article><article><span>原始文件复制</span><b>0<small>字节 / 原地访问</small></b></article></div>
      <div class="workbench-section-heading"><h2>选择任务入口</h2><span>三个独立输入工作区</span></div>
      <div class="workbench-task-grid"><button v-for="task in taskDefinitions" :key="task.id" class="workbench-task-card" :data-task="task.id" @click="perform(()=>enterTask(task.id))"><span class="task-card-number">TASK {{task.number}} <span>↗</span></span><span class="task-card-mark">{{task.mark}}</span><h2>{{task.name}}</h2><h3>{{task.subtitle}}</h3><p>{{task.description}}</p><div class="task-card-input"><span>输入资料</span><p>{{task.input}}</p></div><strong>进入任务工作区　→</strong></button></div>
      <section class="workbench-bottom-note"><b>当前交付范围</b><p>真实文件目录、任务输入解析和来源检查。场强标定、辐射源身份和比赛精度按实际证据说明；没有输入支撑时，不生成补满的场图或轨迹。</p><button :disabled="busy" @click="perform(scanDirectory)">建立 / 更新共享目录索引</button></section>
    </template>

    <template v-else>
      <section class="workbench-task-heading"><div><span class="workbench-overline">TASK {{definition?.number}} / 独立输入工作区</span><h1>{{definition?.name}}<em>{{definition?.subtitle}}</em></h1><p>{{definition?.note}}</p></div><button @click="activeTask=null">← 返回任务大厅</button></section>
      <div class="workbench-flow"><span class="active">01 选择原始资料</span><i>→</i><span>02 解析所选窗口</span><i>→</i><span>03 查看记录与来源</span><b>本阶段不自动混合三个任务</b></div>
      <div class="workbench-task-layout">
        <section class="workbench-panel workbench-file-panel"><div class="workbench-panel-heading"><h2>本任务的原始资料</h2><span>{{candidates.total.toLocaleString()}} 个候选文件</span></div><p>仅建立路径引用，文件保留在原始位置。可跨目录多选，其他任务保留各自选择。</p>
          <details class="workbench-directory"><summary>浏览原始目录 / 更新索引</summary><label>原始数据根目录<select v-model="rootId"><option v-for="root in configuration?.roots" :value="root.id">{{root.path}}</option></select></label><div class="workbench-directory-path"><button @click="perform(()=>browseDirectory(''))">根目录</button><span>{{directoryPath||'全部原始数据'}}</span></div><div class="workbench-folder-list"><button v-if="directoryPath" @click="perform(()=>browseDirectory(directoryPath.split('/').slice(0,-1).join('/')))">↑ 上级目录</button><button v-for="entry in directoryEntries.filter(entry=>entry.directory)" :key="entry.relative_path" @click="perform(()=>browseDirectory(entry.relative_path))">▱ {{entry.name}}</button></div><div class="workbench-actions"><button :disabled="directoryOffset===0" @click="perform(()=>browseDirectory(directoryPath,Math.max(0,directoryOffset-100)))">上一页目录</button><span>{{directoryOffset+1}}—{{Math.min(directoryOffset+100,directoryTotal)}} / {{directoryTotal}}</span><button :disabled="directoryOffset+100>=directoryTotal" @click="perform(()=>browseDirectory(directoryPath,directoryOffset+100))">下一页目录</button></div><div class="workbench-actions"><button :disabled="busy" @click="perform(scanDirectory)">索引当前目录</button><button @click="search=directoryPath">筛选当前目录文件</button></div></details>
          <div class="workbench-search"><input v-model="search" aria-label="文件名称或路径" placeholder="搜索文件名称、频率目录或相对路径"><select v-model="extension" aria-label="文件类型"><option value="">全部适用格式</option><option v-for="format in extensionOptions" :value="format">{{format}}</option></select><button @click="perform(loadCandidateFiles)">刷新文件</button></div>
          <div class="workbench-file-table"><table><thead><tr><th>选择</th><th>原始路径 / 格式</th><th>体积</th></tr></thead><tbody><tr v-for="file in candidates.rows" :key="file.catalog_file_id"><td><input type="checkbox" :aria-label="'选择 '+file.relative_path" :checked="selectedFiles[activeTask].includes(file.catalog_file_id)" @change="toggleFile(file.catalog_file_id)"></td><td><span>{{file.relative_path}}</span><small>{{file.extension}} · {{file.catalog_file_status==='changed'?'来源已变化，待重新解析':'原地索引'}} · 修订{{file.revision}}</small></td><td>{{formatSize(file.size_bytes)}}</td></tr></tbody></table><p v-if="!candidates.rows.length" class="workbench-empty">没有符合筛选的文件。首次使用请先建立共享目录索引。</p></div>
          <div class="workbench-actions pagination"><button :disabled="pageOffset===0" @click="pageOffset=Math.max(0,pageOffset-candidates.limit);perform(loadCandidateFiles)">上一页</button><span>{{pageOffset+1}}—{{Math.min(pageOffset+candidates.limit,candidates.total)}} / {{candidates.total}}</span><button :disabled="pageOffset+candidates.limit>=candidates.total" @click="pageOffset+=candidates.limit;perform(loadCandidateFiles)">下一页</button><button :disabled="!selectedCount" @click="selectedFiles[activeTask]=[]">清空本任务选择</button></div>
          <div class="workbench-window"><label>起始记录号（0起始）<input v-model.number="startRecord" aria-label="起始记录号" type="number" min="0"></label><label>本次每文件最多记录数<input v-model.number="recordLimit" aria-label="窗口记录数" type="number" min="1" :max="configuration?.settings.algorithm.resource.maximum_record_limit"></label><button class="workbench-primary" :disabled="busy||!selectedCount||['running','queued'].includes(currentRun?.status)" @click="perform(submitParse)">解析所选窗口（{{selectedCount}} 个文件）</button></div><small>IQ记录为配置长度的短时帧；Loc为定位记录；DP为信号条目；SHR为扫描；表格为数据行。不会全量展开原始文件。</small>
        </section>
        <aside class="workbench-panel workbench-run-panel"><h2>本任务处理状态</h2><p>{{definition?.output}}</p><div v-if="currentRun" class="workbench-run-state"><span class="workbench-state" :class="currentRun.status">{{states[currentRun.status]||currentRun.status}}</span><p>{{currentRun.message}}</p><progress :value="currentRun.progress" max="100"></progress><small>{{currentRun.progress}}% · {{currentRun.id.slice(-10)}}</small><p v-if="currentRun.error" class="workbench-error">{{currentRun.error}}</p><div class="workbench-actions"><button v-if="['running','queued'].includes(currentRun.status)" @click="perform(()=>controlRun(currentRun!.id,'pause'))">暂停</button><button v-if="['paused','failed','interrupted','cancelled'].includes(currentRun.status)" @click="perform(()=>controlRun(currentRun!.id,'resume'))">从检查点续跑</button><button v-if="['running','queued'].includes(currentRun.status)" @click="perform(()=>controlRun(currentRun!.id,'cancel'))">取消</button></div></div><p v-else class="workbench-empty">选择本任务需要的真实文件后启动解析。</p>
          <h3>独立任务历史</h3><button v-for="run in taskRuns.filter(run=>run.config.task_kind===activeTask)" :key="run.id" class="workbench-history" :class="{selected:currentRun?.id===run.id}" @click="perform(()=>selectHistory(run.id))"><span>{{run.config.name}}<small>{{run.created.slice(0,19)}} UTC · {{run.id.slice(-8)}}</small></span><b>{{states[run.status]}}</b></button><details v-if="taskRuns.some(run=>run.task==='raw_catalog')"><summary>共享目录扫描任务</summary><div v-for="run in taskRuns.filter(run=>run.task==='raw_catalog').slice(0,3)"><p>{{states[run.status]}} · {{run.message}}</p><button v-if="['running','queued'].includes(run.status)" @click="perform(()=>controlRun(run.id,'pause'))">暂停扫描</button><button v-if="['paused','failed','interrupted','cancelled'].includes(run.status)" @click="perform(()=>controlRun(run.id,'resume'))">继续扫描</button></div></details>
        </aside>
      </div>
      <section class="workbench-panel workbench-results"><div class="workbench-panel-heading"><div><span class="workbench-overline">PARSED INPUTS</span><h2>解析记录与来源</h2></div><span>当前任务：{{taskName(activeTask)}}</span></div><p v-if="loadingResult">正在校验并加载已发布输入清单……</p><p v-else-if="!currentResult" class="workbench-empty">尚无本任务的已发布解析结果；后台运行时会显示真实进度，不生成预设图表。</p>
        <template v-else><div class="workbench-record-tags"><span v-for="(count,kind) in currentResult.record_kind_counts" :key="kind">{{kindNames[kind]||kind}}：{{count}} 条</span></div><div class="workbench-result-files"><button v-for="file in currentResult.files" :key="file.catalog_file_id" :class="{selected:selectedFileId===file.catalog_file_id}" @click="perform(()=>openFileResult(file.catalog_file_id))"><span>{{file.relative_path}}</span><b>{{file.record_count}} 条 →</b></button></div><div v-if="currentResult.data_quality.length" class="workbench-issues"><h3>未解析的文件及原因</h3><p v-for="issue in currentResult.data_quality">{{issue.relative_path}}：{{issue.reason}}</p></div>
        <template v-if="currentManifest"><div class="workbench-panel-heading"><h3>{{currentManifest.relative_path}}</h3><div class="workbench-actions"><button @click="nextWindow">准备下一窗口</button><button @click="downloadManifest">下载输入清单</button></div></div><p>仅当前记录窗口；下次起始记录号 {{currentManifest.next_record}}。原始文件 {{formatSize(currentManifest.source_size_bytes)}}，未复制。</p>
          <InputSpatialPreview v-if="activeTask!=='occupancy'" :records="currentManifest.records" :task-kind="activeTask"/>
          <article v-if="displayedRecord" class="workbench-readable-fields"><h3>当前记录 #{{displayedRecord.record_index}} · {{kindNames[displayedRecord.record_kind]}}</h3><div class="workbench-record-tags"><span v-if="displayedRecord.time_ns">{{displayedRecord.time_basis==='device_epoch_milliseconds_nominal'?'设备名义时间（同步待核实）：':''}}{{timestamp(displayedRecord.time_ns)}}</span><span v-if="displayedRecord.raw_time_text">原始时间（时区待核实）：{{displayedRecord.raw_time_text}}</span><span v-if="displayedRecord.frequency_hz">中心频率 {{(displayedRecord.frequency_hz/1e6).toFixed(6)}} MHz</span><span v-if="displayedRecord.longitude_deg">经度 {{displayedRecord.longitude_deg}}° / 纬度 {{displayedRecord.latitude_deg}}°</span></div><table v-if="receiverRows.length"><thead><tr><th>设备编号</th><th>接收电平 / dBμV</th><th>设备角度 / °（定义以质量说明为准）</th><th>经度 / 纬度</th></tr></thead><tbody><tr v-for="(receiver,index) in receiverRows" :key="index"><td>{{receiver.station_id||'未提供'}}</td><td>{{receiver.received_level_dbuv}}</td><td>{{receiver.device_angle_deg}}</td><td>{{receiver.longitude_deg}} / {{receiver.latitude_deg}}</td></tr></tbody></table><p v-if="receiverRows.length">上表是原始接收电平，不是dBV/m场强；缺少标定时不会进入场强融合。</p></article>
          <div class="workbench-record-layout"><div class="workbench-record-list"><button v-for="record in currentManifest.records" :key="record.record_index" :class="{selected:selectedRecordIndex===record.record_index}" @click="selectedRecordIndex=record.record_index"><b>#{{record.record_index}}　{{kindNames[record.record_kind]||record.record_kind}}</b><small>{{qualityLabels(record.quality)}}</small></button></div><div v-if="displayedRecord" class="workbench-record-detail"><div class="workbench-record-tags"><span>{{kindNames[displayedRecord.record_kind]||displayedRecord.record_kind}}</span><span>{{displayedRecord.value_unit||'保留原始字段单位'}}</span></div><InputRecordChart :record="displayedRecord" :run-id="currentRunIds[activeTask]" :file-id="selectedFileId"/><ul class="workbench-limitations"><li v-for="limitation in displayedRecord.limitations">{{limitation}}</li></ul><details><summary>展开完整解析字段与来源证据</summary><pre>{{JSON.stringify(displayedRecord,null,2)}}</pre></details></div></div><p v-if="!currentManifest.records.length" class="workbench-empty">当前记录窗口超出文件可读记录范围，没有生成记录。请调整起始记录号。</p>
        </template></template>
      </section>
    </template>
    <footer class="workbench-footer"><span>电磁态势融合重建 · 真实输入工作台</span><span>目录是索引，解析有证据，能力有边界。</span></footer>
  </main>
</div>
</template>
