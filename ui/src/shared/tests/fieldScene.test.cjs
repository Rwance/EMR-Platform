const {test}=require('node:test');
const assert=require('node:assert/strict');
const scene=require('../../../../.cache/ui_shared_contracts/maps/fieldScene.js');

test('跨高度层重复观测先去重再编号，不产生重复R编号',()=>{
 const geometry={slice_id:'layer1',measurement_positions_m:[[0,0],[1,0],[0,1]],
  measurement_values_dbv_per_m:[-40,-50,-60],support_observation_ids:[['a'],['b'],['c']]};
 const layers=[{geometry},{geometry:{...geometry,slice_id:'layer2'}}];
 const points=scene.fieldMeasurementPoints(layers,[]);
 assert.equal(points.length,3);
 assert.deepEqual(points.map(point=>point.short_label),['R1','R2','R3']);
 assert.deepEqual(points.map(point=>point.observation_ids),[['a'],['b'],['c']]);
});

test('观测证据顺序和分页补齐不改变点数与显示编号，保留原记录证据ID',()=>{
 const geometry={slice_id:'layer1',measurement_positions_m:[[0,0],[1,1]],
  measurement_values_dbv_per_m:[-40,-50],support_observation_ids:[['a','b'],['c']]};
 const layers=[{geometry},{geometry:{...geometry,slice_id:'layer2',support_observation_ids:[['b','a'],['c']]}}];
 const before=scene.fieldMeasurementPoints(layers,[]);
 const after=scene.fieldMeasurementPoints(layers,[{record_id:'recordA',observation_id:'a',station_id:'device1'},
  {record_id:'recordC',observation_id:'c',station_id:'device2'}]);
 assert.equal(after.length,2);
 assert.deepEqual(after.map(point=>point.short_label),before.map(point=>point.short_label));
 assert.deepEqual(after.map(point=>point.display_key),before.map(point=>point.display_key));
 assert.deepEqual(after.map(point=>point.record_id),['recordA','recordC']);
 assert.equal(geometry.support_observation_ids[0][0],'a');
});
test('真实空间高度正交投影反变换保持XYZ，不用场强作为高度',()=>{
 const position=[-300,125,82],center=[-200,-100,100];
 for(const yaw of [-1,.3,2])for(const pitch of [.2,.85,1.3]){
  const screen=scene.projectSpace(position,center,yaw,pitch);
  const restored=scene.unprojectPlane([screen.x,screen.y],position[2],center,yaw,pitch);
  restored.forEach((value,index)=>assert.ok(Math.abs(value-position[index])<1e-8));
 }
});
test('未知空间高度不会从1.5米AGL或null推成0米',()=>{
 assert.equal(scene.spatialUp({position_enu_m:[1,2,null],antenna_height_agl_m:1.5}),null);
 assert.equal(scene.spatialUp({position_enu_m:[1,2,0]}),0);
});
test('仅同时同频同定义的已声明高度层可叠加',()=>{
 const layer={time_ns:'1234567890000000001',frequency_hz:800e6,bandwidth_hz:75000,detector:'RMS',layer_z_m:0,height_reference:'ENU_UP'};
 assert.equal(scene.sameFieldFrame(layer,{...layer,layer_z_m:20}),true);
 for(const changed of [{time_ns:'1234567890000000002'},{frequency_hz:900e6},{bandwidth_hz:25000},{detector:'peak'}])assert.equal(scene.sameFieldFrame(layer,{...layer,...changed}),false);
});
test('未知高度切片只展示自身，不复制成多高度场图',()=>{
 assert.equal(scene.sameFieldFrame({slice_id:'one',layer_z_m:null},{slice_id:'two',layer_z_m:null}),false);
});
test('点位详情保留原始接收量、换算值、AGL假设和未知U',()=>{
 const rows=Object.fromEntries(scene.fieldPointRows({value:55,unit:'dBuV',field_dbv_per_m:-36,position_enu_m:[1,2,null],antenna_height_agl_m:1.5,antenna_height_agl_basis:'engineering_assumed',calibration_basis:'engineering_assumed'}));
 assert.match(rows['原始接收量'],/55.000 dBuV/);assert.match(rows['换算场强'],/-36.000 dBV\/m/);assert.match(rows['空间高度 U'],/未知/);assert.match(rows['天线离地高度'],/工程假设/);
});
test('格心查阅按数组北向索引且不把标准差作为场强',()=>{
 const raster={unit:'dBV/m',geometry:{x_min_m:-20,y_min_m:-20,grid_size_m:10,shape:[2,2]},values:[[-80,-70],[-60,null]],stride:1};
 assert.equal(scene.nearbyPublishedGrid([-15,-5],raster).value_dbv_per_m,-60);
 assert.equal(scene.nearbyPublishedGrid([-5,-5],raster).value_dbv_per_m,null);
 assert.equal(scene.nearbyPublishedGrid([-15,-5],{...raster,unit:'dB'}),null);
});
test('用户暂定12m只作用于显示，真实高度优先且不回写未知ENU',()=>{
 const record={position_enu_m:[100,200,null],antenna_height_agl_m:1.5};
 assert.equal(scene.presentationUp(record,0),12);
 assert.deepEqual(record.position_enu_m,[100,200,null]);
 assert.equal(record.antenna_height_agl_m,1.5);
 assert.equal(scene.presentationUp({position_enu_m:[100,200,37]},0),37);
 assert.equal(scene.presentationUp(record,50),62);
});
test('分层显示间距不成为物理高度，等比例模式完全移除额外位移',()=>{
 assert.equal(scene.layerSeparationOffset(12,0,88,true)-scene.layerSeparationOffset(0,0,88,true),-88);
 assert.equal(scene.layerSeparationOffset(12,0,88,false),0);
 assert.equal(scene.layerSeparationOffset(0,0,88,false),0);
});
test('悬浮12m层的点击去除显示间距后仍反查原网格坐标',()=>{
 const position=[-245,-295,12],center=[-300,-300,100],scale=.4;
 const projected=scene.projectSpace(position,center,-.6,.85),offset=scene.layerSeparationOffset(12,0,88,true);
 const screen=[projected.x*scale,projected.y*scale+offset];
 const restored=scene.unprojectPlane([screen[0]/scale,(screen[1]-offset)/scale],12,center,-.6,.85);
 restored.forEach((value,index)=>assert.ok(Math.abs(value-position[index])<1e-8));
});
const display=require('../../../../.cache/ui_shared_contracts/maps/fieldDisplay.js');
test('联合色标同时包住冻结网格和实测换算值，测点不再饱和端点',()=>{
 const measurements=[-71.4678377,-53.9419100,-47.9919100];
 const limits=display.jointFieldColorLimits([-69,-50],measurements,1);
 assert.deepEqual(limits,[-72,-47]);
 assert.ok(measurements.every(value=>value>limits[0]&&value<limits[1]));
});
test('无效测点不以零值扩大色标，常量网格保留非零色标跨度',()=>{
 assert.deepEqual(display.jointFieldColorLimits([-50.5,-49.5],[null,undefined,NaN,Infinity],1),[-50.5,-49.5]);
 assert.deepEqual(display.jointFieldColorLimits([-69,-50],[null,-55],1),[-69,-50]);
});
test('联合色标下测点和GP后验有不同颜色，不通过改数值掩盖差异',()=>{
 const palette=['#000080','#004cff','#00cfff','#00e8a2','#b8ff00','#ffe000','#ff6200','#d50000','#800000'];
 assert.notDeepEqual(display.paletteColor(-71.4678377,[-72,-47],palette),display.paletteColor(-67.9062588,[-72,-47],palette));
});

