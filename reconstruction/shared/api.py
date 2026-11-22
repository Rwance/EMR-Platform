"""直接任务导入、计算、可恢复控制、结果查询和校验导出API。

输入文件只属于当前任务会话，无共享目录登记前置。依据stage2_plan第1、3节。
"""
import json
import numpy as np
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import Field

from ..common import BUILD_ID, api_time, digest, to_ns, utcnow
from ..raw_ingest import RawStore
from ..workbench.contracts import StrictRequest, TaskKind, settings
from .configuration import parameters
from .inputs import import_files
from .storage import initialize_storage, load_array

ROUTER = APIRouter(prefix='/api/compute')


class ImportRequest(StrictRequest):
    task_kind: TaskKind
    name: str = Field(min_length=1,max_length=150)
    mode: Literal['upload','paths'] = 'upload'
    root_id: str = '0'
    relative_paths: list[str] = Field(default_factory=list)


class CalculationRequest(StrictRequest):
    session_id: str
    task_kind: TaskKind
    name: str = '独立计算'
    start_record: int = Field(default=0,ge=0)
    record_limit: int | None = Field(default=None,gt=0)
    reference_file_ids: list[str] = Field(default_factory=list)
    background_roles: dict[str, Literal['pre_background','task_background','observation']] = Field(default_factory=dict)
    options: dict = Field(default_factory=dict)
    idempotency_key: str | None = None


class RunAction(StrictRequest):
    action: Literal['pause','resume','cancel','retry']


class FieldPointQuery(StrictRequest):
    """指定已发布切片及同维度ENU米坐标；查询输出dBV/m与条件标准差dB。说明书8.2。"""
    slice_index: int = Field(ge=0)
    positions_m: list[list[float]]


@ROUTER.post('/runs/{run_id}/field-points')
def query_field_points(run_id: str, body: FieldPointQuery, request: Request):
    """调用冻结模型查询ENU点；dBV/m、dB条件标准差及独立状态，说明书8.2。"""
    from .field_queries import query_frozen_model
    store = request.app.state.store
    run = store.run(run_id)
    if run['status'] not in ('succeeded', 'partial'):
        raise ValueError('模型尚未发布')
    return api_time(query_frozen_model(store, run_id, body.slice_index, body.positions_m))


class ExportRequest(StrictRequest):
    run_id: str


class IdentityMapping(StrictRequest):
    observation_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)


class IdentityRevisionRequest(StrictRequest):
    mappings: list[IdentityMapping] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=1000)


def current_store(request: Request):
    """取得应用存储，不共享数据库连接，不打开任何原始文件。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    return request.app.state.store


def mount_calculations(app, store) -> None:
    """建立当前任务元数据表并挂载路由；不扫描G盘、不创建模拟批次。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    initialize_storage(store)
    with store.connect() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS removed_calculation_records(run_id TEXT PRIMARY KEY, removed_at TEXT NOT NULL)")
    app.include_router(ROUTER)


