"""数据库任务执行与可验证导出；输入文件快照，输出不可变结果版本和ZIP。

独立评分在重建完成后读取参考，不反馈算法。依据stage2_plan第3、4节。
"""
import json
from decimal import Decimal
import logging
from pathlib import Path
import time
import zipfile

import psutil

from ..common import BUILD_ID, Quality, api_time, config_hash, digest, inside, read_json, utcnow, write_json
from ..workbench.contracts import settings
from ..workbench.runner import WorkbenchStopped, atomic_json, check_run_control
from .configuration import parameters, rules, nanoseconds_per_second
from .inputs import is_reference, structured_document
from .storage import initialize_storage, record_rows, load_array
from .engine import ingest_source, compute_occupancy_result, compute_field_result, compute_trajectory_result
from .scoring import occupancy_score, field_score, trajectory_score, combined_occupancy_credit

LOGGER = logging.getLogger(__name__)
TASK_FUNCTIONS = {'occupancy':compute_occupancy_result,'field':compute_field_result,'trajectory':compute_trajectory_result}


def frequency_reference_score(result:dict,reference:dict,store)->dict:
    """逐个预先指定频点比较次数占用率，缺失保留N分母，不改变采样网格。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from .frequency_scoring import score_frequency_points
    return score_frequency_points(result,reference,lambda item:load_array(item,store.data))


def independent_score(store, run: dict, result: dict) -> dict:
    """参考仅本函数读取；返回评分或明确未验证状态，不编造基准数据。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if run['config']['task_kind'] == 'field' and result.get('engineering_estimate'):
        return {'score_status': 'engineering_estimate_unverified', 'official_score': None,
                'reason': '使用工程假设参数，现场精度未验证'}
    references = [source for source in run['config']['sources'] if is_reference(source,run['config']) and source['relative_path'].lower().endswith('.json')]
    if not references:
        return {'score_status':'unverified_no_reference','official_score':None,'reason':'没有本任务独立参考；RTK身份未确认不直接作为真值'}
    if len(references) != 1:
        raise ValueError('每次评分需唯一明确参考JSON，禁止自行挑选最有利参考')
    reference = structured_document(references[0])
    if reference.get('task_kind') != run['config']['task_kind'] or not isinstance(reference.get('records'),list):
        raise ValueError('参考task_kind或records结构不匹配')
    task_kind = run['config']['task_kind']
    if task_kind == 'occupancy':
        from .competition_reference import validate_occupancy_reference
        validate_occupancy_reference(run['config']['options'], reference)
        scored=occupancy_score([*result['summaries'],*result.get('source_statistics',[])],reference)
        scored['frequency_points']=frequency_reference_score(result,reference,store)
        scored['combined'] = combined_occupancy_credit(scored, scored['frequency_points'])
        return scored
    if reference.get('origin_lon_lat_alt') != result['origin_lon_lat_alt']:
        raise ValueError('参考和计算坐标原点不一致，不能用不同坐标直接评分')
    if task_kind == 'field':
        submission=result.get('competition_submission')
        if submission:
            from .competition_reference import validate_field_reference
            validate_field_reference(submission, reference)
        return field_score(result['slices'],reference,lambda item:load_array(item['array_references']['values'],store.data))
    return trajectory_score(result['points'],reference,run['config']['options'])


def process_sources(store, run: dict) -> list[dict]:
    """逐文件独立恢复，解析失败明确隔离；仅本次文件，不扫描共享目录。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from .background_discovery import excluded_background
    failures = []
    sources = run['config']['sources']
    for source_index, source in enumerate(sources):
        check_run_control(store,run['id'])
        if excluded_background(source['relative_path']) or source['id'] in run['config'].get('background_roles', {}):
            continue
        if is_reference(source,run['config']):
            continue
        try:
            ingest_source(store,run,source,source_index)
        except (ValueError,KeyError,OSError,TypeError) as error:
            LOGGER.warning('输入失败 run_id=%s path=%s reason=%s',run['id'],source['relative_path'],error)
            failures.append({'source_file_id':source['id'],'relative_path':source['relative_path'],'reason':f'{type(error).__name__}: {error}'})
    return failures


def publish_result(store, run: dict, result: dict, started: float) -> dict:
    """文件清单先发布，再提交SQLite成功态；质量受限不冒充比赛验收。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    check_run_control(store, run['id'])
    folder = store.data / 'runs' / run['id']
    folder.mkdir(exist_ok=True)
    result['metadata'] = {'run_id':run['id'],'task_kind':run['config'].get('task_kind'),'created':utcnow(),
                          'build_id':BUILD_ID,'config_hash':run['config_hash'],'configuration':run['config'],
                          'source_files':run['config'].get('sources',[]),'algorithm_version':'calculation-1.1-competition'}
    if run['config'].get('task_kind') == 'field':
        result['metadata']['algorithm_version'] = parameters()['field']['model_version']
        from .field_acceptance import audit_field_acceptance
        result['formal_acceptance'] = audit_field_acceptance(result, run['config'])
    if run['task'] == 'raw_compute' and run['config']['task_kind'] == 'occupancy':
        from .occupancy_scorecard import build_occupancy_scorecard
        result['occupancy_scorecard'] = build_occupancy_scorecard(result)
    memory = psutil.Process().memory_info()
    result['metrics'] = {'wall_s':time.perf_counter()-started,'final_rss_bytes':memory.rss,
                         'process_lifetime_peak_rss_bytes':getattr(memory,'peak_wset',None)}
    atomic_json(folder/'result.json',result)
    partial = bool(result.get('input_failures')) or bool(result.get('engineering_estimate')) or bool(int(result.get('quality',0)) & int(Quality.UNSUPPORTED))
    status = 'partial' if partial else 'succeeded'
    files = {path.name:digest(path) for path in folder.iterdir() if path.is_file() and path.name not in ('artifact_manifest.json','artifact_manifest.pending.json')}
    external={path.relative_to(store.data).as_posix():digest(path) for path in (store.data/'derived'/run['id']).rglob('*') if path.is_file() and '.pending' not in path.name}
    atomic_json(folder/'artifact_manifest.json',{'request_hash':run['config_hash'],'publish_status':status,'files':files,'external_files':external})
    store.update(run['id'],status=status,progress=100,result_path=str(folder),error=None,message='计算已发布；评分状态与覆盖率另列' if not partial else '受限结果已发布，请查看缺失条件')
    return result


