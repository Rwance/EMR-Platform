"""车 RTK33 轨迹重建。

数据源：LocDetailData（测向交会定位结果），不是 TrackData——
TrackData（srcid 目录）里没有车的定位数据；车的定位只在 LocDetailData 里，
按中心频率（centerFreqHz）匹配车频点筛出。

处理链路（用户 2026-11-30 定稿）：
  1. 读 LocDetailData，按轮时间窗 + 车频点（每轮不同，采集方案权威）筛出车点。
  2. 数据清洗 + 分段：复用 segmentation.segment_series 的纯硬切
     （速度 40m/s / 时间 10s / 空间 150m，短段 <3 点、微动段 <5m 丢弃）。
     车的点不按 srcid 分组（LocDetailData 无 srcid），直接按时间对全部车点切段。
  3. Welch 平滑：对每段内观测点的 (x, y) 序列做 Welch 谱估计平滑（scipy.signal.welch
     后置零填充逆变换，去除高频抖动，保留低频运动趋势）。
  4. 段间连接：按时间对段排序，相邻段「前段末点 -> 后段首点」直线匀速补点。
  5. 输出重建轨迹（观测点 + 平滑点 + 匀速补点）。

车频点表（采集方案《随州电磁态势数据采集方案20260829.docx》权威，逐轮不同）：
  28-上午二 600M  FM、28-下午一 800M AM、28-下午二 678M FM、
  28-下午三 456M FM、29-上午一 456M FM、29-上午二 678M FM、29-上午三 890M CW。
  27 日两轮、28-上午一无车。
  频点因带宽分裂成多个相邻实测值（如 456M -> 455.95/456.0/456.05），
  以精确实测频点集合匹配（容差 CAR_TOL=0.01 MHz）。
"""
from __future__ import annotations

import glob
import os
from collections import defaultdict
from pathlib import Path

import numpy as np

from .coords import LocalFrame, DEFAULT_FRAME
from .locdata import parse_locdetail, valid_records
from .segmentation import segment_series, MIN_LEN, MIN_SPAN
from .trackdata import RoundSpec, ROUNDS, ts_utc_ms

# ---------------------------------------------------------------------------
# 车频点表（每轮不同，采集方案权威）
# ---------------------------------------------------------------------------
CAR_TOL = 0.01  # MHz，车频点精确匹配容差

# 车频点：轮名 -> 精确实测频点集合（MHz）。None/缺省 = 该轮无车。
CAR_FREQS: dict[str, list[float]] = {
    '28-上午二': [599.95, 600.0, 600.087],
    '28-下午一': [800.0],
    '28-下午二': [677.95, 678.0, 678.05],
    '28-下午三': [455.95, 456.0, 456.05],
    '29-上午一': [455.95, 456.0, 456.05],
    '29-上午二': [677.938, 678.05],
    '29-上午三': [890.0],
}


def _loc_rst_dir_of(day: int, data_root: str | Path) -> Path:
    """某天的 LocRst 根目录（参数化数据根目录）。

    data_root 指向数据源4 顶层目录，其下按日期子目录组织：
      <data_root>/20260829_测向设备_测向定位数据/data_20260829/20260829/LocRst
      <data_root>/20260827_20260828_测向设备_测向定位数据/<day>-测向设备-测向定位数据/data_<day>/<day>/LocRst
    """
    root = Path(data_root)
    if day == 20260829:
        return root / '20260829_测向设备_测向定位数据' / 'data_20260829' / '20260829' / 'LocRst'
    base = root / '20260827_20260828_测向设备_测向定位数据'
    return base / f'{day}-测向设备-测向定位数据' / f'data_{day}' / f'{day}' / 'LocRst'


def is_car_freq(freq_mhz: float, car_freqs: list[float]) -> bool:
    """判断某中心频率是否命中车频点（精确匹配容差 CAR_TOL）。"""
    return any(abs(freq_mhz - cf) < CAR_TOL for cf in car_freqs)


def load_car_points(loc_rst_dir: str | Path, round_spec: RoundSpec,
                    car_freqs: list[float],
                    frame: LocalFrame = DEFAULT_FRAME) -> list[dict]:
    """读 LocDetailData，筛出某一轮时间窗内、频点命中车的定位点。

    返回 list[dict]，每个点含 t_ms / freq(MHz) / lon / lat / x / y / alt。
    """
    base = Path(loc_rst_dir)
    t0, t1 = round_spec.time_range_ms()
    pts: list[dict] = []
    if not base.is_dir():
        return pts
    for fp in glob.glob(os.path.join(str(base), '*', '*.LocDetailData')):
        for rec in valid_records(parse_locdetail(fp)):
            if not (t0 <= rec['t_ms'] < t1):
                continue
            freq = rec['centerFreqHz'] / 1e6
            if not is_car_freq(freq, car_freqs):
                continue
            lon = rec['lon'] / 1e6
            lat = rec['lat'] / 1e6
            x, y = frame.to_xy(lon, lat)
            pts.append({
                't_ms': rec['t_ms'], 'freq': freq,
                'lon': lon, 'lat': lat, 'x': x, 'y': y,
                'alt': rec['alt'],
            })
    pts.sort(key=lambda p: p['t_ms'])
    return pts


def segment_car(points: list[dict]) -> list[list[dict]]:
    """对车点切段（复用 segment_series 的纯硬切），并丢弃短段/微动段。

    车的点不按 srcid 分组（LocDetailData 无 srcid），直接对全序列按时间切段。
    """
    all_segs = segment_series(points)
    tracks: list[list[dict]] = []
    for seg in all_segs:
        if len(seg) < MIN_LEN:
            continue
        xs = [p['x'] for p in seg]
        ys = [p['y'] for p in seg]
        span = float(np.hypot(max(xs) - min(xs), max(ys) - min(ys)))
        if span < MIN_SPAN:
            continue
        tracks.append(seg)
    return tracks