@ROUTER.get('/config')
def computation_configuration(store=Depends(current_store)):
    """返回独立计算配置及允许原地访问根；不返回共享文件目录。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    return {'settings':settings(),'roots':RawStore(store).roots(),'stage':'independent_calculation',
            'runtime_contract_version':1,'backend_build_id':BUILD_ID,
            'capabilities': {'field_spatial_dimension': True}}


@ROUTER.get('/field-calibration-template')
def field_calibration_template():
    """返回待填写的校准接入模板；空字段不提供物理参数，不作为实测校准。方案第6、8章。"""
    from fastapi.responses import JSONResponse
    template = {
        'template_only': True,
        'instructions': '填入有来源的真实参数并将template_only改为false。可添加多条设备/频段记录。',
        'records': [{
            'calibration_id': None, 'station_id': None, 'status': 'valid',
            'frequency_low_hz': None, 'frequency_high_hz': None,
            'valid_start_ns': None, 'valid_end_ns': None,
            'antenna_factor_db_per_m': None, 'cable_loss_db': None,
            'receiver_gain_db': None, 'impedance_ohm': None,
            'evidence_description': None,
            'cross_calibration_group': None,
            'measurement_standard_uncertainty_db': None,
            'position_definition': {
                'antenna_altitude_m': None, 'altitude_datum': None, 'height_evidence': None,
                'altitude_reference_point': None, 'ground_altitude_m': None, 'ground_altitude_datum': None,
                'antenna_height_agl_m': None, 'antenna_offset_up_m': None,
                'vertical_datum_name': None, 'geoid_undulation_m': None, 'geoid_model': None,
            },
            'measurement_definition': {
                'height_m': None, 'height_datum': None, 'polarization': None, 'detector': None,
                'clock_offset_ns': None, 'time_uncertainty_s': None, 'time_sync_evidence': None,
            },
        }],
    }
    return JSONResponse(template, headers={'Content-Disposition': 'attachment; filename="calibration.json"'})


@ROUTER.get('/competition-template')
def competition_template(task_kind: TaskKind):
    """下载空任务元数据，坐标和预定格必须来自实际任务，不带评分真值。"""
    from fastapi.responses import JSONResponse
    if task_kind==TaskKind.TRAJECTORY:raise ValueError('此模板适用于占用和场强')
    parameters={'analysis_profile':'competition','start_ns':None}
    if task_kind==TaskKind.FIELD:
        from .configuration import rules
        parameters.update(origin_lon_lat_alt=None,bounds_m=None, polarization=None,detector=None,
            bandwidth_hz=None,field_frequency_hz=None,evaluation_cells=[], vertical_definition={
                'origin_height_datum':'WGS84_ELLIPSOIDAL','origin_height_evidence':None,
                'region_z_min_m':None,'region_height_m':rules()['field']['scene_vertical_extent_m'],
                'layer_policy':'explicit_layers','layer_heights_m':[],
                'definition_basis':'engineering_declared','definition_evidence':None})
    return JSONResponse({'record_kind':'CompetitionTaskDefinition','template_only':True,'parameters':parameters},
                        headers={'Content-Disposition':'attachment; filename="task_definition.json"'})


@ROUTER.get('/source-assignments-template')
def source_assignments_template():
    """源—信道标识接入约定，不提供未知源的猜测身份或发射时段。"""
    from fastapi.responses import JSONResponse
    return JSONResponse({'record_kind':'SourceChannelAssignment','records':[],
        'record_template':{name:None for name in ('source_id','station_id','frequency_low_hz','frequency_high_hz',
            'start_ns','end_ns','identity_basis','identity_evidence')}},
        headers={'Content-Disposition':'attachment; filename="source_assignments.json"'})


@ROUTER.get('/imports/{session_id}/suggested-start')
def suggested_window_start(session_id: str, store=Depends(current_store)):
    """读取所选观测的首条时间，作为600秒起点候选；原始时钟依据保留。"""
    imported=get_import(session_id,store)
    from .competition_probe import suggested_start
    return suggested_start(import_files(store,session_id),imported['task_kind'],{})


@ROUTER.get('/imports/{session_id}/height-preview')
def imported_height_preview(session_id: str, store=Depends(current_store)):
    """有界预览所选场强文件高度语义，不扫描共享目录、不自动认定0海拔为真实原点。"""
    imported = get_import(session_id, store)
    if imported['task_kind'] != TaskKind.FIELD:
        raise ValueError('高度预览适用于场强任务')
    from .field_height_probe import height_preview
    return height_preview(import_files(store, session_id), {})


@ROUTER.post('/imports',status_code=201)
def create_import(body: ImportRequest, store=Depends(current_store)):
    """创建当前任务文件会话；paths逐个只读引用，upload走分块传输，均不扫共享根。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if len(body.relative_paths) > parameters()['maximum_import_files']:
        raise ValueError('文件数量超过本次导入配置限额')
    raw_store = RawStore(store)
    session = raw_store.create(body.name,'registered' if body.mode=='paths' else 'upload')
    if body.mode == 'paths':
        for relative in body.relative_paths:
            path = raw_store.source(body.root_id,relative)
            if not path.is_file():
                raise ValueError('只接受明确选中的文件，不递归扫描目录：'+relative)
            raw_store.register_file(session['id'],path,relative)
    with store.connect() as connection:
        connection.execute('INSERT INTO calculation_imports VALUES(?,?,?)',(session['id'],body.task_kind,body.name))
    return {'session_id':session['id'],'task_kind':body.task_kind,'mode':body.mode}


