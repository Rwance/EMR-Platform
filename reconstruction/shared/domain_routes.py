"""重建域路由组合，各子任务拥有自己的API文件。"""
from fastapi import APIRouter
from emr.reconstruction.occupancy.api import router as occupancy_router
from emr.reconstruction.field.api import router as field_router
from emr.reconstruction.trajectory.api import router as trajectory_router
router=APIRouter(prefix='/api/reconstruction',tags=['电磁态势融合重建'])
for child in (occupancy_router,field_router,trajectory_router):
    router.include_router(child)
