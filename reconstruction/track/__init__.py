"""辐射源运动轨迹重建——移动目标（无人机 42/43/52/54）专用子包。

与 trajectory 子任务的关系：
  - trajectory 负责"测向定位 + 门控指派 + 条件滤波 + 航迹分段"的通用链路，
    输入是已定位的 LocationFix / BearingObservation。
  - track 负责"移动目标身份判定 + 分段重建 + 缺失段匀速补点"，
    输入是源4 TrackData 轨迹结果（实测破解 96 字节头 + 68 字节记录的二进制布局）。

身份判定依据（用户逐条确认，2026-11-29 定稿）：
  - 43 号（封闭矩形）：段内 ≥90% 点落在轴对齐矩形内，再拟合封闭四边形。
  - 42 号（直角折线）：段内 ≥90% 点落在 42 斜矩形内，且形状三分类判为 R（直角）。
  - 54 号（S 形曲线）：段内 ≥90% 点落在 42 斜矩形内，且形状三分类判为 S（曲线）。
  - 52 号（飞跑道）：既不在 43 也不在 42，质心 x > -200，空间长度 > 50m，
    且段内 ≥90% 点落在两框并集之外；时间重叠段去重只留较长者。

重要限制（与工程规范一致）：
  - 频点（templateID）与 srcid 均不能作为辐射源身份标签（被多机分时复用/混机），
    身份仅靠运动学与空间区域判定。
  - 数据源4 的 TrackData 是设备端已生成的轨迹结果，此处仅做身份判定与补点，
    不重新做测向交会。
  - 输出为重建轨迹（观测点 + 匀速补点），补点仅用于展示缺失时段的匀速运动，
    不作预测、不冒充测量。

子模块：
  - coords       经纬度 <-> 局部 ENU 平面坐标（参数化原点）
  - trackdata    TrackData 二进制解析 + 轮次定义 + 参数化数据根目录
  - locdata      LocDetailData 二进制解析（测向交会定位结果，含 centerFreqHz）
  - segmentation 切段（速度/时间/空间硬切 + 短段/微动段丢弃）
  - regions      42 斜矩形 / 43 轴对齐矩形 判定 + Douglas-Peucker 抽稀
  - shapes       形状三分类（直角 R / 曲线 S / 直线 L / 原地打转 X）
  - identity     辐射源身份判定（42 / 52 / 54）
  - rebuild_43   43 号重建（矩形拟合 / 拐点聚类）
  - rebuild_52   52 号重建（段间直线连接 + 匀速补点 + 圆内剔除）
  - rebuild_42_54 42 / 54 号重建（段首尾连接 + 匀速补点）
  - car          车 RTK33 重建（LocDetailData 按频点筛车 + Welch 平滑 + 段间匀速补点）
  - export       统一 2s 采样导出 CSV（十轮 × 5 移动源全程矩阵）
  - plot         十宫格出图
"""

from .trackdata import ROUNDS, RoundSpec
from .segmentation import segment_round
from .identity import classify_identity
from .rebuild_43 import rebuild_43
from .rebuild_52 import rebuild_52
from .rebuild_42_54 import rebuild_42, rebuild_54
from .car import (CAR_FREQS, load_car_points, segment_car, welch_smooth,
                  rebuild_car, rebuild_car_for_round)
from .export import (TrackSeries, resample_series, export_rounds_csv,
                     build_all_series, run_export)

__all__ = [
    'ROUNDS', 'RoundSpec', 'segment_round', 'classify_identity',
    'rebuild_43', 'rebuild_52', 'rebuild_42', 'rebuild_54',
    'CAR_FREQS', 'load_car_points', 'segment_car', 'welch_smooth',
    'rebuild_car', 'rebuild_car_for_round',
    'TrackSeries', 'resample_series', 'export_rounds_csv',
    'build_all_series', 'run_export',
]