@ROUTER.get('/imports/{session_id}')
def get_import(session_id: str, store=Depends(current_store)):
    """返回本次文件列表及封存状态；mtime_ns转字符串，无共享索引。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    with store.connect() as connection:
        metadata = connection.execute('SELECT * FROM calculation_imports WHERE session_id=?',(session_id,)).fetchone()
        if metadata is None:
            raise KeyError('没有当前任务的导入会话')
        sources = [dict(row) for row in connection.execute('SELECT * FROM raw_asset WHERE session_id=? ORDER BY relative_path',(session_id,))]
    return api_time({**dict(metadata),'files':sources,'mode':RawStore(store).session(session_id)['mode']})


@ROUTER.post('/imports/{session_id}/extend', status_code=201)
def extend_import(session_id: str, store=Depends(current_store)):
    """将本次原件引用复制为可追加小文件的会话，不复制文件内容或改写旧运行快照。
    输入为现有任务会话；输出新会话和文件ID映射，供校准/任务定义/独立参考分块上传。
    依据：方案第8章；原件mtime与头摘要由import_files校验。
    """
    imported = get_import(session_id, store)
    sources = import_files(store, session_id)
    raw_store = RawStore(store)
    session = raw_store.create(imported['name'], 'upload')
    mappings = {}
    for source in sources:
        mappings[source['id']] = raw_store.register_file(session['id'], source['path'], source['relative_path'])
    with store.connect() as connection:
        connection.execute('INSERT INTO calculation_imports VALUES(?,?,?)',
                           (session['id'], imported['task_kind'], imported['name']))
    return {**get_import(session['id'], store), 'previous_file_ids': mappings}


def validate_options(options: dict) -> dict:
    """验证m/Hz/ns任务参数的真实边界；规则门限不在可修改项中。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    selected=dict(options)
    for name, choices in (('field_time_alignment', ('native', 'filename_engineering')),
                          ('field_height_policy', ('preserve_raw_strata', 'engineering_common_agl'))):
        if name in selected and selected[name] not in choices:
            raise ValueError(name + '取值无效')
        if selected.get(name, choices[0]) != choices[0] and (selected.get('field_calibration_mode') != 'engineering' or selected.get('analysis_profile') == 'competition'):
            raise ValueError(name + '仅适用显式工程诊断模式')
    if selected.get('analysis_profile','diagnostic') not in ('diagnostic','competition'):
        raise ValueError('分析模式无效')
    if selected.get('estimator', 'residual_gp') not in ('residual_gp', 'idw'):
        raise ValueError('场图估计器须为residual_gp或idw基线')
    if 'gp' in selected and not isinstance(selected['gp'], dict):
        raise ValueError('gp须为参数对象')
    if 'field_spatial_dimension' in selected or 'gp' in selected:
        dimension = selected.get('field_spatial_dimension', selected.get('gp', {}).get('distance_dimensions', 2))
        if type(dimension) is not int or dimension not in (2, 3):
            raise ValueError('field_spatial_dimension须为2或3')
        if dimension == 3:
            if selected.get('estimator', 'residual_gp') != 'residual_gp':
                raise ValueError('受限IDW是二维基线，不能声明为三维体积算法')
            if not selected.get('vertical_definition'):
                raise ValueError('三维GP须声明ENU原点、高度基准和查询高度层')
            if selected.get('field_height_policy') == 'engineering_common_agl':
                raise ValueError('共同假定离地高度不提供三维空间高度，不能用于三维GP')
        selected['gp'] = {**parameters()['field']['gp'], **selected.get('gp', {}), 'distance_dimensions': dimension}
    if 'field_target_band' in selected:
        band = selected['field_target_band']
        if not isinstance(band, dict) or set(band) != {'frequency_low_hz', 'frequency_high_hz'}:
            raise ValueError('field_target_band必须给定Hz上下边界')
        if not np.isfinite(list(band.values())).all() or not 0 < band['frequency_low_hz'] < band['frequency_high_hz']:
            raise ValueError('目标频带上下界必须为正且递增')
    for name, choices in (('field_calibration_mode', ('strict','engineering')), ('field_time_mode', ('observed','competition','window'))):
        if name in selected and selected[name] not in choices:
            raise ValueError(name + '取值无效')
    for name in ('start_ns','end_ns'):
        if name in selected:
            selected[name]=str(to_ns(selected[name]))
    if 'start_ns' in selected and 'end_ns' in selected and int(selected['end_ns'])<=int(selected['start_ns']):
        raise ValueError('时间窗口需满足start<end')
    for name in ('frequency_low_hz','frequency_high_hz','bandwidth_hz','support_radius_m','field_frequency_hz'):
        if name in selected and (not isinstance(selected[name],(int,float)) or not np.isfinite(selected[name]) or selected[name]<=0):
            raise ValueError(name+'必须为有限正数')
    if 'frequency_low_hz' in selected and 'frequency_high_hz' in selected and selected['frequency_high_hz']<=selected['frequency_low_hz']:
        raise ValueError('频率范围必须递增')
    if 'bounds_m' in selected:
        bounds=selected['bounds_m']
        if len(bounds)!=4 or not np.isfinite(bounds).all() or bounds[2]<=bounds[0] or bounds[3]<=bounds[1]:
            raise ValueError('bounds_m需为有效[x_min,y_min,x_max,y_max]')
    if 'origin_lon_lat_alt' in selected and (len(selected['origin_lon_lat_alt'])!=3 or not np.isfinite(selected['origin_lon_lat_alt']).all()):
        raise ValueError('坐标原点需为有限[经度,纬度,高度m]')
    if 'origin_lon_lat_alt' in selected and not (-180 <= selected['origin_lon_lat_alt'][0] <= 180 and -90 <= selected['origin_lon_lat_alt'][1] <= 90):
        raise ValueError('原点经纬度越界')
    for name in ('height_m', 'scoring_interpolation_maximum_gap_s'):
        if name in selected and selected[name] is not None and not np.isfinite(selected[name]):
            raise ValueError(name + '必须为有限数')
    if selected.get('scoring_interpolation_maximum_gap_s') is not None and selected['scoring_interpolation_maximum_gap_s'] <= 0:
        raise ValueError('评分插补最大间隔必须为正秒数；未确认时保持null')
    return selected


