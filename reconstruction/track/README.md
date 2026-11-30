# track 子包：移动目标轨迹重建

本子包实现辐射源**移动目标（无人机 42 / 43 / 52 / 54 + 车 RTK33）**的身份判定与轨迹重建，
是 `reconstruction` 域下与 `occupancy` / `field` / `trajectory` 并列的独立子任务。

> 与 `trajectory` 子任务的边界：`trajectory` 做通用链路（测向定位 → 门控指派 →
> 条件滤波 → 航迹分段），输入是已定位的 `LocationFix` / `BearingObservation`；
> `track` 做移动目标的身份判定 + 分段重建 + 缺失段匀速补点。
>
> 数据源分两类：
> - **无人机 42/43/52/54** 用源4 `TrackData` 轨迹结果（实测破解的 96 字节头 + 68 字节记录二进制布局）。
> - **车 RTK33** 用源4 `LocDetailData`（测向交会定位结果），因为 TrackData 里**没有车的定位数据**，
>   车的定位只在 LocDetailData 里，按中心频率（centerFreqHz）匹配车频点筛出。

## 身份判定口径（用户逐条确认，2026-11-29 定稿）

| 源 | 判据 |
| --- | --- |
| 43 | 段内 ≥90% 点落在轴对齐矩形 `x∈[-400,150], y∈[100,600]`，再拟合封闭四边形 |
| 42 | 段内 ≥90% 点落在 42 斜矩形（66.6°），且形状三分类为 R（直角折线） |
| 54 | 段内 ≥90% 点落在 42 斜矩形，且形状三分类为 S（曲线） |
| 52 | 既不在 43 也不在 42，质心 x > -200，长度 > 50m，且 ≥90% 点在两框并集之外；时间重叠段去重 |

重要限制（与工程规范一致）：
- 频点（templateID）与 `srcid` 均不能作身份标签（被多机分时复用 / 混机），身份仅靠空间区域 + 运动学形状判定。
- 补点仅用于展示缺失时段的匀速运动，不冒充测量、不作预测。

## 模块结构

```
track/
  __init__.py      包说明与公共导出
  coords.py        经纬度 <-> 局部 ENU 平面坐标（参数化原点）
  trackdata.py     TrackData 二进制解析 + 轮次定义（参数化数据目录）
  locdata.py       LocDetailData 二进制解析（测向交会定位，含 centerFreqHz）
  segmentation.py  切段（速度/时间/空间硬切 + 短段/微动段丢弃）
  regions.py       42 斜矩形 / 43 矩形判定 + Douglas-Peucker 抽稀
  shapes.py        形状三分类（R/S/L/X）
  identity.py      身份判定（42 / 52 / 54）
  rebuild_43.py    43 号重建（矩形拟合 / 拐点聚类）
  rebuild_52.py    52 号重建（段间直线连接 + 匀速补点 + 圆内剔除）
  rebuild_42_54.py 42 / 54 号重建（段首尾连接 + 匀速补点）
  car.py           车 RTK33 重建（LocDetailData 按频点筛车 + Welch 平滑 + 段间匀速补点）
  plot.py          十宫格 / 四宫格出图
  __main__.py      命令行入口
```

## 用法

数据目录**参数化传入**，不硬编码绝对路径。TrackRst 根目录指含 `<srcid>/` 子目录、
每个子目录内 `*.TrackData` 的目录。

```python
from track.trackdata import ROUNDS
from track.segmentation import segment_round
from track.identity import classify_identity
from track.rebuild_52 import rebuild_52

track_rst = "/path/to/TrackRst"
spec = [s for s in ROUNDS if s.name == "29-上午一"][0]
tracks, short, stats = segment_round(track_rst, spec)
identity = classify_identity(tracks)
points, stats_52 = rebuild_52(identity["r52"])
```

命令行全量跑（按天传入三个 TrackRst 目录，或单个目录）：

```bash
python -m reconstruction.track <TrackRst_27> <TrackRst_28> <TrackRst_29> [输出目录]
# 或单天
python -m reconstruction.track <TrackRst_29> [输出目录]
```

输出：`rebuild_42_10.png`、`rebuild_52_10.png`、`rebuild_54_10.png`（十宫格）、
`rebuild_43.png`（四宫格）、`rebuild_car_10.png`（车十宫格）。

## 车 RTK33 重建

车的数据源是 **LocDetailData**（不是 TrackData），处理链路：

1. **筛车点**：读 LocDetailData，按轮时间窗 + 车频点（每轮不同，采集方案权威）匹配 `centerFreqHz`。
2. **清洗 + 分段**：复用 `segmentation.segment_series` 纯硬切（速度 40m/s / 时间 10s / 空间 150m，
   短段 <3 点、微动段 <5m 丢弃）。
3. **Welch 平滑**：对每段 (x, y) 做 Welch 功率谱估计 → FFT 频域低通去抖。
4. **段间连接**：按时间排序，相邻段「前段末点 → 后段首点」直线匀速补点。

```python
from track.car import CAR_FREQS, rebuild_car_for_round
from track.trackdata import ROUNDS

data_root = "/path/to/数据源4"
for spec in ROUNDS:
    raw, all_pts, stats = rebuild_car_for_round(data_root, spec)  # 无车的轮返回空
```

车频点表（`CAR_FREQS`，采集方案权威）：

| 轮次 | 频点 |
| --- | --- |
| 28-上午二 | 600M FM |
| 28-下午一 | 800M AM |
| 28-下午二 | 678M FM |
| 28-下午三 | 456M FM |
| 29-上午一 | 456M FM |
| 29-上午二 | 678M FM |
| 29-上午三 | 890M CW |

27 日两轮、28-上午一无车。
