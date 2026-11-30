"""辐射源身份判定（42 / 52 / 54）。

判定规则（用户 2026-11-29 逐条确认定稿）：
  1. 43 号：段内 ≥90% 点落在 43 矩形 -> 43（本模块不处理，交 rebuild_43）。
  2. 42 号：段内 ≥90% 点落在 42 斜矩形，且形状三分类为 R（直角折线）。
  3. 54 号：段内 ≥90% 点落在 42 斜矩形，且形状三分类为 S（曲线）。
  4. 52 号：既不在 43 也不在 42，质心 x > -200，空间长度 > 50m，
     且段内 ≥90% 点落在两框并集之外；时间重叠段去重只留较长者。

注意：频点与 srcid 均不可作身份，身份仅靠空间区域 + 运动学形状判定。
"""
from __future__ import annotations

import numpy as np

from .regions import point_in_r42, point_in_r43, seg_in_r42, seg_in_r43
from .shapes import classify as classify_shape

R52_X_TH = -200.0        # 52 号质心 x 门槛
R52_MIN_LEN = 50.0       # 52 号参与重建最小空间长度（m）
OUT_REGION_RATIO = 0.90  # 段内 ≥此比例点落在两框并集之外
OVERLAP_BEAT = 2         # 时间重叠判定：同时出现 >此拍数


def seg_length(seg) -> float:
    """段的空间长度（连线总路程，m）。"""
    xs = np.array([p['x'] for p in seg])
    ys = np.array([p['y'] for p in seg])
    if len(xs) < 2:
        return 0.0
    return float(np.hypot(np.diff(xs), np.diff(ys)).sum())


def seg_centroid(seg) -> tuple[float, float]:
    """段质心（x, y）。"""
    return float(np.mean([p['x'] for p in seg])), float(np.mean([p['y'] for p in seg]))


def _time_overlap(seg_a, seg_b, beat: int = OVERLAP_BEAT) -> bool:
    """两条段时间是否重叠：同一秒(±1s)两段都有点的拍数 > beat。"""
    ta = {round(p['t_ms'] / 1000.0) for p in seg_a}
    tb = {round(p['t_ms'] / 1000.0) for p in seg_b}
    return len(ta & tb) > beat


def classify_identity(tracks) -> dict:
    """对一轮的段列表判身份，返回 {'r42': [...], 'r52': [...], 'r54': [...]}。

    42 与 54 互斥：42 区域内的段先按三分类，R -> 42，S -> 54，
    L/X 段既不入 42 也不入 54（保守）。
    """
    r42, r54 = [], []
    for seg in tracks:
        if seg_in_r42(seg):
            label, _ = classify_shape(seg)
            if label == 'S':
                r54.append(seg)
            elif label == 'R':
                r42.append(seg)

    r52 = []
    for seg in tracks:
        if seg_in_r43(seg) or seg_in_r42(seg):
            continue
        cx, _ = seg_centroid(seg)
        if cx <= R52_X_TH:
            continue
        if seg_length(seg) <= R52_MIN_LEN:
            continue
        n_out = sum(1 for p in seg
                    if not (point_in_r43(p['x'], p['y']) or point_in_r42(p['x'], p['y'])))
        if n_out / len(seg) < OUT_REGION_RATIO:
            continue
        r52.append(seg)

    # 52 号去重：时间重叠的只留空间长度长的
    r52 = sorted(r52, key=lambda s: -seg_length(s))
    keep = []
    for seg in r52:
        if not any(_time_overlap(seg, k) for k in keep):
            keep.append(seg)

    return {'r42': r42, 'r52': keep, 'r54': r54}