test('外推纹理按北向翻转且只标状态3，支撑和缺值保持无纹理',()=>{
 const states=[[3,2],[0,3]],before=JSON.stringify(states);
 const pixels=display.extrapolationPattern(states,4,4,2,1,.2);
 const alpha=(x,y)=>pixels[(y*4+x)*4+3];
 assert.equal(alpha(0,0),0);assert.equal(alpha(2,0),51);
 assert.equal(alpha(1,3),51);assert.equal(alpha(3,3),0);
 assert.equal(JSON.stringify(states),before);
 assert.throws(()=>display.extrapolationPattern(states,4,4,0,1,.2));
});

test('平面概览不拉伸长方形网格，点击按原北向米坐标往返',()=>{
 const grid={x_min_m:-20,y_min_m:100,grid_size_m:10,shape:[2,4]};
 const frame=scene.overviewGridFrame(grid,240,24);
 assert.equal(frame.width,192);assert.equal(frame.height,96);
 const position=[-15,115],pixel=scene.overviewPixelForPosition(position,grid,240,24);
 assert.deepEqual(scene.overviewPositionAtPixel(pixel,grid,240,24),position);
 assert.equal(scene.overviewPositionAtPixel([frame.left,frame.top-1],grid,240,24),null);
 assert.equal(scene.overviewPositionAtPixel([frame.left+frame.width,frame.top+10],grid,240,24),null);
 assert.equal(scene.overviewPositionAtPixel([frame.left,frame.top],grid,240,24),null);
});
