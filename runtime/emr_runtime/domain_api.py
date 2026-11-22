"""三大竞赛域的导航与数据关系；不代替各团队算法，不把接口预留宣称为计算实现。"""
from fastapi import APIRouter, HTTPException
from .common import ROOT, read_json


def domain_definition(domain_id: str) -> dict:
    """返回版本化目录归属和输入输出；仅允许三大已声明域，禁止路径拼接越界。"""
    if domain_id not in ('reconstruction', 'recognition', 'prediction'):
        raise HTTPException(404, '未知竞赛任务')
    return {'id': domain_id, **read_json(ROOT/domain_id/'domain.json')}


def mount_domains(app, store) -> None:
    """挂载三域真实接口；沿用同一SQLite和单worker，不启动新服务。"""
    router = APIRouter(prefix='/api/domains', tags=['竞赛任务结构'])

    @router.get('')
    def catalog():
        return {'domains': [domain_definition(name) for name in ('reconstruction','recognition','prediction')],
            'relationships': [
                {'from':'data','to':'reconstruction','data':'规范观测、接收位置、校准与质量'},
                {'from':'data','to':'recognition','data':'原始信号片段及时间、频率和幅值依据'},
                {'from':'reconstruction','to':'prediction','data':'对应子任务的冻结历史结果；三项独立'},
                {'from':'recognition','to':'reconstruction','data':'可选的源身份、信号类型和参数；不能仅凭同频确认同源'},
                {'from':'recognition','to':'prediction','data':'可选活动特征；不得注入截止时刻之后的信息'}],
            'rule_notes': ['附件1与官方模板尚未提供；自建特征库不等于官方特征库',
                '预测场强5格×5次与原文总分表述不一致，保留原始分项不自行缩放',
                '预测轨迹零分距离为300m；历史重建轨迹为200m，不能共用错阈值']}

    @router.get('/{domain_id}')
    def detail(domain_id: str):
        return domain_definition(domain_id)

    app.include_router(router)
    from emr.calculation.domain_routes import router as reconstruction_router
    from emr.recognition.api import router as recognition_router
    from emr.prediction.api import router as prediction_router
    app.include_router(reconstruction_router)
    app.include_router(recognition_router)
    app.include_router(prediction_router)
