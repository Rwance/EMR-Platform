/** 测试必须能拒绝错误依赖，而不是仅断言目录存在。 */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {boundaryViolation,inspect} from './check-boundaries.mjs';
test('识别分支不能引用重建内部页面',()=>assert.ok(boundaryViolation('modules/recognition/components/Page.vue','modules/reconstruction/components/CalculationResults.vue')));
test('共享层不能反向依赖预测入口',()=>assert.ok(boundaryViolation('shared/maps/Map.vue','modules/prediction/index.ts')));
test('平台不能绕过公开入口引用业务内部组件',()=>assert.ok(boundaryViolation('app/PlatformShell.vue','modules/recognition/components/RecognitionWorkspace.vue')));
test('平台可登记公开入口，业务可复用地图',()=>{
 assert.equal(boundaryViolation('app/registries/platform.ts','modules/prediction/index.ts'),null);
 assert.equal(boundaryViolation('modules/prediction/components/Field.vue','shared/maps/GeographicScene.vue'),null);
});
test('实际代码图中没有跨域内部依赖或悬空引用',()=>assert.deepEqual(inspect(),[]));
