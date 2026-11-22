"""任务内文件快照与规范记录读取；输出真实观测及来源，不读取评分参考。

任意文件由独立导入会话选择，不依赖共享目录。依据stage2_plan第1节、规范3.2.2。
"""
import csv
import hashlib
import json
import numpy as np
from itertools import islice
from pathlib import Path, PurePosixPath

from ..common import Quality, config_hash, digest, read_json, to_ns
from ..raw_ingest import RawStore
from ..workbench.binary_readers import location_records, bearing_records, spectrum_sweeps
from ..workbench.iq_reader import iq_spectrum_frames, iq_metadata
from ..workbench.reader import read_window
from ..workbench.contracts import settings
from .configuration import parameters
from .schema_adapter import adapt_spectrum_schema

OBSERVATION_NAMES = {'field': 'FieldObservation', 'locations': 'LocationFix', 'bearings': 'BearingObservation', 'spectrum': 'SpectrumFrame', 'poses':'StationPose','event_sources':'EventSourceAssociation','source_assignments':'SourceChannelAssignment','field_source_priors':'FieldSourcePrior'}


def import_files(store, session_id: str) -> list[dict]:
    """冻结用户所选文件的路径、mtime_ns与头SHA；不扫描其他目录，不复制原件。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    raw_store = RawStore(store)
    raw_store.session(session_id)
    with store.connect() as connection:
        sources = [dict(row) for row in connection.execute('SELECT * FROM raw_asset WHERE session_id=? ORDER BY relative_path', (session_id,))]
    if not sources:
        raise ValueError('请先选择并完成文件导入')
    for source in sources:
        if source['state'] not in ('ready', 'registered'):
            raise ValueError('文件未完成上传封存：' + source['relative_path'])
        path = Path(source['path'])
        metadata = path.stat()
        if metadata.st_size != source['size'] or metadata.st_mtime_ns != source['mtime']:
            raise ValueError('原件发生变化，请建立新的导入版本：' + source['relative_path'])
        count = min(source['size'], settings()['algorithm']['resource']['probe_bytes'])
        source['header_sha256'] = hashlib.sha256(read_window(path, 0, count)).hexdigest()
    return sources


def validate_file(source: dict) -> Path:
    """校验锁定来源；头摘要仅保护头范围，实际记录另有字节SHA。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    path = Path(source['path'])
    metadata = path.stat()
    if metadata.st_size != source['size'] or metadata.st_mtime_ns != source['mtime']:
        raise ValueError('运行来源已变化：' + source['relative_path'])
    count = min(source['size'], settings()['algorithm']['resource']['probe_bytes'])
    if hashlib.sha256(read_window(path, 0, count)).hexdigest() != source['header_sha256']:
        raise ValueError('运行来源头摘要不符：' + source['relative_path'])
    return path


def structured_document(source: dict):
    """有界JSON读取，单位由规范字段指定；超限须转为流式CSV，不静默截取。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    path = validate_file(source)
    if source['size'] > parameters()['structured_file_maximum_bytes']:
        raise ValueError('JSON超过有界读取预算，请使用CSV/分批输入：' + source['relative_path'])
    return read_json(path)


def is_reference(source: dict, configuration: dict) -> bool:
    """隔离显式参考文件及RTK；参考不进入重建，依据stage2_plan第1、4节。"""
    name = PurePosixPath(source['relative_path']).name.lower()
    return source['id'] in configuration.get('reference_file_ids', []) or 'reference' in name or 'rtk' in name


def named_records(source: dict):
    """读取明确命名的JSON/CSV规范观测；输出字典，保留原单位和质量位。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    path = validate_file(source)
    stem = PurePosixPath(source['relative_path']).stem.lower()
    if path.suffix.lower() == '.json' or source['relative_path'].lower().endswith('.json'):
        document = structured_document(source)
        if isinstance(document, list):
            records, kind = document, OBSERVATION_NAMES.get(stem)
        else:
            records = document.get('records', [document] if any(name in document for name in ('time_ns', 'start', 'start_ns')) else [])
            kind = document.get('record_kind', OBSERVATION_NAMES.get(stem))
        for row_number, record in enumerate(records):
            yield normalize_record(record, kind, source, row_number)
    else:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for row_number, record in enumerate(csv.DictReader(stream)):
                yield normalize_record(record, OBSERVATION_NAMES.get(stem), source, row_number)


