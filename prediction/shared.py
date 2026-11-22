"""预测域独立历史输入校验；未接入模型时拒绝计算，不将重建图复制成未来结果。"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from decimal import Decimal, ROUND_CEILING
from emr.domain_api import domain_definition
from emr.workbench.contracts import settings
from pathlib import Path
import json



class HistorySelection(BaseModel):
    """历史版本与UTC截止纳秒；统一未来1～5分钟，不接受未来数据进入历史输入。"""
    model_config=ConfigDict(extra='forbid')
    parent_run_id: str
    cutoff_ns: str | None = Field(default=None,pattern=r'^-?[0-9]+$')
    model: str | None = None


def field_available_time_ns(selected: dict) -> int:
    """网格可用时刻须不早于其最后输入观测；准静态窗不能把后续观测泄漏到预测截止前。"""
    offsets=[offset for group in selected.get('support_time_offsets_s',[]) for offset in group]
    if not offsets:
        if selected.get('support_window_end_ns') is None:
            raise ValueError('历史场图缺少输入时效，不能核验数据截止条件')
        return max(int(selected['time_ns']),int(selected['support_window_end_ns']))
    seconds_to_ns=settings()['algorithm']['native']['seconds_to_nanoseconds']
    latest_offset_ns=int((Decimal(str(max(0,*offsets)))*seconds_to_ns).to_integral_value(rounding=ROUND_CEILING))
    return int(selected['time_ns'])+latest_offset_ns


def contract(task_id: str):
    task=next((row for row in domain_definition('prediction')['tasks'] if row['id']==task_id),None)
    if task is None:
        raise HTTPException(404,'未知预测子任务')
    return task


def validate_history(task_id: str, body: HistorySelection, request: Request):
    """仅验证对应历史结果；返回缺口与截止时刻，不承诺模型精度或生成预测值。"""
    contract(task_id)
    store=request.app.state.store
    run=store.run(body.parent_run_id)
    if run['task']!='raw_compute' or run['config'].get('task_kind')!=task_id:
        raise HTTPException(422,'只能选择本子任务对应的第一阶段计算版本')
    if run['status'] not in ('succeeded','partial'):
        raise HTTPException(422,'历史版本尚未发布')
    result=store.result(run['id'])
    reasons=[]
    if task_id=='field':
        samples=[row for row in result.get('slices',[]) if row.get('supported_fraction',0)>0]
        epochs=[field_available_time_ns(row) for row in samples]
        if not epochs:reasons.append('缺少包含有效数值和掩码的历史场强网格')
    elif task_id=='occupancy':
        samples=[row for row in result.get('summaries',[]) if row.get('valid_s',0)>0]
        with store.connect() as connection:
            rows=connection.execute("""SELECT DISTINCT json_extract(payload,'$.end_ns') AS observed_end
                FROM calculation_rows WHERE run_id=? AND record_kind='OccupancyDecision'
                AND json_extract(payload,'$.state') IN ('OCCUPIED','IDLE')""",(run['id'],)).fetchall()
        epochs=[int(row['observed_end']) for row in rows if row['observed_end'] is not None]
        if not samples:reasons.append('缺少有效历史占用统计；未观测不能作为零占用')
    else:
        samples=result.get('points',[])
        epochs=[int(row['time_ns']) for row in samples if row.get('time_ns') is not None]
        if not epochs:reasons.append('缺少带真实时间与坐标的历史轨迹点')
    cutoff=int(body.cutoff_ns) if body.cutoff_ns is not None else max(epochs,default=None)
    if cutoff is not None and epochs and cutoff>max(epochs):reasons.append('截止时刻超过历史数据范围')
    retained=[epoch for epoch in epochs if cutoff is not None and epoch<=cutoff]
    if not retained:reasons.append('截止时刻前没有可用历史结果')
    definition=domain_definition('prediction')
    nanoseconds_per_second=settings()['algorithm']['native']['seconds_to_nanoseconds']
    return {'parent_run_id':run['id'],'task_id':task_id,'history_available':not reasons,
        'cutoff_ns':str(cutoff) if cutoff is not None else None,
        'prediction_times_ns':[str(cutoff+minute*definition['seconds_per_minute']*nanoseconds_per_second) for minute in definition['horizons_minutes']] if cutoff is not None else [],
        'input_count':len(retained),'reasons':reasons,'compute_available':not reasons,
        'notice':'可选择透明基线；输入可用不代表未来精度已验证'}


def create_run(task_id: str, body: HistorySelection, request: Request):
    contract(task_id)
    checked = validate_history(task_id,body,request)
    if checked['reasons']:
        raise HTTPException(422,'；'.join(checked['reasons']))
    configuration = json.loads(Path(__file__).with_name('config.json').read_text())
    if body.model != configuration[task_id+'_model']:
        raise HTTPException(422,'请明确选择本项基线模型；不能自动采用保持或外推')
    return request.app.state.store.queue('prediction',config={
        'task_kind':task_id,'parent_run_id':body.parent_run_id,'cutoff_ns':checked['cutoff_ns'],
        'model':body.model,'configuration':configuration},parent_id=body.parent_run_id)
