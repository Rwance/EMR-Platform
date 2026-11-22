"""三任务独立输入策略：按任务读取真实文件，输出任务记录与未满足条件。

共享读取原语，不让catalog替任务做选择；不生成占用评分、场强图或身份真值。对应实施依据任务与原始来源节。

依据：docs/workbench_stage1.md 第3节。"""
from pathlib import Path
from typing import Iterator

from ..common import Quality
from .binary_readers import bearing_records, location_records, spectrum_sweeps
from .iq_reader import iq_metadata, iq_spectrum_frames, text_iq_header, wav_container
from .reader import read_window, window_evidence
from .table_reader import csv_rows, sql_schema_preview, xlsx_rows
from .contracts import settings

TASK_EXTENSIONS = {
    'occupancy': ('.iq', '.xml', '.shr', '.wav', '.txt'),
    'field': ('.shr', '.dp', '.locdetaildata', '.xlsx', '.csv', '.wav'),
    'trajectory': ('.dp', '.locdetaildata', '.trackdata', '.csv', '.xlsx', '.sql'),
}


def task_records(path: Path, task_kind: str, start_record: int, record_limit: int) -> Iterator[dict]:
    """按记录窗口返回独立任务输入；质量沿用Quality，缺标定只返回原接收量。
    
    依据：docs/workbench_stage1.md 第3节。"""
    extension = path.suffix.lower()
    if extension not in TASK_EXTENSIONS[task_kind]:
        raise ValueError(f'{task_kind}任务不接收{extension}文件：{path}')
    if extension == '.iq':
        yield from iq_spectrum_frames(path, start_record, record_limit)
    elif extension == '.wav' and task_kind == 'field':
        from .harogic_field import field_spectrum_frames
        yield from field_spectrum_frames(path, start_record, record_limit)
    elif extension == '.shr':
        for observation in spectrum_sweeps(path, start_record, record_limit):
            observation['record_kind'] = 'ReceivedSpectrumObservation' if task_kind == 'field' else 'SpectrumSweep'
            yield observation
    elif extension == '.locdetaildata':
        for observation in location_records(path, start_record, record_limit):
            if task_kind == 'field':
                observation['record_kind'] = 'ReceiverLevelBundle'
                observation['quality'] |= int(Quality.UNCALIBRATED)
                observation['limitations'].append('各接收机电平dBμV缺AF/L/G，不生成FieldObservation')
            yield observation
    elif extension == '.dp':
        for observation in bearing_records(path, start_record, record_limit):
            if task_kind == 'field':
                observation['record_kind'] = 'ReceivedLevelObservation'
            yield observation
    elif extension == '.csv':
        yield from csv_rows(path, start_record, record_limit)
    elif extension == '.xlsx':
        yield from xlsx_rows(path, start_record, record_limit)
    elif start_record == 0:
        yield single_record(path)


def single_record(path: Path) -> dict:
    """读取容器/资料头；未知TrackData返回受限证据，不猜坐标或高程。
    
    依据：docs/workbench_stage1.md 第3节。"""
    extension = path.suffix.lower()
    if extension == '.wav':
        return wav_container(path)
    if extension == '.txt':
        return text_iq_header(path)
    if extension == '.sql':
        return sql_schema_preview(path)
    if extension == '.xml':
        fields, evidence = iq_metadata(path.with_suffix('.iq'))
        return {'record_index': 0, 'record_kind': 'AcquisitionMetadata', 'raw_fields': fields,
                'evidence': evidence, 'quality': int(Quality.UNCALIBRATED), 'total_records': 1,
                'limitations': ['仅采集元数据，不是频谱帧']}
    payload = read_window(path, 0, min(path.stat().st_size, settings()['algorithm']['resource']['unknown_header_bytes']))
    return {'record_index': 0, 'record_kind': 'UnknownTrackContainer', 'quality': int(Quality.UNSUPPORTED),
            'header_hex': payload.hex(), 'evidence': window_evidence(path, 0, payload), 'total_records': 1,
            'limitations': ['随附协议未定义TrackData布局；保持原件，不把猜测字段当作航迹']}
