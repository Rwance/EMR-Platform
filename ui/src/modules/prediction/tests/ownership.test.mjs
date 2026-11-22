/** 本域交付检查只验证本域、公共契约与其装配入口，不扫描其他业务实现。 */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {inspect,boundaryViolation} from '../../../../tools/check-boundaries.mjs';
test('prediction实际依赖与样式没有越界',()=>assert.deepEqual(inspect('prediction'),[]));
test('prediction不得依赖其他域内部文件',()=>assert.ok(boundaryViolation('modules/prediction/components/Page.vue','modules/recognition/components/Private.vue')));