@ROUTER.post('/runs',status_code=202)
def create_calculation(body: CalculationRequest, store=Depends(current_store)):
    """锁定文件/配置并排队；仅固定规则外的任务选项可调整，不接受自定义3dB门限。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from ..common import BUILD_ID,read_json
    heartbeat=store.data/'worker_heartbeat.json'
    if heartbeat.exists() and read_json(heartbeat).get('build_id')!=BUILD_ID:
        raise ValueError('API与工作进程构建版本不一致，拒绝新计算；请正常重启Python入口')
    imported = get_import(body.session_id,store)
    if imported['task_kind'] != body.task_kind:
        raise ValueError('导入会话与子任务类型不一致')
    allowed = {'frequency_low_hz','frequency_high_hz','start_ns','end_ns','origin_lon_lat_alt','bounds_m',
               'height_m','support_radius_m','polarization','detector','height_datum','bandwidth_hz','scoring_interpolation_maximum_gap_s','field_calibration_mode','field_time_mode','analysis_profile','evaluation_cells','field_frequency_hz','vertical_definition','estimator','field_target_band','field_time_alignment','field_height_policy'}
    if set(body.options)-allowed:
        raise ValueError('不支持的任务选项：'+','.join(set(body.options)-allowed))
    if body.options.get('field_time_mode') == 'window' and body.options.get('field_calibration_mode') != 'engineering':
        raise ValueError('工程时窗仅适用显式工程估计模式')
    sources = import_files(store,body.session_id)
    identifiers = {source['id'] for source in sources}
    if not set(body.reference_file_ids) <= identifiers:
        raise ValueError('参考文件不属于本次导入')
    from .background import resolve_background_roles
    background_roles = resolve_background_roles(sources, body.background_roles)
    if set(background_roles) & set(body.reference_file_ids):
        raise ValueError('背景参考不能同时作为独立评分真值')
    if background_roles and body.task_kind != TaskKind.OCCUPANCY:
        raise ValueError('SHR背景噪声用途仅适用占用任务')
    automatic_candidates = {}
    if body.task_kind == TaskKind.OCCUPANCY and not background_roles:
        from .background_discovery import discover_backgrounds
        automatic_candidates = discover_backgrounds(store, sources, background_roles, set(body.reference_file_ids) | set(body.background_roles))
    from .competition import task_parameters, validate_competition_field
    selected_options = task_parameters(sources,body.options,{'reference_file_ids':body.reference_file_ids})
    selected_options = validate_options(selected_options)
    if body.task_kind == TaskKind.FIELD and selected_options.get('vertical_definition'):
        from .field_vertical import validate_vertical_definition
        validate_vertical_definition(selected_options['vertical_definition'])
        if not selected_options.get('origin_lon_lat_alt'):
            raise ValueError('空间高度层必须明确任务ENU原点及其椭球高，不使用自动零高原点')
    if body.task_kind == TaskKind.FIELD and selected_options.get('analysis_profile') == 'competition':
        validate_competition_field(selected_options)
    configuration = {**body.model_dump(mode='json',exclude={'idempotency_key'}),'sources':sources,
                     'background_roles': background_roles, 'automatic_background_candidates': automatic_candidates,
                     'options':{'default_bandwidth_hz':parameters()['default_bandwidth_hz'],**selected_options},'effective_settings':settings()}
    if body.task_kind == TaskKind.FIELD:
        from ..workbench.harogic_wav import format_configuration
        configuration['source_adapter_configuration'] = format_configuration()
    return api_time(store.queue('raw_compute',config=configuration,key=body.idempotency_key))


@ROUTER.get('/runs')
def list_calculations(task_kind: TaskKind | None = None, store=Depends(current_store)):
    """分页规模内读取独立任务历史，UTC ns不经浮点，空任务不返回假结果。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    condition, arguments = "task IN ('raw_compute','raw_calculation_export') AND id NOT IN (SELECT run_id FROM removed_calculation_records)", []
    if task_kind:
        condition += " AND json_extract(config,'$.task_kind')=?"
        arguments.append(task_kind.value)
    with store.connect() as connection:
        rows=[dict(row) for row in connection.execute("SELECT id,task,status,progress,message,created,error,result_path,json_extract(config,'$.task_kind') task_kind,json_extract(config,'$.name') name,json_extract(config,'$.parent_run_id') parent_run_id FROM runs WHERE "+condition+' ORDER BY created DESC LIMIT ?',[*arguments,settings()['algorithm']['resource']['maximum_page_size']])]
    for row in rows:
        row['config']={name:row.pop(name) for name in ('task_kind','name','parent_run_id')}
    return api_time(rows)


