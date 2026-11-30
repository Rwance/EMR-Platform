"""TrackData 切段：把一轮轨迹结果切成独立 tracklet（段）。

切段规则（用户 2026-11-29 逐条确认定稿，纯硬切）：
  - 速度硬切：相邻点瞬时速度 > V_MAX(40 m/s) 视为换机，切段。
  - 时间门控：相邻点时间间隔 > T_GAP(10 s) 视为漏测/长间断，切段。
  - 空间门控：相邻点空间距离 > D_GAP(150 m) 视为跳跃，切段。
  - 丢弃短段：点数 < MIN_LEN(3) 的段。
  - 丢弃微动段：段内两点最大距离 < MIN_SPAN(5 m) 的段。

诊断结论（已坐实）：换机是"稀疏"的（每频点大部分时间单机独占），
换机点 = 速度爆表点，速度硬切即可抓全换机点，无需软切。
碎段交给后续关联/身份判定阶段处理，不是切段能解决的。

注意：srcid 混机、频点分时复用，二者均不作为分组或身份依据；
此处仅按时间连续性对单 srcid 序列切段，段不再携带 srcid 身份。
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from .trackdata import RoundSpec, load_round

V_MAX = 40.0      # m/s，速度硬上限
T_GAP = 10.0      # s，相邻点时间间隔上限
D_GAP = 150.0     # m，相邻点空间距离上限
MIN_LEN = 3       # 丢弃点数 < MIN_LEN 的短段
MIN_SPAN = 5.0    # m，段内两点最大距离 < 此值视为微动段


def segment_series(series: list[dict]) -> list[list[dict]]:
    """对单个 srcid 序列切段（速度/时间/空间硬切）。"""
    if not series:
        return []
    series = sorted(series, key=lambda p: p['t_ms'])
    segments: list[list[dict]] = []
    current = [series[0]]
    for point in series[1:]:
        prev = current[-1]
        dt = (point['t_ms'] - prev['t_ms']) / 1000.0
        dd = float(np.hypot(point['x'] - prev['x'], point['y'] - prev['y']))
        cut = False
        if dt > 0 and dd / dt > V_MAX:
            cut = True
        if dt > T_GAP:
            cut = True
        if dd > D_GAP:
            cut = True
        if cut:
            segments.append(current)
            current = [point]
        else:
            current.append(point)
    if current:
        segments.append(current)
    return segments


def segment_round(track_rst_dir, round_spec: RoundSpec):
    """对某一轮做 TrackData 切段。

    返回 (tracks_final, short_tracks, stats)：
      tracks_final  丢弃短段/微动段后保留的段（去 srcid，段重新编号）。
      short_tracks  被丢弃的短段/微动段（保留记录，供关联回填端点）。
      stats         统计信息（src 数、点数、段数、丢弃数、段长列表）。
    """
    points = load_round(track_rst_dir, round_spec)

    by_src: dict = defaultdict(list)
    for point in points:
        by_src[point['srcid']].append(point)

    all_tracks: list[list[dict]] = []
    for series in by_src.values():
        all_tracks.extend(segment_series(series))

    tracks_final: list[list[dict]] = []
    short_tracks: list[list[dict]] = []
    for track in all_tracks:
        if len(track) < MIN_LEN:
            short_tracks.append(track)
            continue
        xs = [p['x'] for p in track]
        ys = [p['y'] for p in track]
        span = float(np.hypot(max(xs) - min(xs), max(ys) - min(ys)))
        if span < MIN_SPAN:
            short_tracks.append(track)
            continue
        tracks_final.append(track)

    lengths = [len(t) for t in tracks_final]
    stats = {
        'name': round_spec.name,
        'n_src': len(by_src),
        'n_pts': len(points),
        'n_tracks': len(tracks_final),
        'n_drop': len(short_tracks),
        'lens': lengths,
    }
    return tracks_final, short_tracks, stats
