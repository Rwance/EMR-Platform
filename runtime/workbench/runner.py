"""单工作进程中的目录扫描/任务输入构建；输出检查点和原子发布清单。

不复制原件，不调用旧整批物化链路，不执行比赛重建。对应实施依据架构与恢复入口节。

依据：docs/workbench_stage1.md 第6节。"""
import logging
import os
import time
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from struct import error as BinaryLayoutError

import numpy as np
import psutil

from ..common import BUILD_ID, api_time, config_hash, digest, read_json, utcnow, write_json
from ..raw_ingest import RawStore
from .adapters import task_records
from .catalog import catalog_file, initialize_catalog, scan_directory
from .contracts import settings
from .reader import validate_source

LOGGER = logging.getLogger(__name__)


class WorkbenchStopped(Exception):
    """用户暂停或取消，保留逐文件检查点，不发布整批成功结果。"""


def check_run_control(store: Any, run_id: str) -> None:
    """检查暂停/取消及RSS bytes预算；抛上下文异常，质量不伪装为概率。
    
    依据：docs/workbench_stage1.md 第6节。"""
    with store.connect() as connection:
        control = connection.execute('SELECT action FROM workbench_controls WHERE run_id=?', (run_id,)).fetchone()
    if control:
        raise WorkbenchStopped(control['action'])
    maximum = settings()['algorithm']['resource']['maximum_worker_rss_bytes']
    if psutil.Process().memory_info().rss > maximum:
        raise MemoryError(f'工作进程RSS超过配置限制 run_id={run_id} limit_bytes={maximum}')


def atomic_json(path: Path, payload: dict) -> None:
    """先写同目录临时文件再替换，只用于派生目录；对应恢复入口节。
    
    依据：docs/workbench_stage1.md 第6节。"""
    temporary = path.with_suffix('.pending.json')
    write_json(temporary, api_time(payload))
    os.replace(temporary, path)


def save_record(folder: Path, observation: dict) -> dict:
    """数组仅落derived/*.npy；清单保留质量/单位及SHA，不放SQLite BLOB。
    
    依据：docs/workbench_stage1.md 第6节。"""
    arrays = observation.pop('arrays', {})
    array_references = {}
    for name, array in arrays.items():
        filename = f"record_{observation['record_index']}_{name}.npy"
        target = folder / filename
        temporary = folder / (filename + '.pending')
        with temporary.open('wb') as stream:
            np.save(stream, array, allow_pickle=False)
        os.replace(temporary, target)
        array_references[name] = {'uri': filename, 'sha256': digest(target), 'shape': list(array.shape), 'dtype': str(array.dtype)}
    if array_references:
        observation['array_references'] = array_references
    return observation


def derived_file_folder(store: Any, run: dict, file_id: str) -> Path:
    """按不可变输入列表序号建短目录，避免Windows长路径；身份仍用完整索引键。
    
    依据：docs/workbench_stage1.md 第6节。"""
    position = run['config']['catalog_file_ids'].index(file_id)
    return store.data / 'derived' / run['id'] / f'input_{position}'


def parse_one_file(store: Any, run: dict, source: dict) -> dict:
    """恢复指定文件记录窗口；逐条校验来源，保存显式下一记录号，不全量解析。
    
    依据：docs/workbench_stage1.md 第6节。
    
    参数：store为当前元数据存储；run为锁定窗口配置的任务；source为目录索引元数据。
    返回：完成当前有限窗口的manifest，记录质量来自解析器，数组仅以URI引用。"""
    configuration = run['config']
    folder = derived_file_folder(store, run, source['catalog_file_id'])
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / 'manifest.json'
    existing = read_json(manifest_path) if manifest_path.exists() else None
    path = validate_source(source)
    if existing and existing.get('complete'):
        verify_manifest(folder, existing)
        return existing
    manifest = existing or {'catalog_file_id': source['catalog_file_id'], 'relative_path': source['relative_path'],
                            'source_size_bytes': source['size_bytes'], 'source_mtime_ns': str(source['mtime_ns']),
                            'source_header_sha256': source['header_sha256'], 'task_kind': configuration['task_kind'],
                            'start_record': configuration['start_record'], 'records': [], 'complete': False}
    if existing:
        verify_manifest(folder, existing)
    next_record = manifest['records'][-1]['record_index'] + 1 if manifest['records'] else configuration['start_record']
    remaining = configuration['record_limit'] - len(manifest['records'])
    for observation in task_records(path, configuration['task_kind'], next_record, remaining):
        check_run_control(store, run['id'])
        manifest['records'].append(save_record(folder, observation))
        manifest['next_record'] = observation['record_index'] + 1
        atomic_json(manifest_path, manifest)
    validate_source(source)
    manifest.update(complete=True, created=utcnow(), scope='selected_record_window_only',
                    parser_version='workbench-readers-1.1', configuration_hash=config_hash(configuration))
    manifest.setdefault('next_record', configuration['start_record'])
    atomic_json(manifest_path, manifest)
    return manifest


