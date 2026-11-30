"""52 号轨迹重建（简化版）：段与段之间直接前后点直线连接 + 匀速补点。

判定口径（与 identity.classify_identity 的 r52 一致，2026-11-29 定稿）：
  既不在 43 也不在 42，质心 x > -200，空间长度 > 50m，
  且段内 ≥90% 点落在两框并集之外；时间重叠段去重只留较长者。

重建：
  把判为 52 号的段按时间排序，段内点保留，相邻两段
  "前段末点 -> 后段首点"直线连接，中间匀速补点。

额外清洗（用户 2026-11-29 定）：
  以 (250, -200) 为圆心、150m 为半径，段内 ≥90% 点在圆内的段整段剔除。
"""
from __future__ import annotations

import numpy as np

from .identity import classify_identity

GAP = 10.0                # 补点阈值：相邻观测间隔 > GAP 秒视为缺失
CIRCLE_CENTER = (250.0, -200.0)  # 剔除圆圆心
CIRCLE_RADIUS = 150.0            # 剔除圆半径
CIRCLE_RATIO = 0.90              # 段内 ≥此比例点在圆内才整段剔除


def _fill_along(all_pts, t_a: float, p_a, t_b: float, p_b, step: float = 2.0) -> None:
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


def remove_near_circle(segs, center=CIRCLE_CENTER, radius=CIRCLE_RADIUS,
                       ratio=CIRCLE_RATIO):
    """以 center 为圆心、radius 为半径，段内 ≥ratio 点在圆内的段整段剔除。

    返回 (清理后段列表, 剔除段数, 剔除点数)。
    """
    if not segs:
        return segs, 0, 0
    kept = []
    removed_seg = 0
    removed_pt = 0
    for seg in segs:
        n_in = sum(1 for p in seg
                   if np.hypot(p['x'] - center[0], p['y'] - center[1]) <= radius)
        if n_in / len(seg) >= ratio:
            removed_seg += 1
            removed_pt += len(seg)
        else:
            kept.append(seg)
    return kept, removed_seg, removed_pt


def rebuild_52(segs, remove_circle: bool = True) -> tuple[list[dict], dict]:
    """52 号重建，返回 (points, stats)。

    points: [{t_ms, x, y, type}]，type ∈ {'obs', 'fill'}，按时间排序。
    stats:  {'n_seg', 'n_removed_seg', 'n_removed_pt', 'n_fill'}
    """
    if remove_circle:
        segs, removed_seg, removed_pt = remove_near_circle(segs)
    else:
        removed_seg, removed_pt = 0, 0

    if not segs:
        return [], {'n_seg': 0, 'n_removed_seg': removed_seg,
                    'n_removed_pt': removed_pt, 'n_fill': 0}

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

    n_fill = sum(1 for p in all_pts if p['type'] == 'fill')
    stats = {'n_seg': len(segs), 'n_removed_seg': removed_seg,
             'n_removed_pt': removed_pt, 'n_fill': n_fill}
    return all_pts, stats


def run_52_for_round(tracks):
    """对一轮的段列表执行 52 号完整判定 + 重建，返回 (points, segs, stats)。"""
    identity = classify_identity(tracks)
    segs = identity['r52']
    points, stats = rebuild_52(segs)
    return points, segs, stats