@ROUTER.delete('/runs/{run_id}')
def remove_calculation_record(run_id: str, store=Depends(current_store)):
    """移除工作台历史记录，保留原始文件和审计产物。父版本与其导出记录在同一事务内移除。"""
    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        selected = connection.execute('SELECT task FROM runs WHERE id=?', (run_id,)).fetchone()
        if not selected or selected['task'] not in ('raw_compute', 'raw_calculation_export'):
            raise KeyError('未找到计算或导出记录')
        records = connection.execute("""SELECT id,status FROM runs WHERE id=? OR
            (task='raw_calculation_export' AND json_extract(config,'$.parent_run_id')=?)""", (run_id, run_id)).fetchall()
        if any(record['status'] in ('queued','running') for record in records):
            raise ValueError('任务或关联导出仍在处理，请在完成或取消后删除')
        connection.executemany('INSERT OR IGNORE INTO removed_calculation_records VALUES(?,?)',
                               [(record['id'], utcnow()) for record in records])
    return {'removed_ids': [record['id'] for record in records]}


@ROUTER.get('/runs/{run_id}')
def calculation_result(run_id: str, store=Depends(current_store)):
    """返回状态与轻量结果；大量判决/事件通过records分页，不轮询整份数组。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    run = store.run(run_id)
    if run['task'] not in ('raw_compute','raw_calculation_export'):
        raise ValueError('不是独立计算任务')
    result = store.result(run_id) if run['status'] in ('succeeded','partial') else None
    if result:
        result = {key:value for key,value in result.items() if key not in ('points','fixes')}
        if run['task'] == 'raw_compute' and run['config']['task_kind'] == 'occupancy':
            from .occupancy_scorecard import build_occupancy_scorecard
            from .occupancy_scope import build_observation_scope, window_occupancy_bounds
            result['occupancy_scorecard'] = build_occupancy_scorecard(result)
            result['summaries'] = [{**row, **window_occupancy_bounds(row)} for row in result.get('summaries', [])]
            result['observation_scope'] = build_observation_scope(result, run['config'])
            sensitivity_path = store.data / 'reports' / 'occupancy_sensitivity' / (run_id + '.json')
            if sensitivity_path.exists():
                from ..common import read_json
                sensitivity = read_json(sensitivity_path)
                if sensitivity.get('parent_result_sha256') == digest(Path(run['result_path'])/'result.json'):
                    result['noise_sensitivity'] = {key: value for key, value in sensitivity.items() if key not in ('channels', 'diagnostic_configuration')}
        if run['task'] == 'raw_compute' and run['config']['task_kind'] == 'field':
            from .field_acceptance import audit_field_acceptance
            result['formal_acceptance'] = audit_field_acceptance(result, run['config'])
            diagnostic_path = store.data / 'reports' / 'field_generalization' / (run_id+'.json')
            if diagnostic_path.exists():
                from ..common import read_json
                diagnostic = read_json(diagnostic_path)
                if diagnostic.get('parent_result_sha256') == digest(Path(run['result_path'])/'result.json'):
                    result['field_generalization'] = {key:value for key,value in diagnostic.items() if key not in ('spatial_records','temporal_records')}
        for name in ('excluded','issues','conflicts'):
            if name in result:
                result[name+'_total_count']=len(result[name])
                result[name]=result[name][:settings()['algorithm']['resource']['result_page_size']]
    public_run = {key: value for key, value in run.items() if key != 'config'}
    public_run['config'] = {name: run['config'].get(name) for name in ('task_kind', 'name', 'parent_run_id')}
    return api_time({'run': public_run, 'result': result})


@ROUTER.get('/runs/{run_id}/noise-sensitivity')
def noise_sensitivity_report(run_id: str, store=Depends(current_store)):
    """下载已计算的真实IQ敏感性诊断；SHA绑定父结果，不在HTTP请求中运行耗时计算。审查S03。"""
    from ..common import read_json
    run = store.run(run_id)
    path = store.data / 'reports' / 'occupancy_sensitivity' / (run_id + '.json')
    if not path.exists():
        raise ValueError('此版本尚未运行噪声敏感性诊断')
    if read_json(path).get('parent_result_sha256') != digest(Path(run['result_path'])/'result.json'):
        raise ValueError('敏感性报告不属于当前冻结结果')
    return FileResponse(path, media_type='application/json', filename='noise_sensitivity_'+run_id+'.json')


@ROUTER.get('/runs/{run_id}/field-generalization')
def field_generalization_report(run_id: str, store=Depends(current_store)):
    """下载同版本逐站/跨时段诊断，SHA绑定冻结父结果；不是正式独立参考评分。审查S07。"""
    from ..common import read_json
    run = store.run(run_id)
    path = store.data/'reports'/'field_generalization'/(run_id+'.json')
    if not path.exists():
        raise ValueError('此版本尚未执行逐站/跨时段留出诊断')
    if read_json(path).get('parent_result_sha256') != digest(Path(run['result_path'])/'result.json'):
        raise ValueError('留出诊断不属于当前冻结结果')
    return FileResponse(path, media_type='application/json', filename='field_generalization_'+run_id+'.json')


@ROUTER.get('/runs/{run_id}/records')
def query_records(run_id: str, kind: str, offset: int = 0, limit: int = 50, channel_id: str | None = None, grid_id: str | None = None, store=Depends(current_store)):
    """读取元数据实体，或轨迹点；limit受配置限制，返回质量位及UTC ns字符串。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if offset < 0 or not 0 < limit <= settings()['algorithm']['resource']['maximum_page_size']:
        raise ValueError('分页范围非法')
    run = store.run(run_id)
    if kind in ('TrackPoint','LocationFix') and run['status'] in ('succeeded','partial'):
        result = store.result(run_id)
        records = result['points' if kind=='TrackPoint' else 'fixes']
        return api_time({'rows':records[offset:offset+limit],'total':len(records)})
    with store.connect() as connection:
        condition='run_id=? AND record_kind=?'
        arguments=[run_id,kind]
        if channel_id:
            condition+=' AND channel_id=?'
            arguments.append(channel_id)
        if grid_id:
            statistics=store.result(run_id).get('point_statistics',[])
            statistic=next((item for item in statistics if item['grid_id']==grid_id),None)
            if statistic is None:raise KeyError('没有该频率网格')
            frequency_hash=statistic['array_references']['frequency_centers_hz']['sha256']
            condition += " AND (json_extract(payload,'$.grid_id')=? OR json_extract(payload,'$.array_references.frequency_hz.sha256')=?)"
            arguments.extend([grid_id,frequency_hash])
        total = connection.execute('SELECT count(*) FROM calculation_rows WHERE '+condition,arguments).fetchone()[0]
        records = [json.loads(row['payload']) for row in connection.execute('SELECT payload FROM calculation_rows WHERE '+condition+' ORDER BY time_ns,record_id LIMIT ? OFFSET ?',[*arguments,limit,offset])]
    return api_time({'rows':records,'total':total})


