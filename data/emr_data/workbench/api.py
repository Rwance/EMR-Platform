"""工作台API：输入目录、任务选择与记录窗口，输出索引、进度和来源清单。

不在HTTP线程做扫描或物理计算；只对受控derived URI提供小范围读取。对应实施依据架构节。

依据：docs/workbench_stage1.md 第2节。"""
from typing import Literal

import numpy as np
from fastapi import HTTPException, APIRouter, Depends, Request

from ..common import api_time, digest, inside, read_json
from ..raw_ingest import RawStore
from .catalog import catalog_file, initialize_catalog
from .adapters import TASK_EXTENSIONS
from .contracts import CatalogScanRequest, ParseRequest, StrictRequest, TaskKind, settings


class ActionRequest(StrictRequest):
    action: Literal['pause', 'resume', 'cancel']


ROUTER = APIRouter()


def current_store(request: Request):
    """取得当前应用的存储实例，不复用跨进程连接；对应实施依据第2节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    return request.app.state.store


def mount_workbench(app, store) -> None:
    """建立元数据表并注册路由，不执行扫描；对应实施依据第2节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    initialize_catalog(store)
    app.include_router(ROUTER)


@ROUTER.get('/api/workbench/config')
def get_workbench_configuration(store=Depends(current_store)):
    """返回版本化规则和资源限额，无质量概率；对应规则配置节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    return {'settings': settings(), 'roots': RawStore(store).roots(), 'stage': 'task_input_preparation',
            'task_extensions': TASK_EXTENSIONS, 'source_mode': 'in_place_read_only'}


@ROUTER.get('/api/workbench/catalog/summary')
def get_catalog_summary(store=Depends(current_store)):
    """目录计数及bytes汇总，不扫描原文件、不猜测任务能力；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    with store.connect() as connection:
        totals = dict(connection.execute('SELECT count(*) file_count,coalesce(sum(size_bytes),0) total_bytes FROM catalog_files').fetchone())
        totals['formats'] = [dict(row) for row in connection.execute('SELECT extension,count(*) file_count,sum(size_bytes) total_bytes FROM catalog_files GROUP BY extension ORDER BY file_count DESC')]
    return totals


@ROUTER.post('/api/workbench/catalog/scans', status_code=202)
def create_catalog_scan(body: CatalogScanRequest, store=Depends(current_store)):
    """排队只读目录扫描；路径须在已登记根下；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：body含已登记root_id与根内relative_path；store为应用存储。
    返回：目录扫描任务元数据；不复制文件或读取完整数组。"""
    selected = RawStore(store).source(body.root_id, body.relative_path)
    if not selected.is_dir():
        raise ValueError('请选择来源目录')
    with store.connect() as connection:
        active = connection.execute("SELECT id FROM runs WHERE task='raw_catalog' AND status IN ('queued','running') LIMIT 1").fetchone()
    if active:
        return api_time(store.run(active['id']))
    return api_time(store.queue('raw_catalog', config={**body.model_dump(), 'effective_settings': settings()}))


@ROUTER.get('/api/workbench/catalog/files')
def list_catalog_files(task_kind: TaskKind, search: str = '', extension: str = '', offset: int = 0, limit: int | None = None, store=Depends(current_store)):
    """按任务显式列候选文件；分页只返回元数据，mtime_ns保持字符串。
    
    依据：docs/workbench_stage1.md 第2节。"""
    resource = settings()['algorithm']['resource']
    page_size = min(limit or resource['result_page_size'], resource['maximum_page_size'])
    if offset < 0 or page_size <= 0:
        raise ValueError('分页参数非法')
    extensions = TASK_EXTENSIONS[task_kind]
    condition = 'extension IN (' + ','.join('?' for item in extensions) + ') AND relative_path LIKE ?'
    parameters = [*extensions, '%' + search.replace('\\', '/') + '%']
    if extension:
        condition += ' AND extension=?'
        parameters.append(extension)
    with store.connect() as connection:
        total = connection.execute('SELECT count(*) FROM catalog_files WHERE ' + condition, parameters).fetchone()[0]
        rows = [dict(row) for row in connection.execute('SELECT * FROM catalog_files WHERE ' + condition + ' ORDER BY relative_path LIMIT ? OFFSET ?', [*parameters, page_size, offset])]
    return api_time({'rows': rows, 'total': total, 'offset': offset, 'limit': page_size})


@ROUTER.post('/api/workbench/parses', status_code=202)
def create_input_parse(body: ParseRequest, store=Depends(current_store)):
    """排队指定任务文件窗口；单位为记录号，0起始，不隐式处理其他任务。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：body是ParseRequest，记录号从0起始，record_limit为每文件最多条数；store为应用存储。
    返回：queued任务元数据，不意味着观测合格或比赛评分通过。"""
    resource = settings()['algorithm']['resource']
    identifiers = list(dict.fromkeys(body.catalog_file_ids))
    record_limit = body.record_limit or resource['default_record_limit']
    if len(identifiers) > resource['maximum_selected_files'] or record_limit > resource['maximum_record_limit']:
        raise ValueError('所选文件数或窗口记录数超过配置限制，请分批原地读取')
    for identifier in identifiers:
        source = catalog_file(store, identifier)
        if source['extension'] not in TASK_EXTENSIONS[body.task_kind]:
            raise ValueError(f"{body.task_kind}不接受{source['extension']}输入")
    configuration = {**body.model_dump(mode='json'), 'catalog_file_ids': identifiers,
                     'record_limit': record_limit, 'effective_settings': settings()}
    return api_time(store.queue('raw_task_input', config=configuration))


