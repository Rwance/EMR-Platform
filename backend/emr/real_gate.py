"""Task prerequisites based on observations, never administrative approval."""
from .common import Quality

def check_real_task(obs,task,cfg=None):
    kind={'occupancy':'spectrum','field':'field','trajectory':'locations'}[task]
    rows=obs.rows(kind)
    if task=='trajectory' and not rows:rows=obs.rows('bearings')
    if not rows:raise ValueError('所选范围没有该任务所需观测')
    bad=int(Quality.MISSING|Quality.INVALID|Quality.TIME_UNCERTAIN|Quality.UNSUPPORTED)
    if not any(not int(r.get('quality',0))&bad for r in rows):raise ValueError('观测均缺测、无效或时间/格式定义不足；请查看逐文件原因')
    if task=='occupancy' and not obs.path('noise.npy').exists():raise ValueError('缺少明确噪声参考或估计数组，请通过自动分析生成')
    if task=='field':
        usable=[r for r in rows if obs.calibrations.get(r.get('calibration_id'),{}).get('verified')]
        if not usable:raise ValueError('缺少逐测量校准引用，接收电平不能作为场强')
    if task=='trajectory' and not obs.public.get('bounds_m'):raise ValueError('缺少明确的二维坐标及空间范围')