def verify_manifest(folder: Path, manifest: dict) -> None:
    """校验已提交片段数组，损坏则拒绝复用；对应恢复入口节。
    
    依据：docs/workbench_stage1.md 第6节。"""
    for observation in manifest['records']:
        for reference in observation.get('array_references', {}).values():
            target = (folder / reference['uri']).resolve()
            if not target.is_relative_to(folder.resolve()) or digest(target) != reference['sha256']:
                raise ValueError('已提交派生数组校验失败：' + str(target))


def parse_selected_files(store: Any, run: dict, report_progress: Any) -> dict:
    """各文件独立解析，失败不影响其他所选文件；返回元数据清单和质量原因。
    
    依据：docs/workbench_stage1.md 第6节。"""
    files = []
    issues = []
    record_kind_counts = {}
    identifiers = run['config']['catalog_file_ids']
    for file_index, identifier in enumerate(identifiers):
        check_run_control(store, run['id'])
        source = catalog_file(store, identifier)
        report_progress(int(file_index * 100 / len(identifiers)), '原地读取：' + source['relative_path'])
        try:
            manifest = parse_one_file(store, run, source)
            for observation in manifest['records']:
                kind = observation['record_kind']
                record_kind_counts[kind] = record_kind_counts.get(kind, 0) + 1
            folder = derived_file_folder(store, run, identifier)
            files.append({'catalog_file_id': identifier, 'relative_path': source['relative_path'],
                          'manifest_uri': (folder / 'manifest.json').relative_to(store.data).as_posix(),
                          'manifest_sha256': digest(folder / 'manifest.json'),
                          'record_count': len(manifest['records']), 'next_record': manifest['next_record']})
        except (ValueError, OSError, KeyError, IndexError, OverflowError, ParseError, BadZipFile, BinaryLayoutError) as error:
            LOGGER.warning('任务文件失败 run_id=%s path=%s reason=%s', run['id'], source['relative_path'], error)
            issues.append({'catalog_file_id': identifier, 'relative_path': source['relative_path'],
                           'reason': f'{type(error).__name__}: {error}'})
    return {'task_kind': run['config']['task_kind'], 'files': files, 'data_quality': issues,
            'record_kind_counts': record_kind_counts,
            'raw_copy_bytes': 0, 'materialization_scope': 'bounded_selected_windows',
            'algorithm_status': 'input_preparation_only_not_competition_validation'}


def execute_workbench(store: Any, run: dict) -> dict | None:
    """复用单工作进程执行新任务；状态只在清单发布后提交；对应恢复入口节。
    
    依据：docs/workbench_stage1.md 第6节。
    
    参数：store为当前运行存储；run为SQLite队列中已锁定配置的任务。
    返回：发布后的结果元数据；暂停/失败返回None且保存明确状态及原因，不返回固定成功。"""
    initialize_catalog(store)
    started = time.perf_counter()
    try:
        if config_hash(run['config']['effective_settings']) != config_hash(settings()):
            raise ValueError('配置在排队后改变，请使用新配置建立新任务，禁止隐式混用')
        report = lambda progress, message: store.update(run['id'], progress=progress, message=message)
        if run['task'] == 'raw_catalog':
            raw = RawStore(store)
            root = raw.source(run['config']['root_id'], '')
            selected = raw.source(run['config']['root_id'], run['config']['relative_path'])
            result = scan_directory(store, run, root, selected, lambda: check_run_control(store, run['id']), report)
        else:
            result = parse_selected_files(store, run, report)
        result['metadata'] = {'run_id': run['id'], 'created': utcnow(), 'build_id': BUILD_ID,
                              'configuration': run['config'], 'task': run['task']}
        memory = psutil.Process().memory_info()
        result['metrics'] = {'wall_s': time.perf_counter() - started, 'final_rss_bytes': memory.rss,
                             'process_lifetime_peak_rss_bytes': getattr(memory, 'peak_wset', None),
                             'memory_scope': 'process_lifetime_peak_not_isolated_task_peak'}
        return publish_run(store, run, result)
    except WorkbenchStopped as stopped:
        state = 'paused' if str(stopped) == 'pause' else 'cancelled'
        store.update(run['id'], status=state, message='检查点已保留', error=None)
        return None
    except Exception as error:
        LOGGER.exception('工作台任务失败 run_id=%s', run['id'])
        store.update(run['id'], status='failed', error=f'{type(error).__name__}: {error}', message='失败，未发布成功结果')
        return None


def publish_run(store: Any, run: dict, result: dict) -> dict:
    """原子发布版本结果并更新SQLite；文件失败/质量受限都不伪装比赛成功。
    
    依据：docs/workbench_stage1.md 第6节。"""
    folder = store.data / 'runs' / run['id']
    folder.mkdir(exist_ok=True)
    status = 'partial' if result['data_quality'] else 'succeeded'
    atomic_json(folder / 'result.json', result)
    atomic_json(folder / 'artifact_manifest.json', {'request_hash': run['config_hash'], 'publish_status': status,
                                                 'files': {'result.json': digest(folder / 'result.json')}})
    store.update(run['id'], status=status, progress=100, result_path=str(folder),
                 message='目录索引已完成' if run['task'] == 'raw_catalog' else '所选窗口解析完成；物理能力以质量说明为准', error=None)
    return result
