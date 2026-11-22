/** 总平台只维护用户明确的实验引用与阶段导航，不加载结果数组或管理各业务域内部表单。 */
import {computed,onMounted,reactive,ref} from 'vue';
import {api,type Row} from '../shared/services/http';
import {initialWorkspace,sameWorkspaceBindings} from '../shared/lib/experimentContext';
import {dataTasks,type DataTask,type ModuleContext,type StageId,type VersionBinding} from '../shared/contracts/platform';

export function usePlatformWorkspace(availableStages:StageId[]){
 const query=new URLSearchParams(location.search);
 const requestedStage=query.get('stage') as StageId;
 const stage=ref<StageId>(availableStages.includes(requestedStage)?requestedStage:availableStages[0]);
 const requestedTask=query.get('module')||localStorage.getItem('situation_module')||'field';
 const task=ref<DataTask>(dataTasks.includes(requestedTask as DataTask)?requestedTask as DataTask:'field');
 const workspaces=ref<Row[]>([]),workspaceId=ref(''),history=ref<Row[]>([]),health=ref<Row>({});
 const error=ref(''),dirty=ref(false),loaded=ref(false),editor=ref(false),saving=ref(false),editorTarget=ref<string|null>(null);
 const draft=reactive({name:'',occupancy:'',field:'',trajectory:''});
 const workspace=computed(()=>workspaces.value.find(row=>row.id===workspaceId.value)||null);
 const context=computed<ModuleContext>(()=>({workspaceKey:workspaceId.value,workspace:workspace.value,
  workspaceRuns:{...(workspace.value?.runs||{})},taskSelection:task.value}));
 function chooseWorkspace(){
  const url=new URL(location.href);url.searchParams.set('workspace',workspaceId.value);window.history.replaceState(null,'',url);
  dirty.value=!!workspace.value?.dirty;localStorage.setItem('analysis_workspace',workspaceId.value);
 }
 function selectStage(value:StageId){
  if(!availableStages.includes(value)){error.value='当前为单业务域开发入口；请到8768总平台切换其他阶段';return;}
  stage.value=value;const url=new URL(location.href);url.searchParams.set('stage',value);window.history.replaceState(null,'',url);
 }
 function selectTask(value:DataTask){if(dataTasks.includes(value))task.value=value;}
 async function bindVersion(value:VersionBinding){
  if(!workspace.value){
   // 空白源码安装没有历史实验；首次显式选择/提交的版本必须有可持久查询的归属
   const originalWorkspace=workspaceId.value;
   try{
    const selected=await api('/compute/runs/'+encodeURIComponent(value.run_id));
    if(workspace.value||workspaceId.value!==originalWorkspace)return;
    const saved=await api('/workspaces',{name:selected.run.config.name||'首个重建实验',runs:{[value.task]:value.run_id}});
    if(workspace.value||workspaceId.value!==originalWorkspace)return;
    workspaces.value=[saved,...workspaces.value];workspaceId.value=saved.id;chooseWorkspace();
   }catch(reason){error.value='首次实验关联失败：'+String(reason);}
   return;
  }
  workspace.value.runs={...workspace.value.runs,[value.task]:value.run_id};
  workspace.value.dirty=true;workspace.value.association_state='manual_unverified';
  workspace.value.association_notice='关联已修改，保存实验后核对来源；当前不进行跨结果叠加';dirty.value=true;
 }
 async function openEditor(fresh=false){
  editorTarget.value=!fresh&&workspace.value?.saved?workspace.value.id:null;
  error.value='';editor.value=true;draft.name=fresh?'新实验工作区':workspace.value?.name||'';
  for(const kind of dataTasks)draft[kind]=fresh?'':workspace.value?.runs?.[kind]||'';
  try{history.value=await api('/compute/runs');}catch(reason){error.value=String(reason);}
 }
 async function save(){
  saving.value=true;error.value='';
  try{
   const body={name:draft.name,runs:Object.fromEntries(dataTasks.filter(kind=>draft[kind]).map(kind=>[kind,draft[kind]]))};
   let saved:Row;
   if(editorTarget.value){
    const response=await fetch('/api/workspaces/'+encodeURIComponent(editorTarget.value),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    saved=await response.json();if(!response.ok)throw Error(typeof saved.detail==='string'?saved.detail:JSON.stringify(saved.detail));
   }else saved=await api('/workspaces',body);
   const preserve=sameWorkspaceBindings(workspace.value,saved);
   workspaces.value=[saved,...workspaces.value.filter(row=>row.id!==saved.id)];workspaceId.value=saved.id;
   if(!preserve)chooseWorkspace();else dirty.value=false;
   editor.value=false;
  }catch(reason){error.value=String(reason);}finally{saving.value=false;}
 }
 onMounted(async()=>{
  try{
   const [items,runs,status]=await Promise.all([api('/workspaces'),api('/compute/runs'),api('/health')]);
   workspaces.value=items;history.value=runs;health.value=status;
   const requested=query.get('run')||'',explicit=query.get('workspace');
   let selected=items.find((row:Row)=>row.id===explicit)||initialWorkspace(items,requested,localStorage.getItem('analysis_workspace')||'');
   if(!explicit&&requested&&!items.some((row:Row)=>Object.values(row.runs||{}).includes(requested))){
    try{
     const source=await api('/compute/runs/'+encodeURIComponent(requested));
     const matching=items.find((row:Row)=>row.id==='session:'+source.result?.metadata?.configuration?.session_id);
     if(matching){matching.runs={...matching.runs,[source.run.config.task_kind]:requested};selected=matching;}
    }catch(reason){error.value='指定版本无法读取：'+String(reason);}
   }
   workspaceId.value=selected?.id||'';
   if(!query.get('module')&&selected&&!selected.runs[task.value])task.value=(Object.keys(selected.runs)[0]||'field') as DataTask;
  }catch(reason){error.value=String(reason);}finally{loaded.value=true;}
 });
 return {stage,task,workspaces,workspaceId,history,health,error,dirty,loaded,editor,saving,draft,workspace,context,
  chooseWorkspace,selectStage,selectTask,bindVersion,openEditor,save};
}
