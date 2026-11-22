/** 本域交付检查只验证本域、公共契约与其装配入口，不扫描其他业务实现。 */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {inspect,boundaryViolation} from '../../../../tools/check-boundaries.mjs';
test('reconstruction实际依赖与样式没有越界',()=>assert.deepEqual(inspect('reconstruction'),[]));
test('reconstruction不得依赖其他域内部文件',()=>assert.ok(boundaryViolation('modules/reconstruction/components/Page.vue','modules/prediction/components/Private.vue')));
