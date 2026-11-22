"""外部识别结果的不可变接入、分页和追溯；不运行XCiT/RF，不用SQL标签代替预测。

输入为recognition-results-v1 JSON；输出原ID、数据集/版本命名空间及校验和。
字段约定见docs/stage_ui_contract.md。原始IQ不复制，数组不入SQLite。
"""
import json
import shutil
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from emr.common import uid, utcnow, digest, write_json, read_json, inside

router = APIRouter(prefix='/results')


class EventResult(BaseModel):
    """保留源字段；时间用十进制UTC纳秒串，频率Hz，空值不以其他物理量补齐。"""
    model_config = ConfigDict(extra='allow', allow_inf_nan=False)
    event_id: str = Field(min_length=1)
    iq_file: str
    start_ns: str = Field(pattern=r'^-?[0-9]+$')
    end_ns: str = Field(pattern=r'^-?[0-9]+$')
    measured_center_frequency_hz: float | None = Field(default=None, gt=0)
    receiver_center_frequency_hz: float | None = Field(default=None, gt=0)
    sql_reference_center_frequency_hz: float | None = Field(default=None, gt=0)
    bandwidth_3db_hz: float | None = Field(default=None, ge=0)
    bandwidth_99_percent_hz: float | None = Field(default=None, ge=0)
    detection_bandwidth_hz: float | None = Field(default=None, ge=0)
    amplitude_value: float | None = None
    amplitude_unit: str | None = None
    absolute_amplitude_calibration_state: str | None = None
    modulation: str | None = None
    modulation_confidence: float | None = Field(default=None, ge=0, le=1)
    signal_type: str | None = None
    signal_type_confidence: float | None = Field(default=None, ge=0, le=1)
    classification_state: str = 'not_inferred'
    boundary_state: str | None = None
    modulation_model: dict | None = None
    signal_type_model: dict | None = None

    @model_validator(mode='after')
    def validate_provenance(self):
        """不将声明模型来源当作本平台执行证明，但拒绝缺来源或用SQL冒名的分类。"""
        if int(self.end_ns) <= int(self.start_ns):
            raise ValueError('事件必须满足start_ns < end_ns')
        has_prediction = any(label not in (None,'not_inferred') for label in (self.modulation,self.signal_type))
        if has_prediction and self.classification_state == 'not_inferred':
            raise ValueError('已有模型类别或unknown时不能标not_inferred，请提供实际分类状态')
        if self.amplitude_value is not None and not self.amplitude_unit:
            raise ValueError('幅值必须声明实际单位；不自动把ADC/dBFS解释为dBm')
        if self.amplitude_unit in ('dBm','dBμV','V') and self.absolute_amplitude_calibration_state != 'calibrated':
            raise ValueError('绝对接收幅值单位必须有已标定状态，并在详情提供校准依据')
        if self.amplitude_unit in ('dBm','dBμV','V') and not (self.model_extra or {}).get('calibration_provenance'):
            raise ValueError('绝对幅值缺少calibration_provenance，不能仅声明已标定')
        spectrum = (self.model_extra or {}).get('spectrum')
        if spectrum is not None:
            import math
            frequencies, values = spectrum.get('frequency_hz',[]), spectrum.get('psd',[])
            if not spectrum.get('unit') or len(frequencies)!=len(values) or len(frequencies)<2:
                raise ValueError('真实谱需要单位和等长frequency_hz/psd数组，至少两个频点')
            if not all(isinstance(value,(int,float)) and math.isfinite(value) for value in frequencies):
                raise ValueError('谱频率必须为有限数值')
            if any(right<=left for left,right in zip(frequencies,frequencies[1:])):
                raise ValueError('谱频率必须严格递增')
            if not all(value is None or isinstance(value,(int,float)) and math.isfinite(value) for value in values):
                raise ValueError('谱值必须有限或null，不接受NaN/Infinity')
        for label, confidence, model, expected in (
            (self.modulation, self.modulation_confidence, self.modulation_model, 'xcit'),
            (self.signal_type, self.signal_type_confidence, self.signal_type_model, 'random_forest'),
        ):
            if label not in (None, 'not_inferred'):
                if not model or model.get('family', '').lower() != expected or not model.get('version'):
                    raise ValueError(f'分类必须声明实际{expected}输出来源和版本；SQL参考不是IQ预测')
            elif confidence is not None:
                raise ValueError('未推理/缺失类别不能附分类置信度')
        return self


