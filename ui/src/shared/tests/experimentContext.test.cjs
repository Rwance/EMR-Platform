const {test}=require('node:test');
const assert=require('node:assert/strict');
const context=require('../../../../.cache/ui_shared_contracts/lib/experimentContext.js');
test('实验缺少某子任务时保持空引用，不取另一实验最新版本',()=>{
 const selected={id:'one',runs:{field:'field-one'}};
 assert.equal(context.linkedRun(selected,'occupancy'),'');
 assert.equal(context.linkedRun(selected,'field'),'field-one');
});
test('明确版本链接优先于上次工作区，不按相近频率或时间猜测',()=>{
 const workspaces=[{id:'saved',runs:{field:'old'}},{id:'requested',runs:{occupancy:'wanted'}}];
 assert.equal(context.initialWorkspace(workspaces,'wanted','saved').id,'requested');
 assert.equal(context.initialWorkspace(workspaces,'','saved').id,'saved');
});
test('旧版本或旧工作区的迟到对象不覆盖当前选择',()=>{
 assert.equal(context.selectionBelongs({run_id:'old',workspace_id:'one'},'new','one'),false);
 assert.equal(context.selectionBelongs({run_id:'new',workspace_id:'old'},'new','one'),false);
 assert.equal(context.selectionBelongs({run_id:'new',workspace_id:'one'},'new','one'),true);
});
test('信道统计和场强网格不冒充待识别信号或辐射源',()=>{
 assert.equal(context.eligibleRecognitionEvidence({record_kind:'OccupancySummary'}),false);
 assert.equal(context.eligibleRecognitionEvidence({grid_i:1}),false);
 assert.equal(context.eligibleRecognitionEvidence({record_kind:'SignalEvent',source_id:null}),true);
});
test('仅保存名称或引用键顺序变化不清空画面，更换版本必须清理',()=>{
 const before={id:'one',runs:{field:'f',occupancy:'o'}};
 assert.equal(context.sameWorkspaceBindings(before,{id:'one',name:'新名',runs:{occupancy:'o',field:'f'}}),true);
 assert.equal(context.sameWorkspaceBindings(before,{id:'one',runs:{field:'different',occupancy:'o'}}),false);
 assert.equal(context.sameWorkspaceBindings(before,{id:'two',runs:before.runs}),false);
});
