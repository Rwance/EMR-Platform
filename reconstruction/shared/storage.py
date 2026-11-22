"""计算记录及可恢复片段事务；SQLite仅存标量元数据、URI和状态，无数组BLOB。

文件先原子落盘后提交片段索引与游标。依据stage2_plan第3节。
"""
import json
from pathlib import Path

import numpy as np

from ..common import api_time, config_hash, digest, inside, read_json
from ..workbench.runner import atomic_json
from .configuration import parameters


def initialize_storage(store) -> None:
    """建立计算索引；不删除历史实验，不扫描任何原始目录。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    with store.connect() as connection:
        connection.executescript('''
        CREATE TABLE IF NOT EXISTS calculation_imports(session_id TEXT PRIMARY KEY,task_kind TEXT,name TEXT);
        CREATE TABLE IF NOT EXISTS calculation_rows(run_id TEXT,record_id TEXT,record_kind TEXT,
          time_ns INTEGER,station_id TEXT,channel_id TEXT,payload TEXT,PRIMARY KEY(run_id,record_id));
        CREATE INDEX IF NOT EXISTS calculation_query ON calculation_rows(run_id,record_kind,station_id,channel_id,time_ns);
        CREATE TABLE IF NOT EXISTS calculation_frames(run_id TEXT,frame_id TEXT,PRIMARY KEY(run_id,frame_id));
        CREATE TABLE IF NOT EXISTS calculation_chunks(run_id TEXT,source_id TEXT,next_record INTEGER,
          manifest_uri TEXT,manifest_sha256 TEXT,PRIMARY KEY(run_id,source_id,next_record));
        ''')


def store_array(folder: Path, name: str, values: np.ndarray) -> dict:
    """数组原子保存.npy并返回完整SHA/维度，单位由调用方元数据指定。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    folder.mkdir(parents=True, exist_ok=True)
    key = config_hash(name)[:parameters()['artifact_key_characters']]
    target = folder / (key + '.npy')
    temporary = folder / (key + '.pending')
    with temporary.open('wb') as stream:
        np.save(stream, values, allow_pickle=False)
    temporary.replace(target)
    return {'uri': str(target), 'sha256': digest(target), 'shape': list(values.shape), 'dtype': str(values.dtype)}


def load_array(reference: dict, data_root: Path) -> np.ndarray:
    """校验派生.npy并内存映射；URI必须在运行目录内，禁止任意路径读取。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    path = inside(data_root, reference['uri'])
    if digest(path) != reference['sha256']:
        raise ValueError('计算数组校验失败：' + str(path))
    return np.load(path, mmap_mode='r', allow_pickle=False)


def record_rows(store, run_id: str, kind: str, station_id: str | None = None, channel_id: str | None = None):
    """按索引顺序流式取得标量记录；时间int64不经浮点转换，质量保留原位。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    condition, arguments = 'run_id=? AND record_kind=?', [run_id, kind]
    if station_id is not None:
        condition += ' AND station_id=?'
        arguments.append(station_id)
    if channel_id is not None:
        condition += ' AND channel_id=?'
        arguments.append(channel_id)
    with store.connect() as connection:
        for row in connection.execute('SELECT payload FROM calculation_rows WHERE ' + condition + ' ORDER BY time_ns,record_id', arguments):
            yield json.loads(row['payload'])


def insert_records(connection, run_id: str, records: list[dict]) -> None:
    """同一事务写标量实体；record_id幂等，不存PSD或网格数组。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    for record in records:
        identifier = record.get('record_id') or record.get('observation_id') or config_hash(record)
        connection.execute('INSERT OR IGNORE INTO calculation_rows VALUES(?,?,?,?,?,?,?)',
                           (run_id, identifier, record['record_kind'], int(record.get('time_ns', record.get('start_ns', 0))),
                            record.get('station_id'), record.get('channel_id'), json.dumps(api_time(record), ensure_ascii=False, allow_nan=False)))


def save_records(store, run_id: str, records: list[dict]) -> None:
    """原子保存可解释实体；不修改先前版本，不进行评分参考关联。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    with store.connect() as connection:
        insert_records(connection, run_id, records)


def source_cursor(store, run_id: str, source_id: str) -> int:
    """校验已提交片段及其数组后返回下一记录号；损坏不静默从头重算。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    with store.connect() as connection:
        rows = list(connection.execute('SELECT * FROM calculation_chunks WHERE run_id=? AND source_id=? ORDER BY next_record', (run_id, source_id)))
    for row in rows:
        path = inside(store.data, row['manifest_uri'])
        if digest(path) != row['manifest_sha256']:
            raise ValueError('恢复片段清单校验失败')
        for reference in read_json(path).get('arrays', []):
            load_array(reference, store.data)
    return rows[-1]['next_record'] if rows else 0


def commit_chunk(store, run_id: str, source_id: str, next_record: int, folder: Path,
                 records: list[dict], frame_ids: list[str], arrays: list[dict]) -> None:
    """文件→校验→SQLite原子提交记录与游标；崩溃窗口保留可验证片段。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    manifest = {'run_id': run_id, 'source_file_id': source_id, 'next_record': next_record,
                'arrays': arrays, 'records': records, 'frame_ids': frame_ids}
    manifest_path = folder / 'manifest.json'
    atomic_json(manifest_path, manifest)
    with store.connect() as connection:
        insert_records(connection, run_id, records)
        connection.executemany('INSERT OR IGNORE INTO calculation_frames VALUES(?,?)', [(run_id, frame_id) for frame_id in frame_ids])
        connection.execute('INSERT OR REPLACE INTO calculation_chunks VALUES(?,?,?,?,?)',
                           (run_id, source_id, next_record, str(manifest_path), digest(manifest_path)))