class ResultBundle(BaseModel):
    """独立实验结果包；SQL参考、候选和真值与IQ预测分表保存。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    schema_version: str = 'recognition-results-v1'
    dataset_id: str = Field(min_length=1)
    experiment_version: str = Field(min_length=1)
    events: list[EventResult] = Field(default_factory=list)
    references: list[dict] = Field(default_factory=list)
    candidates: list[dict] = Field(default_factory=list)
    evaluation: dict | None = None

    @model_validator(mode='after')
    def validate_identity(self):
        if self.schema_version != 'recognition-results-v1':
            raise ValueError('不支持的识别结果协议版本')
        identifiers = [event.event_id for event in self.events]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError('同一实验版本event_id重复')
        if any(candidate.get('event_id') not in identifiers for candidate in self.candidates):
            raise ValueError('候选记录必须引用本版本实际event_id')
        return self


def initialize(store):
    """只登记结果索引；源结果文件为不可变JSON，不写入大数组。"""
    with store.connect() as connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS recognition_results(
            id TEXT PRIMARY KEY,dataset_id TEXT,experiment_version TEXT,created TEXT,
            source_name TEXT,source_sha256 TEXT,path TEXT,
            UNIQUE(dataset_id,experiment_version))''')


def load_bundle(store, identifier: str):
    """只读取受控目录内已登记结果，校验后保留原始字段和来源。"""
    initialize(store)
    with store.connect() as connection:
        row = connection.execute('SELECT * FROM recognition_results WHERE id=?', (identifier,)).fetchone()
    if row is None:
        raise KeyError('识别结果版本不存在')
    metadata = dict(row)
    folder = inside(store.data, metadata['path'])
    if digest(folder/'source.json') != metadata['source_sha256']:
        raise ValueError('识别源结果校验失败')
    bundle = json.loads((folder/'result.json').read_text(encoding='utf-8'))
    if digest(folder/'result.json') != (folder/'result.sha256').read_text():
        raise ValueError('规范识别结果校验失败')
    for event in bundle['events']:
        event['event_key'] = json.dumps([bundle['dataset_id'],bundle['experiment_version'],event['event_id']],ensure_ascii=False)
        event['experiment_version'] = bundle['experiment_version']
        event['source_result_file'] = metadata['source_name']
    return metadata, bundle


@router.get('')
def versions(request: Request):
    initialize(request.app.state.store)
    with request.app.state.store.connect() as connection:
        return [dict(row) for row in connection.execute('SELECT * FROM recognition_results ORDER BY created DESC')]


@router.post('/import', status_code=201)
async def import_result(request: Request, file: UploadFile = File(...)):
    """上传外部真实结果JSON；按配置限流，失败不登记，重传同文件返回原版本。"""
    store = request.app.state.store
    initialize(store)
    identifier = uid('recognition-')
    temporary = store.data/'tmp'/identifier
    temporary.mkdir()
    try:
        configuration = read_json(Path(__file__).with_name('ui_contract.json'))
        maximum_bytes = configuration['maximum_result_import_bytes']
        size = 0
        with (temporary/'source.json').open('wb') as stream:
            while block := await file.read(configuration['import_read_block_bytes']):
                size += len(block)
                if size > maximum_bytes:
                    raise HTTPException(413,'结果包超出上限；请按实验版本分包，IQ不要放入结果JSON')
                stream.write(block)
        bundle = ResultBundle.model_validate(read_json(temporary/'source.json'))
        checksum = digest(temporary/'source.json')
        with store.connect() as connection:
            old = connection.execute('SELECT id,source_sha256 FROM recognition_results WHERE dataset_id=? AND experiment_version=?', (bundle.dataset_id,bundle.experiment_version)).fetchone()
        if old:
            if old['source_sha256'] != checksum:
                raise HTTPException(409,'同一实验版本已有不同内容，请使用新版本号')
            return {'id':old['id'],'reused':True}
        write_json(temporary/'result.json',bundle.model_dump(mode='json'))
        (temporary/'result.sha256').write_text(digest(temporary/'result.json'))
        final = store.data/'recognition'/identifier
        final.parent.mkdir(exist_ok=True)
        temporary.replace(final)
        with store.connect() as connection:
            connection.execute('INSERT INTO recognition_results VALUES(?,?,?,?,?,?,?)', (identifier,bundle.dataset_id,bundle.experiment_version,utcnow(),file.filename,checksum,str(final)))
        return {'id':identifier,'reused':False}
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


@router.get('/schema')
def result_schema():
    """可下载的实际导入契约，不生成示例监测数据。"""
    return ResultBundle.model_json_schema()


@router.get('/{identifier}')
def detail(identifier: str, request: Request):
    metadata, bundle = load_bundle(request.app.state.store,identifier)
    evaluation = bundle.get('evaluation') or {}
    truth_checksum = evaluation.get('truth_source_sha256','')
    denominator = evaluation.get('denominator')
    independent = (evaluation.get('independent_truth') is True and isinstance(truth_checksum,str)
                   and len(truth_checksum)==64 and all(character in '0123456789abcdefABCDEF' for character in truth_checksum)
                   and truth_checksum != metadata['source_sha256']
                   and isinstance(denominator,int) and not isinstance(denominator,bool) and denominator>0
                   and bool(evaluation.get('label_origin')) and 'sql_match' not in str(evaluation.get('label_origin')).lower()
                   and all(evaluation.get(key) for key in ('dataset_id','sample_scope','label_level','version','denominator_definition'))
                   and isinstance(evaluation.get('accuracy'),(int,float)) and 0<=evaluation['accuracy']<=1)
    return {**metadata,'event_count':len(bundle['events']),'references':bundle['references'],
            'candidates':bundle['candidates'],'evaluation':evaluation if independent else {
                'accuracy':None,'reason':'暂无独立身份真值，准确率不可计算',
                'denominator':len(bundle['events']),'provenance_status':'not_independently_verified'}}


@router.get('/{identifier}/events')
def events(identifier: str, request: Request, offset: int = 0, limit: int = 200):
    """按版本分页；不将前200条当成全部。UI保留总数与加载状态。"""
    _, bundle = load_bundle(request.app.state.store,identifier)
    if offset < 0 or not 1 <= limit <= 1000:
        raise HTTPException(422,'分页范围无效')
    return {'items':bundle['events'][offset:offset+limit],'total':len(bundle['events'])}


@router.get('/{identifier}/download')
def download(identifier: str, request: Request):
    metadata, _ = load_bundle(request.app.state.store,identifier)
    return FileResponse(Path(metadata['path'])/'source.json',filename=metadata['source_name'],media_type='application/json')
