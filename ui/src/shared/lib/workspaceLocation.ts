/** 工作台地址约定：明确指定的模块、版本与视图优先于旧浏览器偏好，不参与计算。 */
export type TaskKind = 'occupancy' | 'field' | 'trajectory';
export const DISPLAY_PREFERENCES_VERSION = 2;
export const BOOT_RETRY_INTERVAL_MS = 3000;
export const API_REQUEST_TIMEOUT_MS = 20000;
export const BASEMAP_LOAD_TIMEOUT_MS = 15000;

export function workspaceLocation(search: string) {
    const parameters = new URLSearchParams(search);
    const module = parameters.get('module');
    return {
        module: ['occupancy', 'field', 'trajectory'].includes(module || '') ? module as TaskKind : null,
        run: parameters.get('run') || '',
        view: ['geographic', 'local', 'volume'].includes(parameters.get('view') || '') ? parameters.get('view') : null,
        basemap: ['satellite', 'custom', 'none'].includes(parameters.get('basemap') || '') ? parameters.get('basemap') : null,
    };
}

export function workspaceUrl(href: string, module: TaskKind, run: string) {
    const address = new URL(href);
    // 切换结果不能继承上一模块的视图筛选，避免未知坐标模块出现空地图
    if (address.searchParams.get('module') !== module || address.searchParams.get('run') !== run) {
        address.searchParams.delete('view');
        address.searchParams.delete('basemap');
    }
    address.searchParams.set('module', module);
    if (run) address.searchParams.set('run', run);
    else address.searchParams.delete('run');
    return address;
}

export function updateWorkspaceLocation(module: TaskKind, run: string) {
    history.replaceState(null, '', workspaceUrl(window.location.href, module, run));
}

export function updateDisplayLocation(name: 'view' | 'basemap', value: string) {
    const address = new URL(window.location.href);
    address.searchParams.set(name, value);
    history.replaceState(null, '', address);
}

export function initialSceneMode(geographicAvailable: boolean, search: string, preferences: Record<string, unknown>, allowVolume=false) {
    const requested = workspaceLocation(search).view;
    if(allowVolume&&requested==='volume')return 'volume';
    if(allowVolume&&!requested)return preferences.fieldVolumeViewVersion===1&&['volume','local','geographic'].includes(String(preferences.sceneMode))?String(preferences.sceneMode):'volume';
    if (!geographicAvailable) return 'local';
    if (requested&&requested!=='volume') return requested;
    // 旧米制界面偏好只迁移一次；新界面中主动选择的米制视图仍可恢复
    return preferences.displayPreferencesVersion === DISPLAY_PREFERENCES_VERSION && preferences.sceneMode === 'local'
        ? 'local' : 'geographic';
}