@ROUTER.get('/runs/{run_id}/frequency-points')
def frequency_points(run_id: str, grid_id: str, offset: int=0, limit: int | None=None, store=Depends(current_store)):
    """完整频点统计分页，Hz和计数无损返回，不使用绘图下采样。规范2.2.1（1）。"""
    if limit is None:
        limit = settings()['algorithm']['resource']['maximum_page_size']
    if offset<0 or not 0<limit<=settings()['algorithm']['resource']['maximum_page_size']:
        raise ValueError('频点分页范围无效')
    from .frequency_view import frequency_page
    return frequency_page(store,run_id,grid_id,offset,limit)


@ROUTER.get('/runs/{run_id}/arrays')
def query_array(run_id: str, uri: str, checksum: str, store=Depends(current_store)):
    """只读当前run的已发布派生数组，SHA校验；大网格按显示步长返回，非评分重采样。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    run = store.run(run_id)
    if run['status'] not in ('succeeded','partial'):
        raise ValueError('尚无已发布数组')
    path = Path(uri).resolve()
    if not path.is_relative_to((store.data/'derived'/run_id).resolve()):
        raise ValueError('数组不属于当前计算版本')
    values = load_array({'uri':str(path),'sha256':checksum},store.data)
    maximum = settings()['algorithm']['resource']['plot_maximum_points']
    import numpy as np
    stride = max(1,int(np.ceil(values.size/maximum))) if values.ndim==1 else max(1,int(np.ceil(np.sqrt(values.size/maximum))))
    if run['config']['task_kind'] == 'field' and values.ndim == 2 and values.size <= settings()['algorithm']['resource']['full_resolution_field_maximum_cells']:
        stride = 1
    sampled = values[::stride] if values.ndim==1 else values[::stride,::stride]
    from ..common import clean
    return {'values':clean(sampled),'stride':stride,'shape':list(values.shape),'purpose':'display_only'}


@ROUTER.post('/runs/{run_id}/actions')
def run_action(run_id: str, body: RunAction, store=Depends(current_store)):
    """合法状态转移；部分成功重试生成新版本，不覆盖已发布结果。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    run = store.run(run_id)
    if run['task'] not in ('raw_compute','raw_calculation_export'):
        raise ValueError('不是计算任务')
    if body.action == 'retry':
        if run['status'] not in ('failed','partial','cancelled'):
            raise ValueError('只有失败/受限/取消任务可创建重试版本')
        return api_time(store.queue(run['task'],config=run['config'],parent_id=run_id))
    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        current_status = connection.execute('SELECT status FROM runs WHERE id=?', (run_id,)).fetchone()['status']
        if body.action == 'resume':
            if current_status not in ('paused', 'interrupted', 'failed'):
                raise ValueError('当前状态不能续跑')
            connection.execute('DELETE FROM workbench_controls WHERE run_id=?', (run_id,))
            connection.execute("UPDATE runs SET status='queued',error=NULL,message=?,updated=? WHERE id=?", ('等待从计算检查点续跑', utcnow(), run_id))
        else:
            allowed_statuses = ('queued', 'running', 'paused', 'interrupted', 'failed') if body.action == 'cancel' else ('queued', 'running')
            if current_status not in allowed_statuses:
                raise ValueError('当前状态不能暂停/取消')
            connection.execute('INSERT OR REPLACE INTO workbench_controls VALUES(?,?)', (run_id, body.action))
            if current_status != 'running':
                target_status = 'paused' if body.action == 'pause' else 'cancelled'
                connection.execute('UPDATE runs SET status=?,message=?,updated=? WHERE id=?', (target_status, '任务尚未执行，状态已保留', utcnow(), run_id))
    return api_time(store.run(run_id))


