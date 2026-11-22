/** UI边界测试只构造内存记录，不写入正式数据或替代真实结果。 */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const navigation=require('../../../../.cache/ui_shared_contracts/lib/resultNavigation.js');
test('分页读取超过200条时不会把第一页当作完整轨迹',async()=>{
 const offsets=[];
 const rows=await navigation.readRecordPages(async offset=>{offsets.push(offset);return {total:405,rows:Array.from({length:Math.min(200,405-offset)},(_,index)=>({record_id:String(offset+index)}))};},()=>true);
 assert.deepEqual(offsets,[0,200,400]);assert.equal(rows.length,405);assert.equal(rows[404].record_id,'404');
});
test('版本切换后拒绝过期分页结果',async()=>{
 await assert.rejects(navigation.readRecordPages(async()=>({rows:[{record_id:'old'}],total:1}),()=>false),navigation.ObsoleteResultRequest);
});
test('空页与总数冲突时报告错误而不静默截断',async()=>{
 await assert.rejects(navigation.readRecordPages(async()=>({rows:[],total:8}),()=>true),/分页提前结束/);
});
test('纳秒排序不丢失相邻纳秒',()=>{
 assert.equal(navigation.compareNanoseconds('1787899993422993664','1787899993422993665'),-1);
 assert.equal(navigation.compareNanoseconds('1787899993422993665','1787899993422993664'),1);
});
test('回放在零和结束时间处有界',()=>{
 assert.equal(navigation.boundedPlayback(49.9,.5,50),50);assert.equal(navigation.boundedPlayback(0,-1,50),0);
});
test('米制绘图保持东西与南北相同距离比例且不修改坐标',()=>{
 const positions=[[10000,20000],[10100,20200]];const before=JSON.stringify(positions);
 const bounds=navigation.metricBounds(positions,800,400);
 assert.ok(Math.abs((bounds.eastMaximum-bounds.eastMinimum)/800-(bounds.northMaximum-bounds.northMinimum)/400)<1e-10);
 assert.equal(JSON.stringify(positions),before);assert.equal(navigation.metricBounds([],800,400),null);
});
test('引线卡片约束在视图内并避让相邻卡片',()=>{
 const cards=navigation.placePointCards([{x:790,y:590},{x:790,y:590}],800,600);
 for(const card of cards){assert.ok(card.left>=0&&card.top>=0);assert.ok(card.left+card.width<=800&&card.top+card.height<=600);}
 assert.notDeepEqual(cards[0],cards[1]);
});
test('扫频间隔按未观测显示而不是空闲',()=>{
 const rows=navigation.timelineRecords([{start_ns:'10',end_ns:'20',state:'IDLE'},{start_ns:'30',end_ns:'40',state:'INVALID'}],'0','50');
 assert.deepEqual(rows.map(row=>[row.start_ns,row.end_ns,row.state]),[['0','10','UNOBSERVED'],['10','20','IDLE'],['20','30','UNOBSERVED'],['30','40','INVALID'],['40','50','UNOBSERVED']]);
});

test('外部证据确认使用实线，候选源编号本身不能确认身份',()=>{
 assert.equal(navigation.hasConfirmedIdentity({fix_identity_state:'external_confirmed',source_id:'source-A'}),true);
 assert.equal(navigation.hasConfirmedIdentity({fix_identity_state:'candidate',source_id:'source-A'}),false);
});