def normalize_record(record: dict, kind: str | None, source: dict, row_number: int) -> dict:
    """转为规范标量类型；UTC时间必须有时区或整数ns，不猜本地时区。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    original_sha256 = config_hash(record)
    record = dict(record)
    for name in ('psd', 'noise_psd', 'valid_mask', 'frequency_edges_hz', 'freq_edges_hz', 'psd_linear_per_hz', 'noise_linear_per_hz', 'input_arrays', 'position_covariance_m2', 'noise_reference_evidence', 'coordinate_origin_lon_lat_alt', 'position_m'):
        if isinstance(record.get(name), str) and record[name]:
            record[name] = json.loads(record[name], parse_constant=reject_json_constant)
    record = adapt_spectrum_schema(record, kind)
    normalized = {**record, 'record_kind': record.get('record_kind') or kind,
                  'source_file_id': source['id'], 'source_row': row_number,
                  'observation_id': record.get('observation_id') or record.get('id') or config_hash([source['id'], row_number])}
    if normalized['record_kind'] == 'StationPose' and record.get('pose_id'):
        normalized['observation_id'] = record['pose_id']
    for name in ('frequency_edges_hz', 'psd_linear_per_hz', 'noise_linear_per_hz', 'input_arrays', 'position_covariance_m2', 'noise_reference_evidence'):
        if isinstance(normalized.get(name), str) and normalized[name]:
            normalized[name] = json.loads(normalized[name], parse_constant=reject_json_constant)
    integer_fields = ('time_ns', 'end_ns', 'start_ns', 'valid_start_ns', 'valid_end_ns')
    numeric_fields = ('x_m', 'y_m', 'z_m', 'longitude_deg', 'latitude_deg', 'altitude_m', 'height_m', 'frequency_hz',
                      'raw_altitude_m', 'antenna_altitude_m', 'ground_altitude_m', 'antenna_height_agl_m', 'antenna_offset_up_m', 'geoid_undulation_m',
                      'bandwidth_hz', 'frequency_low_hz', 'frequency_high_hz', 'value', 'azimuth_deg', 'heading_deg', 'angle_error_std_deg',
                      'measurement_standard_uncertainty_db', 'position_uncertainty_m', 'reference_field_dbv_per_m', 'path_loss_exponent')
    for name in integer_fields:
        if normalized.get(name) not in (None, ''):
            normalized[name] = str(to_ns(normalized[name]))
    for name in numeric_fields:
        if normalized.get(name) not in (None, ''):
            normalized[name] = float(normalized[name])
    for name in ('station_id','source_id'):
        if normalized.get(name) is not None:
            normalized[name]=str(normalized[name])
    normalized['quality'] = int(record.get('quality') or 0)
    normalized['normalized_record_sha256'] = original_sha256
    if not normalized['record_kind']:
        normalized.update(record_kind='UnsupportedInput', quality=normalized['quality'] | int(Quality.UNSUPPORTED),
                          reason='CSV/JSON缺少record_kind或约定文件名，不能猜测字段含义')
    for name in integer_fields:
        if normalized.get(name) not in (None, '') and not np.iinfo(np.int64).min <= int(normalized[name]) <= np.iinfo(np.int64).max:
            raise ValueError('时间超出UTC int64纳秒范围：' + name)
    return normalized


def reject_json_constant(value: str):
    """CSV单元格中的JSON同样禁止NaN/Infinity，避免静默污染判决分母。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    raise ValueError('JSON数组不允许非有限常量：' + value)


