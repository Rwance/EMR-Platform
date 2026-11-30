"""空间区域判定：42 斜矩形 / 43 轴对齐矩形 + Douglas-Peucker 抽稀。

区域定义（用户 2026-11-29 逐条确认）：
  - 43 号矩形：轴对齐（平行坐标轴），x ∈ [-400, 150]，y ∈ [100, 600]。
  - 42 号斜矩形：两边与 x 轴夹角 66.6°，对角顶点 (-500, -700) 与 (250, 0)。

判定口径：段内 ≥IN_REGION_RATIO(90%) 的点落在区域内，即视为该区域段。
"""
from __future__ import annotations

import numpy as np

IN_REGION_RATIO = 0.90  # 段内点落入区域的比例阈值

# ---- 43 号轴对齐矩形 ----
R43_XMIN, R43_XMAX = -400.0, 150.0
R43_YMIN, R43_YMAX = 100.0, 600.0

# ---- 42 号斜矩形 ----
R42_ANGLE_DEG = 66.6
R42_P1 = np.array([-500.0, -700.0])
R42_P2 = np.array([250.0, 0.0])


def _r42_axes() -> tuple[np.ndarray, np.ndarray]:
    """42 斜矩形两个正交主轴单位向量（边方向及垂直方向）。"""
    angle = np.deg2rad(R42_ANGLE_DEG)
    e1 = np.array([np.cos(angle), np.sin(angle)])
    e2 = np.array([-np.sin(angle), np.cos(angle)])
    return e1, e2


def point_in_r43(x: float, y: float) -> bool:
    """点 (x, y) 是否在 43 轴对齐矩形内。"""
    return (R43_XMIN <= x <= R43_XMAX) and (R43_YMIN <= y <= R43_YMAX)


def point_in_r42(x: float, y: float) -> bool:
    """点 (x, y) 是否在 42 斜矩形内（旋转到主轴后轴对齐判断）。"""
    e1, e2 = _r42_axes()
    p = np.array([x, y])
    u, v = float(np.dot(p, e1)), float(np.dot(p, e2))
    u1, v1 = float(np.dot(R42_P1, e1)), float(np.dot(R42_P1, e2))
    u2, v2 = float(np.dot(R42_P2, e1)), float(np.dot(R42_P2, e2))
    umin, umax = sorted((u1, u2))
    vmin, vmax = sorted((v1, v2))
    return (umin <= u <= umax) and (vmin <= v <= vmax)


def _seg_ratio_in(seg, predicate) -> float:
    """段内满足 predicate(p['x'], p['y']) 的点占比。"""
    if not seg:
        return 0.0
    n_in = sum(1 for p in seg if predicate(p['x'], p['y']))
    return n_in / len(seg)


def seg_in_r43(seg, ratio: float = IN_REGION_RATIO) -> bool:
    """段是否进入 43 矩形：段内 ≥ratio 点落在轴对齐矩形内。"""
    return _seg_ratio_in(seg, point_in_r43) >= ratio


def seg_in_r42(seg, ratio: float = IN_REGION_RATIO) -> bool:
    """段是否进入 42 斜矩形：段内 ≥ratio 点落在斜矩形内。"""
    return _seg_ratio_in(seg, point_in_r42) >= ratio


def douglas_peucker(points: np.ndarray, eps: float) -> list[int]:
    """Douglas-Peucker 抽稀，points: (N,2)，返回保留下标列表。"""
    if len(points) < 3:
        return list(range(len(points)))

    pts = np.asarray(points, dtype=float)
    keep = [0, len(pts) - 1]
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        a, b = pts[i], pts[j]
        ab = b - a
        ab_norm = float(np.linalg.norm(ab))
        if ab_norm < 1e-9:
            continue
        dmax, imax = -1.0, -1
        for k in range(i + 1, j):
            p = pts[k]
            d = abs(ab[0] * (p[1] - a[1]) - ab[1] * (p[0] - a[0])) / ab_norm
            if d > dmax:
                dmax, imax = d, k
        if dmax > eps:
            stack.append((i, imax))
            stack.append((imax, j))
            keep.append(imax)
    return sorted(set(keep))
