"""识别域路由组合；各团队在自己子目录开发，不集中改一个算法文件。"""
from fastapi import APIRouter
from .signal_identification.api import router as signal_router
from .parameter_measurement.api import router as parameter_router
from .feature_library.api import router as library_router
from .results import router as results_router
router=APIRouter(prefix='/api/recognition',tags=['识别分类与参数估计'])
for child in (signal_router,parameter_router,library_router,results_router):
    router.include_router(child)