def execute_calculation(store, run: dict) -> dict | None:
    """唯一worker内执行/续跑；暂停保留片段，异常明确失败，不返回固定成功。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    initialize_storage(store)
    started = time.perf_counter()
    try:
        if run['task'] == 'raw_calculation_export':
            return publish_result(store,run,export_calculation(store,run),started)
        if config_hash(run['config']['effective_settings'])!=config_hash(settings()):
            raise ValueError('配置与排队时快照不一致，请建立新版本，禁止隐式更换算法参数')
        if run['config'].get('source_adapter_configuration'):
            from ..workbench.harogic_wav import format_configuration
            if config_hash(run['config']['source_adapter_configuration']) != config_hash(format_configuration()):
                raise ValueError('接收设备适配配置与排队快照不一致，请创建新版本')
        from .background import prepare_backgrounds
        store.update(run['id'], message='解析实测背景与接收设置，构建可追溯噪声参考')
        run['_background_state'] = prepare_backgrounds(store, run)
        failures = process_sources(store,run)
        check_run_control(store,run['id'])
        store.update(run['id'],progress=parameters()['ingestion_progress_maximum'],message='规范观测已处理，正在计算统计/重建结果')
        result = TASK_FUNCTIONS[run['config']['task_kind']](store,run)
        result['background_reference'] = run['_background_state']
        failures.extend({'source_file_id': item['source_file_id'], 'relative_path': item['relative_path'], 'reason': item['reason']}
                        for item in run['_background_state']['files'] if item['status'] == 'rejected')
        result['input_failures'] = failures
        result['unsupported_inputs'] = list(record_rows(store,run['id'],'UnsupportedInput'))
        from .competition_result import attach_competition_result
        attach_competition_result(store,run,result)
        try:
            result['scoring'] = independent_score(store,run,result)
        except (ValueError,KeyError,TypeError,OSError) as error:
            result['scoring'] = {'score_status':'invalid_reference','reason':str(error),'official_score':None}
        if result.get('competition_validation'):
            status=result['scoring'].get('score_status')
            result['competition_validation']['accuracy_status'] = (
                'missing_reference' if status=='unverified_no_reference' else
                'invalid_reference' if status=='invalid_reference' else 'reference_comparison_available')
        return publish_result(store,run,result,started)
    except WorkbenchStopped as stopped:
        store.update(run['id'],status='paused' if str(stopped)=='pause' else 'cancelled',error=None,message='计算检查点已保留')
    except Exception as error:
        LOGGER.exception('计算失败 run_id=%s',run['id'])
        store.update(run['id'],status='failed',error=f'{type(error).__name__}: {error}',message='未发布成功结果，检查点保留')
    return None


def export_calculation(store, run: dict) -> dict:
    """逐文件打包派生结果和JSONL证据，不包含原始IQ；ZIP成员逐个SHA复核。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    parent_id = run['config']['parent_run_id']
    parent = store.run(parent_id)
    result = store.result(parent_id)
    if parent['task'] != 'raw_compute':
        raise ValueError('只能导出已发布的独立计算任务')
    verify_published(store,parent)
    folder = store.data / 'runs' / run['id']
    folder.mkdir(exist_ok=True)
    target = folder/'result.zip'
    temporary = folder/'result.pending.zip'
    members = {}
    with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        add_export_file(archive,Path(parent['result_path'])/'result.json','result.json',members)
        from .applicability import field_applicability
        from .occupancy_scope import build_observation_scope, window_occupancy_bounds
        if parent['config']['task_kind'] == 'field':
            applicability = [{'slice_id': selected['slice_id'], **field_applicability(result, selected)} for selected in result.get('slices', [])]
        else:
            applicability = {'observation_scope': build_observation_scope(result, parent['config']),
                             'channel_bounds': [{**row, **window_occupancy_bounds(row)} for row in result.get('summaries', [])]}
        applicability_path = folder / 'applicability.json'
        atomic_json(applicability_path, applicability)
        add_export_file(archive, applicability_path, 'applicability.json', members)
        for path in (store.data/'derived'/parent_id).rglob('*'):
            check_run_control(store,run['id'])
            if path.is_file() and '.pending' not in path.name:
                add_export_file(archive,path,'derived/'+path.relative_to(store.data/'derived'/parent_id).as_posix(),members)
        record_kinds = {
            'occupancy': ('OccupancyDecision','OccupancySummary','SignalEvent','SourceChannelAssignment','SourceAssociationConflict'),
            'field': ('ReceiverFieldObservation','CalibratedFieldObservation','FieldSlice'),
            'trajectory': (),
        }
        for kind in record_kinds[parent['config']['task_kind']]:
            path = folder/(kind+'.jsonl')
            with path.open('w',encoding='utf-8') as stream:
                for record in record_rows(store,parent_id,kind):
                    stream.write(json.dumps(api_time(record),ensure_ascii=False,allow_nan=False)+'\n')
            add_export_file(archive,path,'records/'+path.name,members)
        from .competition_export import write_competition_exports, write_frequency_export
        submission_files=write_competition_exports(store,parent,result,folder)
        frequency_file=write_frequency_export(store,parent,result,folder)
        if frequency_file:submission_files.append(frequency_file)
        for path in submission_files:
            add_export_file(archive,path,'submission/'+path.name,members)
        archive.writestr('manifest.json',json.dumps({'parent_run_id':parent_id,'files':members},ensure_ascii=False))
    verify_export(temporary)
    verify_published(store,parent)
    temporary.replace(target)
    return {'parent_run_id':parent_id,'zip':'result.zip','bytes':target.stat().st_size,'sha256':digest(target),'roundtrip_verified':True,'quality':0}


