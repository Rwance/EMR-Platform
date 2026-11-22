"""trajectory预测独立路由；历史检查仅消费对应重建结果，模型未接入不产生预测。"""
from fastapi import APIRouter, Request
from emr.prediction.shared import HistorySelection, contract, validate_history, create_run
router=APIRouter(prefix='/tasks/trajectory')

@router.get('')
def task_contract():
    return contract('trajectory')

@router.post('/validate-input')
def check_input(body: HistorySelection, request: Request):
    return validate_history('trajectory',body,request)

@router.post('/runs')
def submit(body: HistorySelection, request: Request):
    return create_run('trajectory',body,request)
