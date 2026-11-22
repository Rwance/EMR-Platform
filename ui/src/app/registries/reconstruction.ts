/** 只装配reconstruction，支持独立类型检查、构建及开发端口。 */
import {defineAsyncComponent} from 'vue';
import type {RegisteredModule} from '../../shared/contracts/platform';
import {definition} from '../../modules/reconstruction/manifest';
export const modules:RegisteredModule[]=[{...definition,component:defineAsyncComponent(()=>import('../../modules/reconstruction'))}];