def add_export_file(archive, path: Path, member: str, members: dict) -> None:
    """ZIP路径为正斜杠，记录完整SHA；不添加原始数据文件。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if path.suffix=='.jsonl':
        import hashlib
        hasher=hashlib.sha256()
        with path.open(encoding='utf-8') as source,archive.open(member,'w') as destination:
            for line in source:
                payload=(json.dumps(portable_export(json.loads(line)),ensure_ascii=False,allow_nan=False)+'\n').encode('utf-8')
                destination.write(payload)
                hasher.update(payload)
        members[member]=hasher.hexdigest()
    elif path.suffix=='.json':
        import hashlib
        text=path.read_text(encoding='utf-8')
        payload=json.dumps(portable_export(json.loads(text)),ensure_ascii=False,allow_nan=False).encode('utf-8')
        archive.writestr(member,payload)
        members[member]=hashlib.sha256(payload).hexdigest()
    else:
        archive.write(path,member)
        members[member] = digest(path)


def verify_published(store,run:dict)->None:
    """校验成功版本文件及外部派生数组；不重新包装损坏结果为正确导出。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    folder=Path(run['result_path'])
    manifest=read_json(folder/'artifact_manifest.json')
    if manifest['request_hash']!=run['config_hash']:
        raise ValueError('已发布版本请求哈希不符')
    for name,checksum in manifest['files'].items():
        if digest(inside(folder,name))!=checksum:
            raise ValueError('已发布结果文件已损坏：'+name)
    for name,checksum in manifest.get('external_files',{}).items():
        if digest(inside(store.data,name))!=checksum:
            raise ValueError('已发布派生数组已损坏：'+name)


def portable_export(value):
    """只转换派生数组URI为ZIP内相对路径，原始来源路径保留为证据，不改变旧结果。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if isinstance(value,list):
        return [portable_export(item) for item in value]
    if not isinstance(value,dict):
        return value
    result={name:portable_export(item) for name,item in value.items()}
    if isinstance(result.get('uri'),str):
        normalized=result['uri'].replace('\\','/')
        marker='/derived/'
        if marker in normalized:
            pieces=normalized.split(marker,1)[1].split('/',1)
            if len(pieces)==2:
                result['uri']='derived/'+pieces[1]
    return result


def verify_export(path: Path) -> None:
    """独立流式回读每个ZIP成员，与清单比SHA；损坏显式失败，不发布下载。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    import hashlib
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != {*manifest['files'], 'manifest.json'}:
            raise ValueError('ZIP存在重复或未登记成员')
        for name, checksum in manifest['files'].items():
            if '\\' in name or '..' in Path(name).parts or name.startswith('/') or ':' in name:
                raise ValueError('ZIP清单路径非法')
            hasher = hashlib.sha256()
            with archive.open(name) as stream:
                for block in iter(lambda:stream.read(parameters()['upload_chunk_bytes']),b''):
                    hasher.update(block)
            if hasher.hexdigest() != checksum:
                raise ValueError('导出成员校验失败：'+name)
