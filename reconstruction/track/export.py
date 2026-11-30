"""把各移动源重建轨迹按统一 2 秒间隔重采样，导出 CSV。

用途：对每一轮（15 分钟窗口）内的 5 个移动源
（无人机 42 / 43 / 52 / 54 + 车 RTK33），把各自重建出的轨迹
（观测点 + 平滑点 + 匀速补点）合并成一条时间序列，再在轮次时间窗内
按 2 秒一格做线性插值重采样，输出统一的 CSV。

设计：
  - 采样时间轴：每轮 [t0, t0 + 900s)，步长 2s（共 451 个采样时刻）。
  - 每个移动源在每轮不一定都出现（如 27 日无车、52 号部分轮未出现），
    未出现的移动源该轮无采样行。
  - 重采样：把重建轨迹点（按时间排序，去重）作为分段线性函数，在采样时刻
    线性插值得到 (x, y)；同时保留"该时刻落在观测/补点哪一段"的来源标记。

CSV 列（长表，每行 = 一轮 × 一移动源 × 一采样时刻）：
  round, source, t_ms, t_rel_s, x, y, lon, lat, kind
  其中 source ∈ {car, drone42, drone43, drone52, drone54}，
  kind ∈ {obs, smooth, fill, interp}（interp=采样时刻落在插值区间内、
  无直接观测/补点覆盖，但仍在重建轨迹时间跨度内）。
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .coords import LocalFrame, DEFAULT_FRAME
from .trackdata import ROUNDS, RoundSpec, ts_utc_ms
from .segmentation import segment_round
from .identity import classify_identity
from .rebuild_43 import rebuild_43, R43_ROUND_NAMES
from .rebuild_52 import rebuild_52
from .rebuild_42_54 import rebuild_42, rebuild_54
from .car import rebuild_car_for_round

# 采样步长（秒）
SAMPLE_STEP_S = 2.0
# 轮次窗口时长（秒）
WINDOW_S = 15 * 60

# 移动源标识
SOURCES = ('car', 'drone42', 'drone43', 'drone52', 'drone54')


@dataclass
class TrackSeries:
    """一条已重建的移动源轨迹：按时间排序的 (t_ms, x, y, kind) 点列。"""
    points: list[dict]  # [{t_ms, x, y, kind}]


def _to_series(points: list[dict], default_kind: str = 'obs') -> TrackSeries:
    """把重建点列规范化为 [{t_ms, x, y, kind}]，按时间排序并去重（同时刻保留后者）。"""
    norm: list[dict] = []
    for p in points:
        kind = p.get('type', p.get('kind', default_kind))
        if kind is True or kind == 'fill':
            kind = 'fill'
        norm.append({'t_ms': int(p['t_ms']), 'x': float(p['x']),
                     'y': float(p['y']), 'kind': kind})
    norm.sort(key=lambda p: p['t_ms'])
    # 去重：同一毫秒保留最后一条
    dedup: dict[int, dict] = {}
    for p in norm:
        dedup[p['t_ms']] = p
    return TrackSeries(list(dedup.values()))


def series_from_rebuild_43(res: dict | None) -> TrackSeries:
    """43 号重建结果 -> TrackSeries（obs 无 type，fill 有 fill 字段）。"""
    if res is None:
        return TrackSeries([])
    pts = []
    for p in res.get('obs', []):
        pts.append({'t_ms': p['t_ms'], 'x': p['x'], 'y': p['y'], 'type': 'obs'})
    for p in res.get('fill', []):
        pts.append({'t_ms': p['t_ms'], 'x': p['x'], 'y': p['y'], 'type': 'fill'})
    return _to_series(pts)


def resample_series(series: TrackSeries, t0_ms: int, t1_ms: int,
                    step_s: float = SAMPLE_STEP_S) -> list[dict]:
    """把轨迹序列在整轮窗口 [t0_ms, t1_ms) 内按 step_s 全程采样。

    返回 [{t_ms, t_rel_s, x, y, kind}]，时间轴从 t0_ms 到 t1_ms 每 step_s 一格。
    采样时刻落在轨迹时间跨度内时做线性插值；落在活动时段之外（源未出现/已结束）
    时 x/y 填 NaN、kind 记 'none'。

    kind 取值：
      - 命中原始点（±1ms）沿用该点 kind（obs/smooth/fill）；
      - 落在轨迹跨度内的非命中时刻 -> 'interp'（线性插值）；
      - 落在活动时段之外 -> 'none'（x/y = NaN）。
    """
    step_ms = int(round(step_s * 1000))
    out: list[dict] = []
    if not series.points:
        # 无轨迹：全程填 none
        t = t0_ms
        while t < t1_ms:
            out.append({'t_ms': int(t),
                        't_rel_s': round((t - t0_ms) / 1000.0, 1),
                        'x': float('nan'), 'y': float('nan'), 'kind': 'none'})
            t += step_ms
        return out

    pts = series.points
    t_arr = np.array([p['t_ms'] for p in pts], dtype=float)
    x_arr = np.array([p['x'] for p in pts], dtype=float)
    y_arr = np.array([p['y'] for p in pts], dtype=float)
    t_lo, t_hi = float(t_arr[0]), float(t_arr[-1])

    t = t0_ms
    while t < t1_ms:
        rel = round((t - t0_ms) / 1000.0, 1)
        if t < t_lo - step_ms or t > t_hi + step_ms:
            out.append({'t_ms': int(t), 't_rel_s': rel,
                        'x': float('nan'), 'y': float('nan'), 'kind': 'none'})
            t += step_ms
            continue
        hit = np.argmin(np.abs(t_arr - t))
        if abs(t_arr[hit] - t) <= 1.0:
            kind = pts[hit]['kind']
            x, y = x_arr[hit], y_arr[hit]
        else:
            kind = 'interp'
            x = float(np.interp(t, t_arr, x_arr))
            y = float(np.interp(t, t_arr, y_arr))
        out.append({'t_ms': int(t), 't_rel_s': rel,
                    'x': float(x), 'y': float(y), 'kind': kind})
        t += step_ms
    return out


def export_rounds_csv(
    rebuilds: dict[str, dict[str, TrackSeries]],
    out_path: str | Path,
    frame: LocalFrame = DEFAULT_FRAME,
) -> str:
    """把十轮 × 5 移动源的重建轨迹导出为一个 CSV 文件。

    参数：
      rebuilds: {round_name: {source: TrackSeries}}，source ∈ SOURCES。
      out_path: 输出 CSV 路径。

    返回写入的 CSV 路径。
    """
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    spec_by_name = {s.name: s for s in ROUNDS}

    rows: list[dict] = []
    for round_name in spec_by_name:
        spec = spec_by_name[round_name]
        t0, t1 = spec.time_range_ms()
        for source in SOURCES:
            series = rebuilds.get(round_name, {}).get(source, TrackSeries([]))
            samples = resample_series(series, t0, t1, SAMPLE_STEP_S)
            for s in samples:
                x, y = s['x'], s['y']
                if np.isnan(x) or np.isnan(y):
                    lon, lat = float('nan'), float('nan')
                else:
                    lon, lat = frame.to_lonlat(x, y)
                rows.append({
                    'round': round_name,
                    'source': source,
                    't_ms': s['t_ms'],
                    't_rel_s': s['t_rel_s'],
                    'x': x,
                    'y': y,
                    'lon': lon,
                    'lat': lat,
                    'kind': s['kind'],
                })

    fieldnames = ['round', 'source', 't_ms', 't_rel_s', 'x', 'y', 'lon', 'lat', 'kind']
    with out.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return str(out)


def build_all_series(track_rst_dirs: dict[str, str],
                     data_root: str | Path) -> dict[str, dict[str, TrackSeries]]:
    """重建十轮 × 5 移动源，返回 {round_name: {source: TrackSeries}}。

    参数：
      track_rst_dirs: {round_name: TrackRst 根目录}（42/43/52/54 用）。
      data_root:      数据源4 顶层目录（车 RTK33 用 LocDetailData）。
    """
    rebuilds: dict[str, dict[str, TrackSeries]] = {}
    spec_by_name = {s.name: s for s in ROUNDS}

    for spec in ROUNDS:
        name = spec.name
        entry: dict[str, TrackSeries] = {}

        # 无人机 42/43/52/54（TrackData）
        tracks, _, _ = segment_round(track_rst_dirs[name], spec)
        identity = classify_identity(tracks)
        entry['drone42'] = _to_series(rebuild_42(identity['r42']))
        entry['drone54'] = _to_series(rebuild_54(identity['r54']))
        entry['drone52'] = _to_series(rebuild_52(identity['r52'])[0])
        if name in R43_ROUND_NAMES:
            entry['drone43'] = series_from_rebuild_43(rebuild_43(tracks, name))
        else:
            entry['drone43'] = TrackSeries([])

        # 车 RTK33（LocDetailData）
        raw_car, car_pts, car_stats = rebuild_car_for_round(data_root, spec)
        entry['car'] = _to_series(car_pts, default_kind='smooth')

        rebuilds[name] = entry

    return rebuilds


def run_export(track_rst_dirs: dict[str, str], data_root: str | Path,
               out_path: str | Path) -> str:
    """一键：重建全部移动源并按 2s 采样导出 CSV，返回 CSV 路径。"""
    rebuilds = build_all_series(track_rst_dirs, data_root)
    return export_rounds_csv(rebuilds, out_path)
