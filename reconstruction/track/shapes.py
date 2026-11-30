"""形状三分类：直角折线 R / 曲线 S / 直线 L / 原地打转 X。

方法（用户 2026-11-29 定稿，本质是"局部直线拟合 + 残差监测"）：
  对每段轨迹做滑动窗口局部直线拟合，得到 RMSE 序列，其形态直接反映形状：
    - 直线    ：RMSE 全程极低
    - 直角折线：RMSE 大部分极低，拐点处有孤立尖峰
    - 曲线    ：RMSE 全程中高或平滑缓变，无孤立尖峰

判别信号：
  1. max_rmse   滑动窗口局部直线拟合残差最大值
  2. n_peaks    RMSE 序列 >10m 的局部极大值个数
  3. frac_small RMSE <5m 的窗口占比（直线段占比）
  4. bend       首尾方向夹角（总弯曲量）

判定（用户据肉眼真值调参）：
  X 原地打转 = 坐标范围 < SPIN_SPAN
  L 直线     = 无尖峰 且（总弯曲<40° 或 直线往返 或 max_rmse<8m）
  R 直角折线 = 高对比度尖峰 且 直线段占比 >35%
  S 曲线     = 其余
"""
from __future__ import annotations

import numpy as np

WIN = 10          # 滑动窗口大小（点）
PEAK_TH = 10.0    # RMSE 尖峰判定阈值（m）
SMALL_TH = 5.0    # RMSE 直线段阈值（m）
BIG_TH = 20.0     # RMSE 弯曲阈值（m）
MIN_PTS = 8       # 最少点数
SPIN_SPAN = 60.0  # 坐标范围 < 此值判原地打转
BEND_LO = 40.0    # 总弯曲 < 此值判直线/缓弯
FS_R = 0.35       # 直角折线直线段占比阈值
CONTRAST_R = 15.0  # 直角折线尖峰对比度阈值
MAX_L = 8.0       # 直线 max_rmse 阈值
PEAK_DET_TH = 8.0  # 尖峰检测起始高度（m）


def _bbox_span(seg) -> tuple[float, float]:
    xs = [p['x'] for p in seg]
    ys = [p['y'] for p in seg]
    return max(xs) - min(xs), max(ys) - min(ys)


def local_straightness(seg, win: int = WIN) -> np.ndarray:
    """滑动窗口局部直线拟合残差 RMSE 序列（长度 n-win+1）。"""
    xs = np.array([p['x'] for p in seg], dtype=float)
    ys = np.array([p['y'] for p in seg], dtype=float)
    n = len(xs)
    if n < win:
        return np.array([])
    rmse = np.empty(n - win + 1)
    for i in range(n - win + 1):
        lx = xs[i:i + win]
        ly = ys[i:i + win]
        a, b = np.polyfit(lx, ly, 1)
        rmse[i] = float(np.sqrt(np.mean((ly - (a * lx + b)) ** 2)))
    return rmse


def _shape_features(seg) -> tuple[float, float, float, int, float, float]:
    xs = np.array([p['x'] for p in seg], dtype=float)
    ys = np.array([p['y'] for p in seg], dtype=float)
    n = len(xs)
    r = local_straightness(seg)
    if len(r) == 0:
        return 0.0, 0.0, 0.0, 0, 0.0, 0.0

    frac_small = float((r < SMALL_TH).mean())
    frac_big = float((r > BIG_TH).mean())
    max_rmse = float(r.max())

    n_peaks = 0
    for i in range(1, len(r) - 1):
        if r[i] > PEAK_TH and r[i] > r[i - 1] and r[i] >= r[i + 1]:
            n_peaks += 1

    def seg_dir(i, j):
        return float(np.degrees(np.arctan2(ys[j] - ys[i], xs[j] - xs[i])))

    d_first = seg_dir(0, min(5, n - 1))
    d_last = seg_dir(max(0, n - 6), n - 1)
    bend = abs(d_first - d_last) % 360.0
    bend = min(bend, 360.0 - bend)

    path = float(np.hypot(np.diff(xs), np.diff(ys)).sum())
    disp = float(np.hypot(xs[-1] - xs[0], ys[-1] - ys[0]))
    ratio = disp / path if path > 1e-9 else 0.0

    return frac_small, frac_big, max_rmse, n_peaks, bend, ratio


def _peak_contrast(seg) -> float:
    """尖峰对比度：候选峰"峰高/邻近谷高"最大值（真拐角对比度大）。"""
    r = local_straightness(seg)
    if len(r) < 3:
        return 0.0
    peaks = [i for i in range(1, len(r) - 1)
             if r[i] > PEAK_DET_TH and r[i] > r[i - 1] and r[i] >= r[i + 1]]
    best = 0.0
    for mi in peaks:
        li = mi
        while li > 0 and r[li - 1] <= r[li]:
            li -= 1
        ri = mi
        while ri < len(r) - 1 and r[ri + 1] <= r[ri]:
            ri += 1
        base = min(r[li], r[ri])
        if base > 1e-3:
            best = max(best, float(r[mi] / base))
        else:
            best = float('inf')
    return best


def classify(seg) -> tuple[str, tuple | None]:
    """形状三分类，返回 (label, features)。

    label ∈ {'X' 原地打转, 'L' 直线, 'R' 直角折线, 'S' 曲线}
    """
    if len(seg) < MIN_PTS:
        return 'X', None

    sx, sy = _bbox_span(seg)
    if max(sx, sy) < SPIN_SPAN:
        return 'X', None

    fs, fb, mx, pk, bend, ratio = _shape_features(seg)
    pc = _peak_contrast(seg)

    if pc == 0:
        if bend < BEND_LO:
            return 'L', (fs, fb, mx, pk, bend, ratio)
        if ratio < 0.5 and mx < 15.0:
            return 'L', (fs, fb, mx, pk, bend, ratio)
        if mx < MAX_L:
            return 'L', (fs, fb, mx, pk, bend, ratio)
        return 'S', (fs, fb, mx, pk, bend, ratio)

    if pc > CONTRAST_R and fs > FS_R:
        return 'R', (fs, fb, mx, pk, bend, ratio)

    return 'S', (fs, fb, mx, pk, bend, ratio)