@ROUTER.get('/api/workbench/runs')
def list_workbench_runs(task_kind: TaskKind | None = None, store=Depends(current_store)):
    """读取当前任务历史，目录扫描独立共享；不混用三个任务的输入列表。
    
    依据：docs/workbench_stage1.md 第2节。"""
    with store.connect() as connection:
        condition = "task IN ('raw_catalog','raw_task_input')"
        parameters = []
        if task_kind:
            condition += " AND (task='raw_catalog' OR json_extract(config,'$.task_kind')=?)"
            parameters.append(task_kind.value)
        identifiers = [row['id'] for row in connection.execute('SELECT id FROM runs WHERE ' + condition + ' ORDER BY created DESC LIMIT ?', [*parameters, settings()['algorithm']['resource']['result_page_size']])]
    return api_time([store.run(identifier) for identifier in identifiers])


@ROUTER.post('/api/workbench/runs/{run_id}/actions')
def change_workbench_run_state(run_id: str, body: ActionRequest, store=Depends(current_store)):
    """暂停/取消保留检查点；续跑同一配置，无新任务重复计数；对应恢复入口节。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：run_id为本工作台任务ID；body.action为pause/resume/cancel；store为应用存储。
    返回：真实任务状态与检查点可恢复信息，不修改原始文件。"""
    run = store.run(run_id)
    if run['task'] not in ('raw_catalog', 'raw_task_input'):
        raise ValueError('不是本工作台任务')
    if body.action == 'resume':
        if run['status'] not in ('paused', 'interrupted', 'failed', 'cancelled'):
            raise ValueError('当前状态不支持续跑；已完成结果应新建窗口')
        with store.connect() as connection:
            connection.execute('DELETE FROM workbench_controls WHERE run_id=?', (run_id,))
        store.update(run_id, status='queued', error=None, message='等待从检查点续跑')
    else:
        if run['status'] not in ('running', 'queued'):
            raise ValueError('当前状态不能暂停或取消')
        with store.connect() as connection:
            connection.execute('INSERT OR REPLACE INTO workbench_controls VALUES(?,?)', (run_id, body.action))
        if run['status'] == 'queued':
            store.update(run_id, status='paused' if body.action == 'pause' else 'cancelled', message='尚未开始，已保留任务')
    return api_time(store.run(run_id))


@ROUTER.get('/api/workbench/runs/{run_id}/files/{file_id}')
def get_input_manifest(run_id: str, file_id: str, store=Depends(current_store)):
    """返回已发布文件的记录和证据；校验manifest SHA，不返回全量数组。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：run_id为已发布任务ID；file_id为完整目录文件ID；store来自当前应用依赖。
    返回：已校验manifest及记录，quality使用common.Quality位集合，不代表概率。"""
    result = store.result(run_id)
    selected = next((item for item in result.get('files', []) if item['catalog_file_id'] == file_id), None)
    if selected is None:
        raise HTTPException(404, '本运行没有该文件的有效结果')
    path = inside(store.data, selected['manifest_uri'])
    if digest(path) != selected['manifest_sha256']:
        raise ValueError('派生清单校验失败，拒绝展示')
    return api_time(read_json(path))


@ROUTER.get('/api/workbench/runs/{run_id}/files/{file_id}/arrays/{record_index}/{array_name}')
def get_input_array(run_id: str, file_id: str, record_index: int, array_name: str, store=Depends(current_store)):
    """返回配置限定显示点数的真实数组；SHA失败拒绝，不用于评分重采样。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：run_id为运行ID；file_id为目录文件ID；record_index为0起始记录号；array_name为清单数组键。
    返回：有限显示点、步长与原点数，保留数组单位，不返回全量IQ，不用于评分重采样。"""
    file_manifest = get_input_manifest(run_id, file_id, store)
    observation = next((row for row in file_manifest['records'] if row['record_index'] == record_index), None)
    reference = (observation or {}).get('array_references', {}).get(array_name)
    if reference is None:
        raise HTTPException(404, '不存在该记录数组')
    result = store.result(run_id)
    selected = next(item for item in result['files'] if item['catalog_file_id'] == file_id)
    folder = inside(store.data, selected['manifest_uri']).parent
    path = inside(folder, reference['uri'])
    if digest(path) != reference['sha256']:
        raise ValueError('派生数组校验失败')
    values = np.load(path, mmap_mode='r', allow_pickle=False)
    stride = max(1, int(np.ceil(len(values) / settings()['algorithm']['resource']['plot_maximum_points'])))
    return {'values': values[::stride].tolist(), 'stride': stride, 'source_count': len(values), 'purpose': 'display_only'}

