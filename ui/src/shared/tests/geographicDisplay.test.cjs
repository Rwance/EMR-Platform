/** EPSG解析数值与独立pyproj参考；不生成业务观测。 */
const {test}=require('node:test');const assert=require('node:assert/strict');
const geo=require('../../../../.cache/ui_shared_contracts/maps/geographicDisplay.js');
const configuration=require('../../../public/map-display.json').wgs84;
const fixture=require('./fixtures/geographic_reference.json');
test('已知三维ENU及未知高度计算参考面均与独立pyproj逆变换相符',()=>{
 for(const row of fixture.rows){const result=geo.localToGeographic(row.local,row.origin,configuration,row.known_up?row.local[2]:null);
  assert.ok(Math.abs(result.longitude_deg-row.geographic[0])<1e-9);assert.ok(Math.abs(result.latitude_deg-row.geographic[1])<1e-9);
 }
});
test('地图点选往返保持原ENU索引位置且不把未知高度写入观测',()=>{
 for(const row of fixture.rows){const original=JSON.stringify(row);const location=geo.localToGeographic(row.local,row.origin,configuration,row.known_up?row.local[2]:null);
 const local=geo.geographicToLocal(location.longitude_deg,location.latitude_deg,row.origin,configuration,row.known_up?row.local[2]:null);
 assert.ok(Math.abs(local[0]-row.local[0])<1e-5);assert.ok(Math.abs(local[1]-row.local[1])<1e-5);assert.equal(JSON.stringify(row),original);}
});
test('无原点或把米坐标冒充经纬度时拒绝地理叠加',()=>{
 assert.equal(geo.isGeographicOrigin(null),false);assert.equal(geo.isGeographicOrigin([440000,3520000,0]),false);
 assert.throws(()=>geo.localToGeographic([1,2],[440000,3520000,0],configuration),/缺少有效/);
});
test('配准纹理从西北向东南排列，保留grid南北方向',()=>{
 const origin=[113.511252,31.854775,0],geometry={x_min_m:-800,y_min_m:-800,grid_size_m:10,shape:[100,100]};
 const mesh=geo.rasterMesh(geometry,origin,configuration,4),northwest=mesh.vertices[0],southeast=mesh.vertices.at(-1);
 const northwestLocal=geo.geographicToLocal(northwest.location.longitude_deg,northwest.location.latitude_deg,origin,configuration);
 const southeastLocal=geo.geographicToLocal(southeast.location.longitude_deg,southeast.location.latitude_deg,origin,configuration);
 assert.ok(Math.abs(northwestLocal[0]+800)<1e-5&&Math.abs(northwestLocal[1]-200)<1e-5);
 assert.ok(Math.abs(southeastLocal[0]-200)<1e-5&&Math.abs(southeastLocal[1]+800)<1e-5);
});

test('空ENU记录使用原始接收经纬度且不伪造高度',()=>{
 const record={position_enu_m:[null,null,null],position_m:null,longitude_deg:113.50497,latitude_deg:31.851204,geodetic_datum:'WGS84'};
 const result=geo.displayRecordLocation(record,[113.511252,31.854775,0],configuration);
 assert.equal(result.longitude_deg,113.50497);assert.equal(result.latitude_deg,31.851204);assert.equal(result.height_m,null);assert.equal(result.coordinate_basis,'raw_receiver_geographic_coordinates');
});
test('非WGS84原始经纬度不会直接放上WGS84底图',()=>{
 assert.throws(()=>geo.displayRecordLocation({longitude_deg:113.5,latitude_deg:31.8,geodetic_datum:'GCJ02'},[113.5,31.8,0],configuration),/不是WGS84/);
});

test('1km实用区域的16分片纹理配准误差小于0.05米，不把误差当作现场定位精度',()=>{
 const origin=[113.511252,31.854775,0],geometry={x_min_m:-800,y_min_m:-800,grid_size_m:10,shape:[100,100]};
 const mesh=geo.rasterMesh(geometry,origin,configuration,16),project=location=>[configuration.semi_major_axis_m*location.longitude_deg*Math.PI/180,configuration.semi_major_axis_m*Math.log(Math.tan(Math.PI/4+location.latitude_deg*Math.PI/360))];
 let maximumError=0;
 for(let row=0;row<mesh.rows;row++)for(let column=0;column<mesh.columns;column++){
  const indexes=[row*(mesh.columns+1)+column,row*(mesh.columns+1)+column+1,(row+1)*(mesh.columns+1)+column+1];
  const vertices=indexes.map(index=>mesh.vertices[index]);const east=vertices.reduce((sum,vertex)=>sum+(-800+vertex.u*1000),0)/3,north=vertices.reduce((sum,vertex)=>sum+(200-vertex.v*1000),0)/3;
  const exact=project(geo.localToGeographic([east,north],origin,configuration));
  const predicted=[0,1].map(axis=>vertices.reduce((sum,vertex)=>sum+project(vertex.location)[axis],0)/3);
  maximumError=Math.max(maximumError,Math.hypot(exact[0]-predicted[0],exact[1]-predicted[1])*Math.cos(origin[1]*Math.PI/180));
 }
 assert.ok(maximumError<0.05,'纹理配准近似误差过大：'+maximumError);
});
