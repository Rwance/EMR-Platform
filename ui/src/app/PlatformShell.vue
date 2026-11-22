<script setup lang="ts">
/** 总平台壳：实验选择、阶段切换与公开事件装配；不导入业务内部组件或持有事件/网格/轨迹数据。 */
import {computed,reactive} from 'vue';
import {modules} from '@platform-modules';
import type {ModulePresentation,NavigationIntent,StageId} from '../shared/contracts/platform';
import type {Row} from '../shared/services/http';
import {usePlatformWorkspace} from './usePlatformWorkspace';
import WorkspaceEditor from './WorkspaceEditor.vue';
import './platform.css';
const {stage,task,workspaces,workspaceId,history,health,error,dirty,loaded,editor,saving,draft,workspace,context,
 chooseWorkspace,selectStage,selectTask,bindVersion,openEditor,save}=usePlatformWorkspace(modules.map(module=>module.id));
const activeModule=computed(()=>modules.find(module=>module.id===stage.value)!);
const presentations=reactive<Partial<Record<StageId,ModulePresentation>>>({});
const presentation=computed(()=>presentations[stage.value]);
function present(value:ModulePresentation){if(value.stage===stage.value)presentations[value.stage]=value;}
function navigate(intent:NavigationIntent){if(intent.task)selectTask(intent.task);selectStage(intent.stage);}
function acceptHealth(value:Row){health.value=value;}
</script>
<template><div class="experiment-platform" :data-mode="stage">
 <header class="experiment-header"><strong><i class="workspace-connection" :class="{online:health.worker_alive&&health.worker_build_matches}" :title="health.worker_alive?'后台在线':'后台未连接'"/>电磁态势实验工作空间</strong><label>当前实验<select aria-label="当前实验工作区" v-model="workspaceId" @change="chooseWorkspace"><option v-if="!workspaces.length" value="">暂无历史实验</option><option v-for="item in workspaces" :key="item.id" :value="item.id">{{item.saved?'':'资料会话 · '}}{{item.name}}</option></select></label><button @click="openEditor(false)">{{dirty?'保存本次关联':'实验设置'}}</button><button @click="openEditor(true)">新建工作区</button><span class="experiment-scope" :title="presentation?.scope">{{presentation?.scope||activeModule.label}}</span></header>
 <nav class="experiment-modes" aria-label="分析工作模式"><button v-for="module in modules" :key="module.id" :class="{selected:stage===module.id}" @click="selectStage(module.id)">{{module.label}}</button><span :class="{warning:['manual_unverified','invalid_reference'].includes(workspace?.association_state)}" :title="workspace?.association_notice">{{workspace?.association_state==='invalid_reference'?'关联已失效 · 请更换版本':workspace?.association_state==='manual_unverified'?'关联待核实 · 不自动叠图':workspace?.saved?'已保存实验关联':'同一资料会话'}} · {{presentation?.versionLabel||'正在读取本域上下文'}}</span><small v-if="modules.length===1" class="standalone-notice">独立UI开发入口</small></nav>
 <p v-if="error&&!editor" class="experiment-error" role="alert">{{error}}<button @click="error=''">关闭</button></p>
 <div v-if="loaded" class="platform-body"><KeepAlive><component :is="activeModule.component" :context="context" @presentation="present" @task-change="selectTask" @navigate="navigate" @bind-version="bindVersion" @health="acceptHealth" @edit-workspace="openEditor(false)"/></KeepAlive></div>
 <div v-else class="experiment-loading">正在读取实验与版本引用…</div>
 <WorkspaceEditor :open="editor" :draft="draft" :history="history" :error="error" :saving="saving" @close="editor=false" @save="save"/>
</div></template>
