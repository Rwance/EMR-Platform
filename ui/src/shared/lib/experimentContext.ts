/** 工作区的引用选择和异步保护；不按相近时间/频率猜测实验关系，不做物理计算。 */
import type {Row} from '../services/http';
export function initialWorkspace(workspaces:Row[],requestedRun:string,savedId:string):Row|undefined{
 return (requestedRun?workspaces.find(workspace=>Object.values(workspace.runs||{}).includes(requestedRun)):undefined)||
  workspaces.find(workspace=>workspace.id===savedId)||workspaces[0];
}
export function linkedRun(workspace:Row|null,task:string):string{
 return workspace?.runs?.[task]||'';
}
export function selectionBelongs(selection:Row|null,runId:string,workspaceId?:string):boolean{
 return !!selection&&!!runId&&selection.run_id===runId&&(!workspaceId||selection.workspace_id===workspaceId);
}
export function eligibleRecognitionEvidence(record:Row|null):boolean{
 return record?.record_kind==='SignalEvent'||!!record?.event_id;
}
/** 仅改实验名称时保持画面和对象；版本或工作区变化才清理旧状态。 */
export function sameWorkspaceBindings(first:Row|null,second:Row|null):boolean{
 return !!first&&!!second&&first.id===second.id&&
  ['occupancy','field','trajectory'].every(task=>linkedRun(first,task)===linkedRun(second,task));
}
