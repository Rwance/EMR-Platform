"""预测域路由组合，三项独立接入，不要求其他子任务完成。"""
from fastapi import APIRouter
from .occupancy.api import router as occupancy_router
from .field.api import router as field_router
from .trajectory.api import router as trajectory_router
from .results import router as result_router
router=APIRouter(prefix='/api/prediction',tags=['短时电磁态势预测'])
for child in (occupancy_router,field_router,trajectory_router,result_router):
    router.include_router(child)
