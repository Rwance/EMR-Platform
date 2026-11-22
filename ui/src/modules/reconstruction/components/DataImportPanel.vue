<script setup lang="ts">
/** 各模块独立的导入和参数表单；复用原上传及原地读取协议，不启动隐式计算。 */
import { onMounted, reactive, ref } from 'vue';
import { sha256 } from '@noble/hashes/sha256';
import { api, type Row, states } from '../api';
import FieldHeightSettings from './FieldHeightSettings.vue';
type TaskKind = 'occupancy' | 'field' | 'trajectory';
const props = defineProps<{
    taskKind: TaskKind;
    configuration: Row;
}>();
const emit = defineEmits<{
    created: [
        identifier: string
    ];
}>();
const active = ref<TaskKind>(props.taskKind), configuration = props.configuration;
const inputs = reactive<Record<TaskKind, File[]>>({ occupancy: [], field: [], trajectory: [] });
const imports = reactive<Record<TaskKind, Row | null>>({ occupancy: null, field: null, trajectory: null });
const references = reactive<Record<TaskKind, string[]>>({ occupancy: [], field: [], trajectory: [] });
const busy = ref(false), error = ref(''), notice = ref(''), uploadProgress = ref('');
const name = ref('真实资料任务'), limit = ref(''), options = ref('{}'), sourcePath = ref(''), entries = ref<Row[]>([]), serverSelection = ref<string[]>([]);
const analysisProfile = ref(props.taskKind === 'field' ? 'diagnostic' : 'competition'), competitionStart = ref(''), competitionStartNs = ref('');
const fieldEstimator = ref('residual_gp'), fieldBandLowMhz = ref(''), fieldBandHighMhz = ref('');
const fieldSpatialDimension=ref(2);
const fieldCalibrationMode = ref('engineering'), fieldTimeMode = ref('observed');
const fieldFilenameAlignment = ref(false), fieldCommonHeight = ref(false);
const fieldHeightSettings = ref<InstanceType<typeof FieldHeightSettings> | null>(null);
const frequencyMode = ref('configured'), frequencyLowMhz = ref(''), frequencyHighMhz = ref('');
const rootId = ref('0'), offset = ref(0), total = ref(0), rowsLimit = 100;
const formatBytes = (value: number) => value < 1024 ** 2 ? (value / 1024).toFixed(2) + ' KiB' : (value / 1024 ** 2).toFixed(2) + ' MiB';
async function guard(operation: () => Promise<unknown>) { busy.value = true; error.value = ''; try {
    await operation();
}
catch (reason) {
    error.value = String(reason);
}
finally {
    busy.value = false;
} }
function choose(event: Event) {
    if (!active.value)
        return;
    const element = event.target as HTMLInputElement;
    const merged = new Map(inputs[active.value].map(file => [file.webkitRelativePath || file.name, file]));
    for (const file of Array.from(element.files || []))
        merged.set(file.webkitRelativePath || file.name, file);
    inputs[active.value] = [...merged.values()];
    element.value = '';
}
async function waitJob(identifier: string) {
    for (;;) {
        const run = await api('/runs/' + identifier);
        if (run.status === 'succeeded')
            return;
        if (['failed', 'cancelled', 'interrupted'].includes(run.status))
            throw Error(run.error || run.message);
        await new Promise(resolve => setTimeout(resolve, 500));
    }
}
async function upload() {
    const taskKind = active.value;
    if (!taskKind || !inputs[taskKind].length)
        throw Error('请先选择文件');
    let imported = imports[taskKind];
    if (imported?.mode === 'registered') {
        imported = await api('/compute/imports/' + imported.session_id + '/extend', {});
        references[taskKind] = references[taskKind].map(identifier => imported!.previous_file_ids[identifier]);
    }
    if (!imported)
        imported = await api('/compute/imports', { task_kind: taskKind, name: name.value, mode: 'upload' });
    imports[taskKind] = imported;
    localStorage.setItem('compute_import_' + taskKind, imported!.session_id);
    for (const file of inputs[taskKind]) {
        const relativePath = file.webkitRelativePath || file.name;
        if (imported!.files?.some((existing: Row) => existing.relative_path === relativePath && existing.state === 'registered'))
            throw Error('同名原件已在当前导入中，请移除重复选择或新建导入：' + relativePath);
        const source = await api('/raw-imports/' + imported!.session_id + '/assets', { relative_path: relativePath, size: file.size });
        const state = await api('/raw-assets/' + source.id + '/upload-state');
        const completed = new Map(state.parts.map((part: Row) => [part.n, part.sha256]));
        const wholeHasher = sha256.create();
        for (let start = 0, partIndex = 0; start < file.size; start += state.part_size, partIndex++) {
            const bytes = new Uint8Array(await file.slice(start, start + state.part_size).arrayBuffer());
            const hash = Array.from(sha256(bytes)).map(value => value.toString(16).padStart(2, '0')).join('');
            wholeHasher.update(bytes);
            if (state.asset.state === 'ready')
                continue;
            if (completed.has(partIndex)) {
                if (completed.get(partIndex) !== hash)
                    throw Error('上传版本冲突，请新建导入');
            }
            else {
                const response = await fetch(`/api/raw-assets/${source.id}/parts/${partIndex}`, { method: 'PUT', headers: { 'X-SHA256': hash }, body: bytes });
                if (!response.ok)
                    throw Error(await response.text());
            }
            uploadProgress.value = file.name + ' · ' + ((start + bytes.length) / file.size * 100).toFixed(1) + '%';
        }
        const wholeHash = Array.from(wholeHasher.digest()).map(value => value.toString(16).padStart(2, '0')).join('');
        if (state.asset.state === 'ready') {
            if (state.asset.sha256 !== wholeHash)
                throw Error('同名文件内容已变，请新建导入');
            continue;
        }
        const sealed = await api('/raw-assets/' + source.id + '/complete', { sha256: wholeHash });
        await waitJob(sealed.id);
    }
    imports[taskKind] = await api('/compute/imports/' + imported!.session_id);
    uploadProgress.value = '所选文件上传和封存完成；可开始本任务计算。';
}
async function browse(relativePath: string, pageOffset = 0) {
    sourcePath.value = relativePath;
    offset.value = pageOffset;
    const response = await api('/source-tree?' + new URLSearchParams({ root_id: rootId.value, relative_path: relativePath, offset: String(pageOffset), limit: String(rowsLimit) }));
    entries.value = response.entries;
    total.value = response.total;
}
function toggleServer(path: string) { serverSelection.value = serverSelection.value.includes(path) ? serverSelection.value.filter(item => item !== path) : [...serverSelection.value, path]; }
async function importOriginals() {
    if (!active.value || !serverSelection.value.length)
        throw Error('请勾选明确文件');
    const imported = await api('/compute/imports', { task_kind: active.value, name: name.value, mode: 'paths', root_id: rootId.value, relative_paths: serverSelection.value });
    imports[active.value] = await api('/compute/imports/' + imported.session_id);
    notice.value = '已引用本次选择的原件；没有扫描或登记共享目录。';
    localStorage.setItem('compute_import_' + active.value, imported.session_id);
}
function metadataFile(file: Row) {
    const name = file.relative_path.toLowerCase().split('/').pop() || '';
    return name === 'task_definition.json' || name === 'source_assignments.json' || name === 'field_source_priors.json' || name.includes('calibration');
}
function fileType(file: Row) {
    const name = file.relative_path.toLowerCase().split('/').pop() || '';
    if (name === 'task_definition.json')
        return '比赛任务定义';
    if (name === 'source_assignments.json')
        return '可信源—信道标识';
    if (name === 'field_source_priors.json')
        return '传播均值先验（需身份、位置、时效证据）';
    if (name.includes('calibration'))
        return '校准文件';
    return '测量 / 配套元数据';
}
function sweepLabel(path: string) {
    const folders = path.split('/').slice(0, -1);
    if (folders.includes('任务中背景信号'))
        return '任务中背景扫描';
    if (folders.includes('发射前') || folders.includes('发射前背景信号'))
        return '发射前背景扫描';
    return '频谱扫频记录';
}
async function readWindowStart() {
    if (!active.value || !imports[active.value])
        throw Error('请先导入测量文件');
    const response = await api('/compute/imports/' + imports[active.value]!.session_id + '/suggested-start');
    competitionStartNs.value = response.start_ns;
    const formatter = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hourCycle: 'h23' });
    const parts = Object.fromEntries(formatter.formatToParts(new Date(Number(BigInt(response.start_ns) / 1000000n))).map(part => [part.type, part.value]));
    competitionStart.value = `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}:${parts.second}.${parts.fractionalSecond}`;
}
async function calculate() {
    const taskKind = active.value;
    if (!taskKind || !imports[taskKind])
        throw Error('请先导入本任务文件');
    const selectedOptions = { ...JSON.parse(options.value), ...(taskKind === 'field' ? (fieldHeightSettings.value?.taskOptions() || {}) : {}) };
    if (taskKind !== 'trajectory') {
        selectedOptions.analysis_profile = analysisProfile.value;
        if (analysisProfile.value === 'competition' && competitionStart.value) {
            const parsed = new Date(competitionStart.value + '+08:00').getTime();
            if (!Number.isFinite(parsed))
                throw Error('比赛起点时间无效');
            selectedOptions.start_ns = competitionStartNs.value || String(BigInt(parsed) * 1000000n);
        }
    }
    if (taskKind === 'field') {
        selectedOptions.estimator = fieldEstimator.value;
        // 旧后台不接受维度字段，默认二维无需发送；三维选择由能力开关控制
        if(configuration.capabilities?.field_spatial_dimension)
            selectedOptions.field_spatial_dimension=fieldSpatialDimension.value;
        if (fieldBandLowMhz.value || fieldBandHighMhz.value) {
            if (!fieldBandLowMhz.value || !fieldBandHighMhz.value)
                throw Error('请同时填写场图目标频带上下界');
            selectedOptions.field_target_band = { frequency_low_hz: Number(fieldBandLowMhz.value) * 1e6, frequency_high_hz: Number(fieldBandHighMhz.value) * 1e6 };
        }
        selectedOptions.field_calibration_mode = analysisProfile.value === 'competition' ? 'strict' : fieldCalibrationMode.value;
        selectedOptions.field_time_alignment = analysisProfile.value === 'diagnostic' && fieldCalibrationMode.value === 'engineering' && fieldFilenameAlignment.value ? 'filename_engineering' : 'native';
        selectedOptions.field_height_policy = analysisProfile.value === 'diagnostic' && fieldCalibrationMode.value === 'engineering' && fieldCommonHeight.value ? 'engineering_common_agl' : 'preserve_raw_strata';
        selectedOptions.field_time_mode = analysisProfile.value === 'competition' ? 'competition' : fieldTimeMode.value === 'window' && fieldCalibrationMode.value === 'strict' ? 'observed' : fieldTimeMode.value;
    }
    if (taskKind === 'occupancy' && frequencyMode.value === 'custom') {
        const low = Number(frequencyLowMhz.value), high = Number(frequencyHighMhz.value);
        if (!frequencyLowMhz.value || !frequencyHighMhz.value || !Number.isFinite(low) || !Number.isFinite(high) || low <= 0 || high <= low)
            throw Error('频率下限和上限需为正MHz，且上限大于下限');
        selectedOptions.frequency_low_hz = low * 1e6;
        selectedOptions.frequency_high_hz = high * 1e6;
    }
    const run = await api('/compute/runs', { task_kind: taskKind, session_id: imports[taskKind]!.session_id, name: name.value,
        record_limit: limit.value ? Number(limit.value) : null, reference_file_ids: references[taskKind], options: selectedOptions });
    emit('created', run.id);
}
function resetImport() {
    if (!active.value)
        return;
    localStorage.removeItem('compute_import_' + active.value);
    imports[active.value] = null;
    inputs[active.value] = [];
    references[active.value] = [];
    uploadProgress.value = '';
    serverSelection.value = [];
    competitionStart.value = '';
    competitionStartNs.value = '';
}
onMounted(() => void guard(async () => {
    const identifier = localStorage.getItem('compute_import_' + props.taskKind);
    if (identifier)
        imports[props.taskKind] = await api('/compute/imports/' + identifier);
    await browse('');
}));
</script>
<template>
  <div class="import-panel">
    <p v-if="error" class="error" role="alert">
      {{error}}
    </p>
    <p v-if="notice" role="status">
      {{notice}}
    </p>
    <section class="workbench-panel">
      <h2>
        导入文件
      </h2>
      <label>
        任务名称
        <input v-model="name" aria-label="任务名称">
      </label>
      <div class="workbench-search">
        <label>
          选择文件
          <input aria-label="选择文件" type="file" multiple @change="choose">
        </label>
        <label>
          选择文件夹
          <input aria-label="选择文件夹" type="file" multiple webkitdirectory="" @change="choose">
        </label>
      </div>
      <p>
        已选
        {{inputs[active].length}}
        个文件，
        {{formatBytes(inputs[active].reduce((sum,file)=>sum+file.size,0))}}
      </p>
      <div class="workbench-actions">
        <button class="workbench-primary" :disabled="busy||!inputs[active].length" @click="guard(upload)">
          导入所选文件
        </button>
        <button :disabled="busy" @click="resetImport">
          新建本任务导入
        </button>
      </div>
      <p role="status">
        {{uploadProgress}}
      </p>
      <details>
        <summary>
          大文件：从服务端选择原件（不复制）
        </summary>
        <div class="workbench-directory-path">
          <button @click="guard(()=>browse(''))">
            根目录
          </button>
          <span>
            {{sourcePath||'原始资料'}}
          </span>
          <button v-if="sourcePath" @click="guard(()=>browse(sourcePath.split('/').slice(0,-1).join('/')))">
            上级目录
          </button>
        </div>
        <div class="workbench-file-table">
          <table>
            <tbody>
              <tr v-for="entry in entries">
                <td>
                  <input v-if="!entry.directory" type="checkbox" :checked="serverSelection.includes(entry.relative_path)" @change="toggleServer(entry.relative_path)">
                </td>
                <td>
                  <button v-if="entry.directory" @click="guard(()=>browse(entry.relative_path))">
                    ▱
                    {{entry.name}}
                  </button>
                  <span v-else>
                    {{entry.name}}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="workbench-actions">
          <button :disabled="offset===0" @click="guard(()=>browse(sourcePath,Math.max(0,offset-rowsLimit)))">
            上一页
          </button>
          <span>
            {{offset+1}}
            —
            {{Math.min(offset+rowsLimit,total)}}
            /
            {{total}}
          </span>
          <button :disabled="offset+rowsLimit>=total" @click="guard(()=>browse(sourcePath,offset+rowsLimit))">
            下一页
          </button>
          <button :disabled="busy||!serverSelection.length" @click="guard(importOriginals)">
            原地导入
            {{serverSelection.length}}
            个文件
          </button>
        </div>
      </details>
      <details v-if="imports[active]?.files">
        <summary>
          已导入
          {{imports[active]!.files.length}}
          个文件
        </summary>
        <table>
          <thead>
            <tr>
              <th>
                本次已导入文件
              </th>
              <th>
                状态
              </th>
              <th>
                文件类型
              </th>
              <th>
                独立参考（仅评分）
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="file in imports[active]!.files">
              <td>
                {{file.relative_path}}
                <small>
                  {{formatBytes(file.size)}}
                </small>
              </td>
              <td>
                {{states[file.state]||file.state}}
              </td>
              <td>
                <span v-if="active==='occupancy'&&file.relative_path.toLowerCase().endsWith('.shr')">
                  {{sweepLabel(file.relative_path)}}
                </span>
                <span v-else>
                  {{fileType(file)}}
                </span>
              </td>
              <td>
                <input v-if="file.relative_path.toLowerCase().endsWith('.json')&&!metadataFile(file)" type="checkbox" v-model="references[active]" :value="file.id">
              </td>
            </tr>
          </tbody>
        </table>
      </details>
      <p v-if="active==='occupancy'">
        选择 IQ 和同名 XML，后台自动匹配同次实验的实测背景。
      </p>
      <h2 style="margin-top:25px">
        计算设置
      </h2>
      <div v-if="active!=='trajectory'">
        <label>
          分析模式
          <select aria-label="分析模式" v-model="analysisProfile">
            <option value="competition">
              比赛验收（600秒）
            </option>
            <option value="diagnostic">
              数据诊断
            </option>
          </select>
        </label>
        <div v-if="analysisProfile==='competition'">
          <label>
            比赛起点（北京时间）
            <input type="datetime-local" step="0.001" aria-label="比赛起点" v-model="competitionStart" @input="competitionStartNs=''">
          </label>
          <button :disabled="busy||!imports[active]" @click="guard(readWindowStart)">
            读取观测起点
          </button>
          <p v-if="active==='field'">
            导入任务定义或填写下方空间设置。5格分别指定ENU高度和取值方式；校准文件可追加导入。
          </p>
          <a v-if="active==='field'" href="/api/compute/field-calibration-template">
            下载校准文件模板
          </a>
          <a :href="'/api/compute/competition-template?task_kind='+active">
            下载任务定义模板
          </a>
          <a v-if="active==='occupancy'" href="/api/compute/source-assignments-template">
            下载源—信道标识模板
          </a>
        </div>
      </div>
      <label>
        记录上限（留空处理完整文件）
        <input v-model="limit" aria-label="记录上限" type="number" min="1" placeholder="完整处理">
      </label>
      <div v-if="active==='occupancy'">
        <label>
          占用统计频率范围
          <select aria-label="占用统计频率范围" v-model="frequencyMode">
            <option value="configured">
              各中心附近1 MHz
            </option>
            <option value="custom">
              自定义频率范围
            </option>
          </select>
        </label>
        <div v-if="frequencyMode==='custom'" class="workbench-search">
          <label>
            频率下限 / MHz
            <input aria-label="频率下限 / MHz" v-model="frequencyLowMhz" type="number" step="any" placeholder="例如2401.95">
          </label>
          <label>
            频率上限 / MHz
            <input aria-label="频率上限 / MHz" v-model="frequencyHighMhz" type="number" step="any" placeholder="例如2402.05">
          </label>
        </div>
      </div>
      <div v-if="active==='field'&&analysisProfile==='diagnostic'">
        <label>
          场强依据
          <select aria-label="场强依据" v-model="fieldCalibrationMode">
            <option value="engineering">
              工程估计（缺校准时采用理想天线参数）
            </option>
            <option value="strict">
              真实校准（须导入 calibration.json）
            </option>
          </select>
        </label>
        <a v-if="fieldCalibrationMode==='strict'" href="/api/compute/field-calibration-template">
          下载校准文件模板
        </a>
        <label>
          切片时间
          <select aria-label="场强切片时间" v-model="fieldTimeMode">
            <option value="observed">
              实际观测时刻
            </option>
            <option value="competition">
              比赛分钟起点
            </option>
            <option v-if="fieldCalibrationMode==='engineering'" value="window">
              工程30秒时窗（近似静态场）
            </option>
          </select>
        </label>
        <div v-if="fieldCalibrationMode==='engineering'">
          <label>
            <input type="checkbox" aria-label="文件名工程时轴" v-model="fieldFilenameAlignment">
            按文件名建立工程时轴（DP保留条目偏移，仍未验证同步）
          </label>
          <label>
            <input type="checkbox" aria-label="共同假定高度层" v-model="fieldCommonHeight">
            共同假定1.5m离地高度层（忽略未知地面高程差）
          </label>
          <p>
            理想匹配全向天线、零线损/外置增益及检波兼容性均为工程假设。源2WAV逐包电压缩放和接收GNSS来自原件；空间高度仍可未知。参数随版本保存。
          </p>
        </div>
      </div>
      <div v-if="active==='field'" class="workbench-search">
        <label>
          场图频带下限 / MHz
          <input aria-label="场图频带下限" v-model="fieldBandLowMhz" type="number" step="any" placeholder="留空按原测量定义分组">
        </label>
        <label>
          场图频带上限 / MHz
          <input aria-label="场图频带上限" v-model="fieldBandHighMhz" type="number" step="any">
        </label>
      </div>
      <label v-if="active==='field'">
        空间模型
        <select aria-label="场强空间模型" v-model="fieldEstimator">
          <option value="residual_gp">
            传播均值＋残差GP（无可靠源先验时使用纯数据GP）
          </option>
          <option value="idw">
            受限IDW基线对照
          </option>
        </select>
      </label>
      <label v-if="active==='field'">计算维度<select aria-label="场强计算维度" v-model.number="fieldSpatialDimension"><option :value="2">二维高度层（可放在三维视图展示）</option><option :value="3" :disabled="!configuration.capabilities?.field_spatial_dimension">三维空间GP（需真实XYZ和竖向支撑）</option></select></label>
      <p v-if="active==='field'&&!configuration.capabilities?.field_spatial_dimension" class="assumption-note">当前后台仍为旧进程；用Python入口重启后启用三维GP计算。三维显示不受影响。</p>
      <p v-if="active==='field'&&fieldSpatialDimension===3" class="assumption-note">须填写下方空间高度定义并保留真实高度。当前工程假定1.5m离地高不满足三维计算；缺少竖向支撑时任务会明确受限，不自动降为二维。</p>
      <FieldHeightSettings v-if="active==='field'" ref="fieldHeightSettings" :configuration="configuration" :session-id="imports[active]?.session_id"/>
      <details>
        <summary>
          任务选项与坐标/参考条件
        </summary>
        <textarea aria-label="任务选项" v-model="options" rows="7">
        </textarea>
      </details>
      <p v-if="!configuration.runtime_contract_version||configuration.runtime_worker_compatible===false" role="alert">后台协议过旧、未连接或工作进程版本不一致，请正常重启Python入口后再创建计算；历史结果仍可查看。</p>
      <button class="workbench-primary" :disabled="busy||!imports[active]?.files?.length||!configuration.runtime_contract_version||configuration.runtime_worker_compatible===false" @click="guard(calculate)">
        运行本任务全链路
      </button>
    </section>
  </div>
</template>
