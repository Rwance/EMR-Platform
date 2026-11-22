const {test}=require('node:test');const assert=require('node:assert/strict');
const {compatibleReplayFrames,replaySelection,fitFieldViewport}=require('../../../../.cache/ui_shared_contracts/maps/fieldReplay.js');
const slices=[0,30,60,210].map((time,index)=>({index,slice:{time_ns:String(1787899515000000000n+BigInt(time)*1000000000n),frequency_hz:800e6,bandwidth_hz:75000}}));
test('回放只使用同频同带宽同高度帧并保持纳秒排序',()=>{
 const wrong={index:9,slice:{...slices[0].slice,bandwidth_hz:25000}};
 assert.deepEqual(compatibleReplayFrames([slices[2],wrong,slices[0],slices[1]],slices[0].slice).map(row=>row.index),[0,1,2]);
});
test('真实150秒空档不插值，普通30秒帧间显示冻结帧',()=>{
 const base=BigInt(slices[0].slice.time_ns);
 assert.equal(replaySelection(slices,base+45000000000n,30).current.index,1);
 assert.equal(replaySelection(slices,base+45000000000n,30).gap,false);
 assert.equal(replaySelection(slices,base+90000000000n,30).gap,true);
 assert.equal(replaySelection(slices,base+210000000000n,30).gap,false);
 assert.equal(replaySelection(slices,base+210000000000n,30).current.index,3);
});
test('卫星底板取景包含所有投影角点和分层间距，不改变世界坐标',()=>{
 const points=[{x:-1000,y:-600},{x:1000,y:600}],before=JSON.stringify(points);
 const fit=fitFieldViewport(points,1000,600,[20,80,180,50],88);
 for(const point of points){const x=point.x*fit.scale+fit.offsetX,y=point.y*fit.scale+fit.offsetY;assert.ok(x>=20&&x<=820);assert.ok(y-44>=80&&y+44<=550);}
 assert.equal(JSON.stringify(points),before);
});