def welch_smooth(seg: list[dict], win_frac: float = 0.5) -> list[dict]:
    """对单段观测点做 Welch 平滑（x/y 分别处理）。

    方法：先对序列做 Welch 周期图估计功率谱，据此确定能量集中的低频带，
    再用 FFT 频域低通（保留前 n_keep 个频点、高频置零、逆变换）实现去抖，
    得到平滑后的 (x, y) 轨迹。

    参数：
      seg      段内观测点（含 x/y）。
      win_frac 保留的最低频成分比例（0~1），越大越平滑、越损失细节。

    段点数过少（< 8）时不足以做谱估计，直接原样返回。
    """
    if len(seg) < 8:
        return seg
    xs = np.array([p['x'] for p in seg], dtype=float)
    ys = np.array([p['y'] for p in seg], dtype=float)

    def _n_keep(v: np.ndarray) -> int:
        """由 Welch 功率谱估计低频保留频点数：取累积能量达 win_frac 的频点。"""
        n = len(v)
        nperseg = max(4, min(n, int(0.5 * n)))
        from scipy.signal import welch
        freqs, psd = welch(v, nperseg=nperseg, return_onesided=True)
        total = float(psd.sum())
        if total <= 0:
            return max(1, int(len(freqs) * win_frac))
        acc = 0.0
        for i, p in enumerate(psd):
            acc += p
            if acc / total >= win_frac:
                return max(1, i + 1)
        return max(1, len(freqs))

    # x/y 共用同一保留频点数（取两者较小者，保证一致平滑程度）
    n_keep = min(_n_keep(xs), _n_keep(ys))
    sx = _lowpass(xs, n_keep)
    sy = _lowpass(ys, n_keep)
    out = []
    for i, p in enumerate(seg):
        out.append(dict(p, x=float(sx[i]), y=float(sy[i])))
    return out


def _lowpass(v: np.ndarray, n_keep: int) -> np.ndarray:
    """FFT 频域低通：保留前 n_keep 个频点（含直流），其余置零后逆变换。"""
    n = len(v)
    mean = float(v.mean())
    spectrum = np.fft.rfft(v - mean)
    n_keep = max(1, min(n_keep, len(spectrum)))
    spectrum[n_keep:] = 0.0
    smoothed = np.fft.irfft(spectrum, n=n)
    return smoothed + mean


def _fill_between(all_pts: list[dict], t_a, p_a, t_b, p_b,
                  step: float = 2.0, gap: float = 10.0) -> None:
    """相邻两段之间直线匀速补点（间隔 > gap 秒才补）。"""
    dt = (t_b - t_a) / 1000.0
    if dt <= gap:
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


def rebuild_car(points: list[dict], smooth: bool = True,
                win_frac: float = 0.5) -> tuple[list[dict], dict]:
    """车轨迹重建主入口。

    参数：
      points 某一轮按频点筛出的车点（含 t_ms/x/y）。
      smooth 是否做 Welch 平滑。
      win_frac Welch 平滑保留的低频比例。

    返回 (all_pts, stats)：
      all_pts: [{t_ms, x, y, type}]，type ∈ {'obs', 'smooth', 'fill'}，按时间排序。
      stats:   {'n_pt', 'n_seg', 'n_fill'}。
    """
    segs = segment_car(points)
    if not segs:
        return [], {'n_pt': len(points), 'n_seg': 0, 'n_fill': 0}

    segs_sorted = sorted(segs, key=lambda s: min(p['t_ms'] for p in s))
    all_pts: list[dict] = []
    prev_end_t = None
    prev_end_xy = None
    for seg in segs_sorted:
        pts = sorted(seg, key=lambda p: p['t_ms'])
        # Welch 平滑后作为重建点（平滑点 type='smooth'）
        work = welch_smooth(pts, win_frac) if smooth else pts
        if prev_end_xy is not None:
            _fill_between(all_pts, prev_end_t, prev_end_xy,
                          work[0]['t_ms'], (work[0]['x'], work[0]['y']))
        for p in work:
            all_pts.append({'t_ms': p['t_ms'], 'x': p['x'], 'y': p['y'],
                            'type': 'smooth' if smooth else 'obs'})
        prev_end_t = work[-1]['t_ms']
        prev_end_xy = (work[-1]['x'], work[-1]['y'])

    n_fill = sum(1 for p in all_pts if p['type'] == 'fill')
    stats = {'n_pt': len(points), 'n_seg': len(segs), 'n_fill': n_fill}
    return all_pts, stats


def rebuild_car_for_round(data_root: str | Path, round_spec: RoundSpec,
                          frame: LocalFrame = DEFAULT_FRAME,
                          smooth: bool = True) -> tuple[list[dict], list[dict], dict]:
    """对某一轮做完整车重建，返回 (raw_points, all_pts, stats)。

    raw_points: 筛出的车原始观测点（含 x/y/freq/t_ms）。
    all_pts:    重建轨迹点（obs/smooth/fill）。
    """
    car_freqs = CAR_FREQS.get(round_spec.name)
    if not car_freqs:
        return [], [], {'n_pt': 0, 'n_seg': 0, 'n_fill': 0}
    loc_dir = _loc_rst_dir_of(round_spec.day, data_root)
    raw = load_car_points(loc_dir, round_spec, car_freqs, frame)
    all_pts, stats = rebuild_car(raw, smooth=smooth)
    return raw, all_pts, stats