def calibration_records(sources: list[dict], configuration: dict) -> dict:
    """仅读取显式校准文件；返回带来源的设备提供参数，不宣称现场标定已验证。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    calibrations = {}
    for source in sources:
        if is_reference(source, configuration) or 'calibration' not in source['relative_path'].lower():
            continue
        document = structured_document(source)
        if isinstance(document, dict) and document.get('template_only'):
            raise ValueError('校准文件仍是空模板，请填写真实参数和来源')
        records = document if isinstance(document, list) else document.get('records', [])
        for record in records:
            identifier = record.get('calibration_id') or record.get('id')
            if not identifier:
                raise ValueError('校准记录缺calibration_id')
            if identifier in calibrations:
                raise ValueError('校准ID重复：' + str(identifier))
            calibrations[identifier] = {**record, 'calibration_id': identifier, 'source_file_id': source['id'], 'source_sha256': digest(validate_file(source))}
    return calibrations


def source_record_range(source: dict, sources: list[dict], configuration: dict) -> tuple[int,int]:
    """IQ按采样率与UTC窗口直接定位原始帧，跳过窗外字节；其他格式保持流式过滤。"""
    first=configuration.get('start_record',0)
    count=configuration.get('record_limit') or parameters()['maximum_observations']+1
    relative=PurePosixPath(source['relative_path'])
    if relative.suffix.lower() == '.wav' and configuration['task_kind'] == 'field':
        from ..workbench.harogic_wav import wav_metadata
        metadata = wav_metadata(validate_file(source))['vendor_profile']
        frames = settings()['algorithm']['iq']['window_samples']
        total = (metadata['StreamSamples'] + frames - 1) // frames
        return first, max(0, min(count, total - first))
    if relative.suffix.lower()!='.iq':
        return first,count
    companions=[item for item in sources if PurePosixPath(item['relative_path']).with_suffix('').as_posix().casefold()==relative.with_suffix('').as_posix().casefold() and item['relative_path'].lower().endswith('.xml')]
    if len(companions)!=1:raise ValueError('IQ需唯一同名XML')
    metadata,_=iq_metadata(validate_file(source),validate_file(companions[0]))
    frames=settings()['algorithm']['iq']['window_samples']
    total=(int(metadata['SampleCount'])+frames-1)//frames
    options=configuration['options'];epoch_ns=int(metadata['EpochNanos'])
    scale=frames*settings()['algorithm']['native']['seconds_to_nanoseconds']
    rate=int(float(metadata['SampleRate']))
    if options.get('start_ns') is not None:
        first=max(first,(int(options['start_ns'])-epoch_ns)*rate//scale,0)
    last=total
    if options.get('end_ns') is not None:
        delta=(int(options['end_ns'])-epoch_ns)*rate
        last=min(last,-(-delta//scale))
    return first,max(0,min(count,last-first))


def source_observations(source: dict, sources: list[dict], configuration: dict, start_record: int, record_limit: int):
    """按用户选择读取观测窗口，复用原生读取器；返回质量位，不生成替代观测。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if is_reference(source, configuration) or PurePosixPath(source['relative_path']).name.lower() == 'task_definition.json':
        return
    path = validate_file(source)
    relative = PurePosixPath(source['relative_path'])
    extension = relative.suffix.lower()
    if extension == '.iq':
        matches = [item for item in sources if PurePosixPath(item['relative_path']).with_suffix('').as_posix().casefold() == relative.with_suffix('').as_posix().casefold() and item['relative_path'].lower().endswith('.xml')]
        if len(matches) != 1:
            raise ValueError('IQ需本次导入中同路径同名唯一XML：' + str(relative))
        observations = iq_spectrum_frames(path, start_record, record_limit, validate_file(matches[0]))
    elif extension == '.wav' and configuration['task_kind'] == 'field':
        from ..workbench.harogic_field import field_spectrum_frames
        observations = field_spectrum_frames(path, start_record, record_limit)
    elif extension == '.locdetaildata':
        observations = location_records(path, start_record, record_limit)
    elif extension == '.dp':
        observations = bearing_records(path, start_record, record_limit)
    elif extension == '.shr':
        observations = spectrum_sweeps(path, start_record, record_limit)
    elif extension in ('.csv', '.json') and 'calibration' not in relative.name.lower():
        observations = islice(named_records(source), start_record, start_record + record_limit)
    else:
        if extension not in ('.xml', '.json','.npy'):
            yield {'record_index':start_record,'record_kind':'UnsupportedInput','observation_id':config_hash([source['id'],'unsupported']),
                   'source_file_id':source['id'],'quality':int(Quality.UNSUPPORTED),'reason':'缺少当前任务所需格式/字段依据，未作为有效观测：'+str(relative)}
        return
    for observation in observations:
        attach_input_arrays(observation, relative, sources, configuration)
        observation.setdefault('record_index', observation.get('source_row', 0))
        observation.setdefault('observation_id', config_hash([source['id'], observation['record_index']]))
        observation['source_file_id'] = source['id']
        if observation['record_kind']=='SourceChannelAssignment':
            from .source_occupancy import validate_assignments
            validate_assignments([observation])
        yield observation


def attach_input_arrays(observation: dict, relative: PurePosixPath, sources: list[dict], configuration: dict) -> None:
    """仅映射本次所选规范数组；单帧一维且有界，评分参考不可作为算法数组。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    for name, reference in observation.get('input_arrays', {}).items():
        if name not in ('frequency_edges_hz', 'psd_linear_per_hz', 'noise_linear_per_hz'):
            raise ValueError('不支持的规范频谱数组键：' + name)
        relative_file = (relative.parent / PurePosixPath(reference['file'])).as_posix()
        array_source = next((item for item in sources if item['relative_path'] == relative_file), None)
        if array_source is None or is_reference(array_source, configuration):
            raise ValueError('数组未明确导入或属于评分参考，禁止读取：' + relative_file)
        values = np.load(validate_file(array_source), mmap_mode='r', allow_pickle=False)
        selected = values[reference['row_index']] if reference.get('row_index') is not None else values
        if selected.ndim != 1 or selected.nbytes > settings()['algorithm']['resource']['single_read_max_bytes']:
            raise ValueError('单帧数组维度/资源预算不合规')
        observation[name] = selected
        observation.setdefault('input_array_evidence', {})[name] = {
            'source_file_id': array_source['id'], 'row_index': reference.get('row_index'),
            'shape': list(selected.shape), 'dtype': str(selected.dtype),
            'selected_values_sha256': hashlib.sha256(selected.tobytes()).hexdigest()}