@ROUTER.get('/runs/{run_id}/evidence/{record_id}')
def query_evidence(run_id: str, record_id: str, store=Depends(current_store)):
    """从判决/事件/定位点追溯输入记录、源快照与配置；参数为当前版本实体ID。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from .evidence import evidence_chain
    return api_time(evidence_chain(store, run_id, record_id))


@ROUTER.get('/runs/{run_id}/field-support')
def query_field_support(run_id: str, slice_index: int, grid_i: int, grid_j: int, store=Depends(current_store)):
    """查询单格原值、支持观测和时偏；i向东、j向北，无支撑返回null。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from .evidence import field_support
    return api_time(field_support(store, run_id, slice_index, grid_i, grid_j))


@ROUTER.get('/runs/{run_id}/field-display')
def query_field_display(run_id: str, store=Depends(current_store)):
    """只读冻结场图色标/极值；整运行固定范围，不改变场强、模型或评分。"""
    from .field_display import field_display_profile
    return field_display_profile(store, run_id)


@ROUTER.post('/runs/{run_id}/identity-revisions', status_code=202)
def revise_identity(run_id: str, body: IdentityRevisionRequest, store=Depends(current_store)):
    """可选身份修订创建新轨迹版本；原观测与旧输出不改写，不是导入审核环节。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    parent = store.run(run_id)
    result = store.result(run_id)
    if parent['task'] != 'raw_compute' or parent['config']['task_kind'] != 'trajectory':
        raise ValueError('身份修订只接受已发布轨迹版本')
    identifiers = {fix['observation_id'] for fix in result['fixes']}
    if len(body.mappings) > parameters()['maximum_observations'] or not {mapping.observation_id for mapping in body.mappings} <= identifiers:
        raise ValueError('身份映射必须引用当前版本真实定位点且不超资源上限')
    mappings = {mapping.observation_id: mapping.source_id for mapping in body.mappings}
    if len(mappings) != len(body.mappings):
        raise ValueError('同一定位点只接受一个明确源编号')
    configuration = {**parent['config'], 'identity_overrides': {**parent['config'].get('identity_overrides', {}), **mappings},
                     'identity_revision': {'parent_run_id': run_id, 'reason': body.reason, 'created': utcnow()}}
    revised = store.queue('raw_compute', config=configuration, parent_id=run_id)
    store.update(run_id, stale=1)
    return api_time(revised)


@ROUTER.post('/exports',status_code=202)
def create_export(body: ExportRequest, store=Depends(current_store)):
    """创建真实后台导出，来源必须已发布；返回排队状态，不假定下载已生成。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    source = store.run(body.run_id)
    store.result(body.run_id)
    if source['task']!='raw_compute':
        raise ValueError('需要独立计算结果')
    return api_time(store.queue('raw_calculation_export',config={'parent_run_id':body.run_id,'task_kind':source['config']['task_kind']}))


@ROUTER.get('/exports/{run_id}/download')
def download_export(run_id: str, store=Depends(current_store)):
    """只下载已成功并通过SHA的实际ZIP；损坏拒绝。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    run = store.run(run_id)
    if run['task']!='raw_calculation_export' or run['status']!='succeeded':
        raise ValueError('导出尚未完成')
    result = store.result(run_id)
    path = Path(run['result_path'])/result['zip']
    if digest(path)!=result['sha256']:
        raise ValueError('ZIP校验失败')
    return FileResponse(path,filename='电磁态势计算结果-'+run_id+'.zip',media_type='application/zip')
