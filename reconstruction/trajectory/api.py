"""trajectory重建独立路由，复用真实计算、单worker和证据版本，不复制算法。"""
from fastapi import APIRouter, Request, HTTPException
from emr.domain_api import domain_definition
from emr.calculation.api import CalculationRequest, create_calculation
router=APIRouter(prefix='/tasks/trajectory')

@router.get('')
def contract():
    return next(row for row in domain_definition('reconstruction')['tasks'] if row['id']=='trajectory')

@router.post('/runs',status_code=202)
def create_run(body: dict, request: Request):
    """路由锁定本任务，保持历史参数和任务表语义；返回真实排队运行ID。"""
    if body.get('task_kind','trajectory')!='trajectory':
        raise HTTPException(422,'路由与任务类型冲突')
    return create_calculation(CalculationRequest.model_validate({**body,'task_kind':'trajectory'}),request.app.state.store)
