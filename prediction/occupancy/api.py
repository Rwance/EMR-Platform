"""occupancy预测独立路由；历史检查仅消费对应重建结果，模型未接入不产生预测。"""
from fastapi import APIRouter, Request
from emr.prediction.shared import HistorySelection, contract, validate_history, create_run
router=APIRouter(prefix='/tasks/occupancy')

@router.get('')
def task_contract():
    return contract('occupancy')

@router.post('/validate-input')
def check_input(body: HistorySelection, request: Request):
    return validate_history('occupancy',body,request)

@router.post('/runs')
def submit(body: HistorySelection, request: Request):
    return create_run('occupancy',body,request)
