"""42 / 54 号轨迹重建：段首尾依次连接 + 缺失段匀速直线补点。

42（直角折线）与 54（S 形曲线）重建方式相同：
  把判为该身份的段按时间排序，段内点保留，相邻两段之间
  "前段末点 -> 后段首点"直线连接，中间按匀速直线补点。

补点仅用于展示缺失时段的匀速运动，不冒充测量、不作预测。
"""
from __future__ import annotations

import numpy as np

GAP = 10.0   # 补点阈值：相邻观测间隔 > GAP 秒视为缺失


def _fill_along(all_pts, t_a: float, p_a, t_b: float, p_b, step: float = 2.0) -> None:
    """从 (t_a, p_a) 到 (t_b, p_b) 匀速直线补点（步长 step 秒）。"""
    dt = (t_b - t_a) / 1000.0
    if dt <= GAP:
        return
    n = int(round(dt / step))
    if n <= 0:
        return
    for j in range(1, n + 1):
        frac = j / n
        t = t_a + dt * frac * 1000
        x = p_a[0] + (p_b[0] - p_a[0]) * frac
        y = p_a[1] + (p_b[1] - p_a[1]) * frac
        all_pts.append({'t_ms': int(t), 'x': float(x), 'y': float(y), 'type': 'fill'})


def rebuild_plain(segs) -> list[dict]:
    """段首尾依次连接，中间匀速直线补点，返回 points 列表。

    points: [{t_ms, x, y, type}]，type ∈ {'obs', 'fill'}，按时间排序。
    """
    if not segs:
        return []
    segs_sorted = sorted(segs, key=lambda s: min(p['t_ms'] for p in s))
    all_pts: list[dict] = []
    prev_end_t = None
    prev_end_xy = None
    for seg in segs_sorted:
        pts = sorted(seg, key=lambda p: p['t_ms'])
        if prev_end_xy is not None:
            t1 = pts[0]['t_ms']
            xy1 = np.array([pts[0]['x'], pts[0]['y']])
            _fill_along(all_pts, prev_end_t, prev_end_xy, t1, xy1)
        for p in pts:
            all_pts.append({'t_ms': p['t_ms'], 'x': p['x'], 'y': p['y'], 'type': 'obs'})
        prev_end_t = pts[-1]['t_ms']
        prev_end_xy = np.array([pts[-1]['x'], pts[-1]['y']])
    return all_pts


def rebuild_42(segs) -> list[dict]:
    """42 号重建（直角折线段首尾连接 + 匀速补点）。"""
    return rebuild_plain(segs)


def rebuild_54(segs) -> list[dict]:
    """54 号重建（S 形曲线段首尾连接 + 匀速补点）。"""
    return rebuild_plain(segs)
