<script setup lang="ts">
/** 真实结果优先的三任务工作台；管理版本和任务，不进行物理计算或跨实验叠加。 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { api, type Row, states } from '../api';
import CalculationResults from './CalculationResults.vue';
import DataImportPanel from './DataImportPanel.vue';
import PanelDrawer from '../../../shared/components/PanelDrawer.vue';
import {workspaceLocation, updateWorkspaceLocation, BOOT_RETRY_INTERVAL_MS} from '../../../shared/lib/workspaceLocation';
type TaskKind = 'occupancy' | 'field' | 'trajectory';
const props=defineProps<{taskSelection?:string,workspaceRuns?:Record<string,string>,workspaceKey?:string,analysisMode?:string}>();
const emit = defineEmits(['legacy','module','context','selection','version','health','view']);
const definitions = [{ id: 'occupancy' as TaskKind, name: '频谱占用度分析与计算', short: '频谱占用度', icon: 'spectrum' },
    { id: 'field' as TaskKind, name: '区域场强融合', short: '区域场强融合', icon: 'field' },
    { id: 'trajectory' as TaskKind, name: '辐射源轨迹定位', short: '辐射源轨迹定位', icon: 'track' }];
const savedModule = localStorage.getItem('situation_module');
const requestedLocation = workspaceLocation(window.location.search);
const UI_BUILD_ID = __UI_BUILD_ID__;
const active = ref<TaskKind>((props.taskSelection as TaskKind) || requestedLocation.module || (definitions.some(task => task.id === savedModule) ? savedModule as TaskKind : 'occupancy'));
const connectionError = ref('');
const health = ref<Row>({}), configuration = ref<Row | null>(null), history = ref<Row[]>([]);
const selectedIds = reactive<Record<TaskKind, string>>({ occupancy: '', field: '', trajectory: '' });
const results = reactive<Record<TaskKind, Row | null>>({ occupancy: null, field: null, trajectory: null });
const visitedImports = reactive<Record<TaskKind, boolean>>({ occupancy: false, field: false, trajectory: false });
const resultView=ref<InstanceType<typeof CalculationResults>|null>(null);
const panel = ref(''), error = ref(''), notice = ref(''), busy = ref(false), loading = ref(true);
const selectedDefinition = computed(() => definitions.find(task => task.id === active.value)!);
const currentRun = computed(() => history.value.find(run => run.id === selectedIds[active.value]));
const result = computed(() => results[active.value]);
const moduleHistory = computed(() => history.value.filter(run => run.task === 'raw_compute' && run.config.task_kind === active.value));
const exports = computed(() => history.value.filter(run => run.task === 'raw_calculation_export' && run.config.parent_run_id === currentRun.value?.id));
const requestVersions: Record<TaskKind, number> = { occupancy: 0, field: 0, trajectory: 0 };
const loadedStatuses: Record<TaskKind, string> = { occupancy: '', field: '', trajectory: '' };
let timer: ReturnType<typeof setInterval> | undefined, refreshing = false, destroyed = false, initialSelection=true;
async function guard(operation: () => Promise<unknown>) { busy.value = true; error.value = ''; try {
    await operation();
}
catch (reason) {
    error.value = String(reason);
}
finally {
    busy.value = false;
} }
async function loadResult(kind: TaskKind, identifier: string) {
    const request = ++requestVersions[kind];
    const response = await api('/compute/runs/' + encodeURIComponent(identifier));
    if (destroyed || request !== requestVersions[kind] || selectedIds[kind] !== identifier)
        return;
    results[kind] = response.result || null;
    if(active.value===kind)emit('context',{task:kind,run:response.run,result:response.result});
    loadedStatuses[kind] = history.value.find(run => run.id === identifier)?.status || '';
}
async function refresh() {
    if (refreshing || destroyed)
        return;
    refreshing = true;
    try {
        const [status, runs] = await Promise.all([api('/health'), api('/compute/runs')]);
        if (destroyed)
            return;
        const currentConfiguration = !configuration.value || configuration.value.backend_build_id !== status.build_id ?
            await api('/compute/config') : configuration.value;
        configuration.value = {...currentConfiguration, runtime_worker_compatible: status.worker_alive && status.worker_build_matches === true};
        health.value = status;
        emit('health',status);
        for(const identifier of Object.values(props.workspaceRuns||{})){
            if(identifier&&!runs.some((run:Row)=>run.id===identifier)){const linked=await api('/compute/runs/'+encodeURIComponent(identifier));runs.push(linked.run);}
        }
        history.value = runs;
        if(initialSelection){
          if(!props.workspaceRuns&&!savedModule&&!requestedLocation.module){const recent=runs.find((run:Row)=>run.task==='raw_compute'&&['succeeded','partial'].includes(run.status));if(recent&&definitions.some(task=>task.id===recent.config.task_kind))active.value=recent.config.task_kind;}
          initialSelection=false;
        }
        for (const task of definitions) {
            if(props.workspaceRuns){selectedIds[task.id]=props.workspaceRuns[task.id]||'';continue;}
            if (!selectedIds[task.id]) {
                const candidates = runs.filter((run: Row) => run.task === 'raw_compute' && run.config.task_kind === task.id);
                const stored = localStorage.getItem('situation_version_' + task.id);
                const requested = requestedLocation.module === task.id ? requestedLocation.run : '';
                selectedIds[task.id] = candidates.find((run: Row) => run.id === requested)?.id || candidates.find((run: Row) => run.id === stored)?.id || candidates.find((run: Row) => ['succeeded', 'partial'].includes(run.status))?.id || candidates[0]?.id || '';
                if (requested && !candidates.some((run: Row) => run.id === requested)) notice.value = '指定版本不存在或不属于当前模块，已选择可用历史版本。';
            }
        }
        const kind = active.value, identifier = selectedIds[kind], run = runs.find((row: Row) => row.id === identifier);
        updateWorkspaceLocation(kind, identifier);
        if (identifier && (!results[kind] || loadedStatuses[kind] !== run?.status || ['queued', 'running', 'paused', 'interrupted'].includes(run?.status)))
            await loadResult(kind, identifier);
        if(!identifier)emit('context',{task:kind,run:null,result:null});
        else if(results[kind])emit('context',{task:kind,run,result:results[kind]});
        connectionError.value = '';
    }
    catch (reason) {
        health.value = {...health.value, worker_alive: false};
        throw reason;
    }
    finally {
        refreshing = false;
        loading.value = false;
    }
}
watch(active,value=>{emit('module',value);emit('selection',null);},{immediate:true});
watch(()=>[props.workspaceKey,JSON.stringify(props.workspaceRuns)],()=>{for(const task of definitions){++requestVersions[task.id];selectedIds[task.id]=props.workspaceRuns?.[task.id]||'';results[task.id]=null;}emit('selection',null);emit('context',{task:active.value,run:null,result:null});void guard(refresh);});
watch(()=>props.taskSelection,value=>{if(value&&definitions.some(task=>task.id===value)&&active.value!==value)void guard(()=>enter(value as TaskKind));});
async function enter(kind: TaskKind) { updateWorkspaceLocation(kind, selectedIds[kind]); active.value = kind; panel.value = ''; localStorage.setItem('situation_module', kind); await refresh(); }
function openImport() { visitedImports[active.value] = true; panel.value = 'import'; }
async function selectVersion(identifier: string) {
    const kind = active.value;
    emit('version',{task:kind,run_id:identifier});
    selectedIds[kind] = identifier;
    results[kind] = null;
    localStorage.setItem('situation_version_' + kind, identifier);
    updateWorkspaceLocation(kind, identifier);
    await loadResult(kind, identifier);
}
async function created(identifier: string) { panel.value = ''; notice.value = '任务已提交，后台按队列处理。'; await refresh(); await selectVersion(identifier); }
async function action(operation: string) {
    if (!currentRun.value)
        return;
    const run = await api('/compute/runs/' + currentRun.value.id + '/actions', { action: operation });
    if (operation === 'retry')
        await created(run.id);
    else
        await refresh();
}
async function removeRecord(run: Row) {
    if (!window.confirm('删除此版本或导出记录？原始文件与磁盘审计产物保留。'))
        return;
    const response = await fetch('/api/compute/runs/' + encodeURIComponent(run.id), { method: 'DELETE' });
    const outcome = await response.json();
    if (!response.ok)
        throw Error(outcome.detail || '删除失败');
    for (const task of definitions)
        if (outcome.removed_ids.includes(selectedIds[task.id])) {
            selectedIds[task.id] = '';
            results[task.id] = null;
            localStorage.removeItem('situation_version_' + task.id);
        }
    await refresh();
}
async function exportResult() { if (!currentRun.value)
    return; await api('/compute/exports', { run_id: currentRun.value.id }); await refresh(); }
async function copyIdentifier() { if (currentRun.value)
    await navigator.clipboard.writeText(currentRun.value.id); notice.value = '完整版本编号已复制。'; }
async function refreshAndSchedule() {
    try { await refresh(); }
    catch (reason) { connectionError.value = '后台暂未连接，正在自动重试。' + String(reason); }
    finally {
        if (!destroyed) timer = setTimeout(() => void refreshAndSchedule(), configuration.value?.settings.algorithm.resource.browser_poll_ms || BOOT_RETRY_INTERVAL_MS);
    }
}
defineExpose({openImport,openHistory:()=>{panel.value='history';},openExports:()=>{panel.value='exports';},openActivities:()=>resultView.value?.openActivities(),showEvidence:(identifier:string)=>resultView.value?.showEvidence(identifier)});
onMounted(() => void refreshAndSchedule());
onBeforeUnmount(() => { destroyed = true; if (timer)
    clearTimeout(timer); });
</script>
<template>
  <div class="situation-app">
    <header class="situation-header">
      <div class="platform-title">
        <span class="platform-mark">
          ∿
        </span>
        <div>
          <h1>
            电磁态势实验工作台
          </h1>
          <span>
            {{selectedDefinition.short}}
          </span>
        </div>
      </div>
      <div class="header-version" :title="currentRun?.id">
        <span>
          {{currentRun?.config.name||'尚未选择结果'}}
        </span>
        <button v-if="currentRun" class="version-code" @click="guard(copyIdentifier)">
          {{currentRun.id.slice(-8)}}
          ⧉
        </button>
      </div>
      <span class="connection-indicator" :class="{online:health.worker_alive&&health.worker_build_matches}" :title="'API '+(health.build_id||'未知')+' / worker '+(health.worker?.build_id||'未知')+' / UI '+UI_BUILD_ID">
        <i>
        </i>
        {{health.worker_alive?(health.worker_build_matches?'后台在线':'后台版本不一致'):'后台未连接'}}
        <small v-if="currentRun">
          {{states[currentRun.status]||currentRun.status}}
        </small>
      </span>
      <div class="header-actions">
        <button class="accent-button" @click="openImport">
          数据导入与计算
        </button>
        <button @click="panel='history'">
          历史版本
        </button>
        <button @click="panel='exports'">
          导出
        </button>
        <button class="quiet-button" @click="emit('legacy')">
          历史结果 ↗
        </button>
      </div>
    </header>
    <div v-if="error||connectionError||notice" class="situation-notification" :class="{error:!!error||!!connectionError}" role="status">
      <span>
        {{error||connectionError||notice}}
      </span>
      <button aria-label="关闭提示" @click="error='';notice=''">
        ✕
      </button>
    </div>
    <div class="situation-layout">
      <main class="situation-stage">
        <CalculationResults @view="frame=>emit('view',frame)" ref="resultView" @selection="record=>emit('selection',record)" v-if="result&&currentRun" :key="(workspaceKey||'')+active+currentRun.id" :workspace-key="workspaceKey" :result="result" :run-id="currentRun.id" :task-kind="active" @revised="identifier=>guard(()=>created(identifier))" @versions="panel='history'"/>
        <div v-else class="scene-empty">
          <div class="empty-grid">
          </div>
          <span class="empty-symbol">
            {{loading?'◌':'⌁'}}
          </span>
          <h2>
            {{loading?'正在读取真实结果':currentRun&&['queued','running'].includes(currentRun.status)?'后台正在计算':'本模块暂无可展示结果'}}
          </h2>
          <p>
            {{currentRun?.message||'选择本模块的观测文件，计算完成后在这里查看结果。'}}
          </p>
          <button class="accent-button" @click="openImport">
            导入本模块数据
          </button>
          <span class="coordinate-badge">
            本实验尚无对应结果 · 可在实验设置中关联历史版本
          </span>
        </div>
      </main>
      <aside class="situation-sidebar">
        <nav class="module-navigation" aria-label="任务模块">
          <button v-for="(task,index) in definitions" :key="task.id" :class="{selected:active===task.id}" :data-module="task.id" @click="guard(()=>enter(task.id))">
            <svg viewBox="0 0 32 32" aria-hidden="true">
              <path v-if="task.icon==='spectrum'" d="M3 24h26M5 21V13m5 8V6m6 15V10m5 11V3m5 18V14"/>
              <path v-else-if="task.icon==='field'" d="M5 5h22v22H5zM5 12h22M5 20h22M12 5v22M20 5v22"/>
              <path v-else d="M5 25l7-14 7 8 8-13M5 25h.1M12 11h.1M19 19h.1M27 6h.1"/>
            </svg>
            <span>
              <b>
                {{task.name}}
              </b>
              <small>
                {{history.find(run=>run.id===selectedIds[task.id])?states[history.find(run=>run.id===selectedIds[task.id])!.status]:'暂无结果'}}
              </small>
            </span>
            <em>
              0
              {{index+1}}
            </em>
          </button>
        </nav>
        <slot name="workspace-tools"/>
        <section class="compact-run-summary">
          <div class="section-label">
            当前计算
            <button class="quiet-button" @click="guard(refresh)" aria-label="刷新状态">
              ↻
            </button>
          </div>
          <template v-if="currentRun">
            <div class="run-name" :title="currentRun.config.name">
              {{currentRun.config.name}}
            </div>
            <div class="run-status">
              <span>
                {{states[currentRun.status]}}
              </span>
              <code :title="currentRun.id">
                {{currentRun.id.slice(-8)}}
              </code>
            </div>
            <progress v-if="['queued','running','paused','interrupted'].includes(currentRun.status)" :value="currentRun.progress" max="100">
            </progress>
            <p v-if="['queued','running','paused','interrupted','failed'].includes(currentRun.status)">
              {{currentRun.message}}
            </p>
            <p v-if="currentRun.error" class="error">
              {{currentRun.error}}
            </p>
            <div class="workbench-actions">
              <button v-if="['running','queued'].includes(currentRun.status)" @click="guard(()=>action('pause'))">
                暂停
              </button>
              <button v-if="['paused','interrupted','failed'].includes(currentRun.status)" @click="guard(()=>action('resume'))">
                检查点续跑
              </button>
              <button v-if="['failed','partial','cancelled'].includes(currentRun.status)" @click="guard(()=>action('retry'))">
                重试为新版本
              </button>
              <button v-if="['running','queued','paused','interrupted','failed'].includes(currentRun.status)" @click="guard(()=>action('cancel'))">
                取消
              </button>
            </div>
          </template>
          <p v-else>
            尚无计算任务
          </p>
        </section>
        <div id="result-sidebar" class="result-sidebar">
        </div>
        <div class="sidebar-foot">
          界面 {{UI_BUILD_ID}} · 版本与来源可追溯
        </div>
      </aside>
    </div>
    <PanelDrawer :open="panel==='import'" :title="selectedDefinition.short+' · 数据导入与计算'" wide @close="panel=''">
      <p v-if="analysisMode&&analysisMode!=='reconstruction'" class="limited-status">这里导入原始资料并运行重建；不会生成识别或预测结果。</p>
      <KeepAlive>
        <DataImportPanel v-if="configuration&&visitedImports[active]" :key="active" :task-kind="active" :configuration="configuration" @created="identifier=>guard(()=>created(identifier))"/>
      </KeepAlive>
    </PanelDrawer>
    <PanelDrawer :open="panel==='history'" :title="selectedDefinition.short+' · 历史版本'" @close="panel=''">
      <p>
        选择版本查看；切换模块时保留各自选择。
      </p>
      <article v-for="run in moduleHistory" :key="run.id" class="history-record" :class="{selected:run.id===currentRun?.id}">
        <button class="history-select" @click="guard(()=>selectVersion(run.id));panel=''">
          <strong>
            {{run.config.name}}
          </strong>
          <small>
            {{run.created}}
            ·
            {{run.id.slice(-8)}}
            ·
            {{states[run.status]}}
          </small>
        </button>
        <p>
          {{run.message}}
        </p>
        <code :title="run.id">
          {{run.id}}
        </code>
        <button :disabled="busy||['running','queued'].includes(run.status)" @click="guard(()=>removeRecord(run))">
          删除版本记录
        </button>
      </article>
      <p v-if="!moduleHistory.length">
        本模块暂无版本记录。
      </p>
    </PanelDrawer>
    <PanelDrawer :open="panel==='exports'" title="结果包与校验导出" @close="panel=''">
      <p v-if="analysisMode&&analysisMode!=='reconstruction'" class="limited-status">当前可导出的是历史重建依据；尚无识别或未来预测结果可导出。</p>
      <p :title="currentRun?.id">
        当前版本
        {{currentRun?.id.slice(-8)||'未选择'}}
        ；结果包包含版本、证据及校验清单。
      </p>
      <button class="accent-button" :disabled="!result||busy" @click="guard(exportResult)">
        生成校验结果包
      </button>
      <article v-for="exported in exports" :key="exported.id" class="history-record">
        <strong>
          {{states[exported.status]}}
        </strong>
        <p>
          {{exported.message}}
        </p>
        <a v-if="exported.status==='succeeded'" class="download-link" :href="'/api/compute/exports/'+exported.id+'/download'">
          下载已校验ZIP
        </a>
        <button :disabled="busy||['queued','running'].includes(exported.status)" @click="guard(()=>removeRecord(exported))">
          删除导出记录
        </button>
        <p v-if="exported.error" class="error">
          {{exported.error}}
        </p>
      </article>
    </PanelDrawer>
  </div>
</template>
