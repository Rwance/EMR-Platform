/** 平台与三个UI业务域的公开契约；只传实验引用和导航意图，不传模型实现或共享可变业务状态。 */
import type {Component} from 'vue';
import type {Row} from '../services/http';
export type StageId='reconstruction'|'recognition'|'prediction';
export type DataTask='occupancy'|'field'|'trajectory';
export interface ModuleContext{
 readonly workspaceKey:string;
 readonly workspace:Readonly<Row>|null;
 readonly workspaceRuns:Readonly<Partial<Record<DataTask,string>>>;
 readonly taskSelection:DataTask;
}
export interface ModulePresentation{stage:StageId;scope:string;versionLabel?:string;}
export interface NavigationIntent{stage:StageId;task?:DataTask;}
export interface VersionBinding{task:DataTask;run_id:string;}
export interface ModuleDefinition{id:StageId;label:string;owner:string;}
export interface RegisteredModule extends ModuleDefinition{component:Component;}
export const dataTasks:DataTask[]=['occupancy','field','trajectory'];
export const dataTaskLabels:Record<DataTask,string>={occupancy:'频谱占用',field:'区域场强',trajectory:'定位轨迹'};
