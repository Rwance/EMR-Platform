/** 视图恢复和地址版本隔离，不构造算法结果。 */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const location=require('../../../../.cache/ui_shared_contracts/lib/workspaceLocation.js');

test('明确地址中的模块版本视图不受其他浏览器状态影响',()=>{
    assert.deepEqual(location.workspaceLocation('?module=field&run=real-run&view=geographic&basemap=satellite'),
        {module:'field',run:'real-run',view:'geographic',basemap:'satellite'});
});
test('无效模块与视图不能进入工作台状态',()=>{
    assert.deepEqual(location.workspaceLocation('?module=bad&view=bad&basemap=bad'),{module:null,run:'',view:null,basemap:null});
});
test('切换模块或版本清除旧视图但保留无关地址参数',()=>{
    const address=location.workspaceUrl('http://localhost/?module=field&run=first&view=local&basemap=none&extra=1','trajectory','second');
    assert.equal(address.search,'?module=trajectory&run=second&extra=1');
});
test('刷新同一版本不覆盖明确指定的地图模式',()=>{
    const address=location.workspaceUrl('http://localhost/?module=field&run=first&view=geographic&basemap=satellite','field','first');
    assert.equal(address.searchParams.get('view'),'geographic');
    assert.equal(address.searchParams.get('basemap'),'satellite');
});
test('迁移旧米制偏好时默认直接显示地理地图',()=>{
    assert.equal(location.initialSceneMode(true,'',{sceneMode:'local'}),'geographic');
});
test('新界面中主动选择的米制模式仍能恢复且明确地址优先',()=>{
    const preferences={displayPreferencesVersion:location.DISPLAY_PREFERENCES_VERSION,sceneMode:'local'};
    assert.equal(location.initialSceneMode(true,'',preferences),'local');
    assert.equal(location.initialSceneMode(true,'?view=geographic',preferences),'geographic');
});
test('没有地理坐标时地址也不能强行产生地图坐标',()=>{
    assert.equal(location.initialSceneMode(false,'?view=geographic',{}),'local');
});
test('场强默认三维视图不被旧二维偏好阻挡，主动选择仍可恢复',()=>{
 assert.equal(location.initialSceneMode(true,'',{sceneMode:'geographic'},true),'volume');
 assert.equal(location.initialSceneMode(true,'',{sceneMode:'geographic',fieldVolumeViewVersion:1},true),'geographic');
 assert.equal(location.initialSceneMode(false,'?view=volume',{},true),'volume');
});
test('频谱和轨迹不能从场强继承三维视图',()=>{
 assert.notEqual(location.initialSceneMode(true,'?view=volume',{},false),'volume');
});
