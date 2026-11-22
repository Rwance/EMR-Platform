"""共享原地文件目录：输入允许根下目录，输出可筛选的版本化元数据索引。

只探测文件头，不解析业务、不复制原件；对应实施依据第架构节。

依据：docs/workbench_stage1.md 第2节。"""
import json
import os
from pathlib import Path
from typing import Any, Callable

from ..common import utcnow
from .contracts import CatalogFileStatus, settings
from .reader import read_window, source_identifier, window_evidence

def initialize_catalog(store: Any) -> None:
    """建立独立元数据表及检查点；不迁移、不删除历史实验；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    with store.connect() as connection:
        connection.executescript('''
        CREATE TABLE IF NOT EXISTS catalog_files(
          catalog_file_id TEXT PRIMARY KEY,root_id TEXT,relative_path TEXT,absolute_path TEXT,
          extension TEXT,size_bytes INTEGER,mtime_ns INTEGER,header_sha256 TEXT,
          format_probe TEXT,catalog_file_status TEXT,revision INTEGER,updated TEXT);
        CREATE INDEX IF NOT EXISTS catalog_extension ON catalog_files(extension,root_id);
        CREATE TABLE IF NOT EXISTS workbench_checkpoints(
          run_id TEXT,checkpoint_key TEXT,payload TEXT,PRIMARY KEY(run_id,checkpoint_key));
        CREATE TABLE IF NOT EXISTS workbench_controls(run_id TEXT PRIMARY KEY,action TEXT);
        ''')


def checkpoint(store: Any, run_id: str, key: str, payload: dict | None = None) -> dict | None:
    """原子保存/读取JSON元数据检查点；无数组，无单位转换；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    with store.connect() as connection:
        if payload is not None:
            connection.execute('INSERT OR REPLACE INTO workbench_checkpoints VALUES(?,?,?)',
                               (run_id, key, json.dumps(payload, ensure_ascii=False)))
        row = connection.execute('SELECT payload FROM workbench_checkpoints WHERE run_id=? AND checkpoint_key=?',
                                 (run_id, key)).fetchone()
    return json.loads(row['payload']) if row else None


def catalog_file(store: Any, identifier: str) -> dict[str, Any]:
    """按索引键取得单个原始文件，不读内容；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    with store.connect() as connection:
        row = connection.execute('SELECT * FROM catalog_files WHERE catalog_file_id=?', (identifier,)).fetchone()
    if row is None:
        raise KeyError('未登记原始文件：' + identifier)
    return dict(row)


def describe_file(root_id: str, root: Path, path: Path, previous: dict | None) -> tuple | None:
    """检查stat并准备待写行；读文件时不持有写事务；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    status = path.stat()
    identifier = source_identifier(path)
    if previous and previous['size_bytes'] == status.st_size and previous['mtime_ns'] == status.st_mtime_ns and previous['catalog_file_status'] != CatalogFileStatus.MISSING:
        return None
    length = min(status.st_size, settings()['algorithm']['resource']['probe_bytes'])
    payload = read_window(path, 0, length)
    signature = window_evidence(path, 0, payload)['window_sha256']
    file_status = CatalogFileStatus.CHANGED if previous else CatalogFileStatus.DISCOVERED
    revision = previous['revision'] + 1 if previous else 1
    format_probe = probe_format(path.suffix.lower(), payload)
    return (identifier, root_id, path.relative_to(root).as_posix(), str(path),
            path.suffix.lower(), status.st_size, status.st_mtime_ns, signature,
            format_probe, file_status, revision, utcnow())


def probe_format(extension: str, payload: bytes) -> str:
    """显式区分签名匹配与仅扩展名候选，不将探测当完整解析；对应规范3.2.2。
    
    依据：docs/workbench_stage1.md 第2节。"""
    signatures = {'.wav': b'RIFF', '.xlsx': b'PK', '.shr': bytes.fromhex('10aa'), '.dp': bytes.fromhex('acab0000')}
    if extension in signatures:
        return 'header_signature_matches' if payload.startswith(signatures[extension]) else 'header_signature_mismatch'
    if extension == '.xml':
        return 'xml_header_candidate' if payload.lstrip().startswith(b'<') else 'invalid_or_empty_xml_header'
    return 'extension_only_unverified_layout'


def register_files(store: Any, root_id: str, root: Path, paths: list[Path]) -> int:
    """按配置批量提交索引，避免五万文件逐次提交；不持有长写事务做I/O。
    
    依据：docs/workbench_stage1.md 第2节。"""
    identifiers = [source_identifier(path) for path in paths]
    if not identifiers:
        return 0
    with store.connect() as connection:
        previous = {row['catalog_file_id']: dict(row) for row in connection.execute(
            'SELECT * FROM catalog_files WHERE catalog_file_id IN (' + ','.join('?' for identifier in identifiers) + ')', identifiers)}
    pending = [describe_file(root_id, root, path, previous.get(identifier)) for identifier, path in zip(identifiers, paths)]
    pending = [row for row in pending if row is not None]
    with store.connect() as connection:
        connection.executemany('INSERT OR REPLACE INTO catalog_files VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', pending)
    return len(pending)


def register_file(store: Any, root_id: str, root: Path, path: Path) -> bool:
    """登记单个原始文件；返回是否更新，无物理质量推断；对应架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    return bool(register_files(store, root_id, root, [path]))


def scan_directory(store: Any, run: dict, root: Path, selected: Path,
                   check_control: Callable, report_progress: Callable) -> dict:
    """可恢复DFS扫描；检查点按目录提交，重复访问幂等；不读取大数组。
    
    依据：docs/workbench_stage1.md 第2节。"""
    state = checkpoint(store, run['id'], 'scan') or {'pending': [str(selected)], 'visited_files': 0, 'errors': []}
    while state['pending']:
        check_control()
        directory = Path(state['pending'][-1])
        if not directory.resolve().is_relative_to(root):
            raise ValueError('目录越界：' + str(directory))
        child_directories = []
        pending_files = []
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                path = Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    child_directories.append(str(path))
                    continue
                try:
                    pending_files.append(path)
                    state['visited_files'] += 1
                except OSError as error:
                    state['errors'].append({'path': str(path), 'reason': str(error)})
                if state['visited_files'] % settings()['algorithm']['resource']['checkpoint_file_count'] == 0:
                    check_control()
                    register_files(store, run['config']['root_id'], root, pending_files)
                    pending_files.clear()
                    checkpoint(store, run['id'], 'scan', state)
                    report_progress(0, f"已登记检查{state['visited_files']}个文件，尚未扫描完成")
        register_files(store, run['config']['root_id'], root, pending_files)
        state['pending'].pop()
        state['pending'].extend(child_directories)
        checkpoint(store, run['id'], 'scan', state)
    return {'files_visited_including_resume_revisits': state['visited_files'], 'data_quality': state['errors'],
            'source_root': str(root), 'selected_directory': str(selected), 'raw_copy_bytes': 0,
            'scope': 'metadata_catalog_only', 'checksum_scope': 'file_header_not_entire_file'}
