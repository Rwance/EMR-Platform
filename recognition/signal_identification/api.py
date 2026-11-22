"""信号识别独立API。算法未接入时拒绝计算，不生成固定成功响应。"""
from fastapi import APIRouter, HTTPException
from emr.domain_api import domain_definition
from .contracts import TaskInput
router=APIRouter(prefix='/tasks/signal_identification')

@router.get('')
def contract():
    """返回本子任务的来源、输入、输出与实现状态。"""
    return next(task for task in domain_definition('recognition')['tasks'] if task['id']=='signal_identification')

@router.post('/runs')
def create_run(body: TaskInput):
    """当前缺实际计算实现；不给未运行算法创建成功版本。"""
    raise HTTPException(501,'该子任务计算实现尚未接入，请由对应模块负责人实现后启用')
