/** 总平台只登记业务域公开入口；页面内部改动无须修改本文件。 */
import {defineAsyncComponent} from 'vue';
import type {RegisteredModule} from '../../shared/contracts/platform';
import {definition as reconstruction} from '../../modules/reconstruction/manifest';
import {definition as recognition} from '../../modules/recognition/manifest';
import {definition as prediction} from '../../modules/prediction/manifest';
export const modules:RegisteredModule[]=[
 {...reconstruction,component:defineAsyncComponent(()=>import('../../modules/reconstruction'))},
 {...recognition,component:defineAsyncComponent(()=>import('../../modules/recognition'))},
 {...prediction,component:defineAsyncComponent(()=>import('../../modules/prediction'))},
];
