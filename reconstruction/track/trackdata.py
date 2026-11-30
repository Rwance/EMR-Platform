"""TrackData 二进制解析 + 轮次定义 + 数据根目录（均参数化）。

TrackData 二进制布局（依据源4随附协议实测，96 字节文件头 + 每条记录 68 字节）：
  偏移（字节）  类型      含义
  头 96 字节    保留      文件头（设备端轨迹元信息，此处跳过）
  记录 [0:8]   quint64   毫秒时间戳（UTC epoch ms）
  记录 [8:16]  quint64   源ID（srcid，不能作为身份标签）
  记录 [16:24] quint64   频率 Hz
  记录 [28:32] qint32    经度（1e6 度）
  记录 [32:36] qint32    纬度（1e6 度）
  记录 [40:48] double    速度（m/s，字段不用于切段）
  记录 [48:56] double    方位角

注意：
  - TrackData 是设备端已生成的轨迹结果，srcid 混机、频点分时复用，二者均不可作身份。
  - 此处仅做解析与坐标转换，不重新交会定位。

轮次定义（10 轮，采集方案权威）：
  名称, 日期, 起(h,m), 止(h,m)。时间按 UTC 读（epoch ms）。
"""
from __future__ import annotations

import glob
import os
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .coords import LocalFrame, DEFAULT_FRAME

# TrackData 二进制布局常量（字节偏移，0 起始）。
HEADER_BYTES = 96
RECORD_BYTES = 68
REC_TS = (0, 8)          # 毫秒时间戳
REC_SRCID = (8, 16)      # 源ID
REC_FREQ = (16, 24)      # 频率 Hz
REC_LON = (28, 32)       # 经度 1e6 度
REC_LAT = (32, 36)       # 纬度 1e6 度
REC_SPEED = (40, 48)     # 速度 m/s
REC_AZ = (48, 56)        # 方位角


@dataclass(frozen=True)
class RoundSpec:
    """一轮采集方案定义：名称、日期、起止时刻（UTC）。"""
    name: str
    day: int          # 形如 20260829
    h0: int
    m0: int
    h1: int
    m1: int

    def time_range_ms(self) -> tuple[int, int]:
        """返回 [t0_ms, t1_ms) 的 UTC 毫秒时间戳区间。"""
        t0 = ts_utc_ms(self.day, self.h0, self.m0)
        t1 = ts_utc_ms(self.day, self.h1, self.m1)
        return t0, t1


def ts_utc_ms(day: int, hour: int, minute: int) -> int:
    """UTC 读时间戳（毫秒）。day 形如 20260829。"""
    dt = datetime(day // 10000, (day // 100) % 100, day % 100,
                  hour, minute, 0, tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


# 10 轮定义（名称, 日期, 起h, 起m, 止h, 止m）。时间 = 采集方案发射时段。
ROUNDS: tuple[RoundSpec, ...] = (
    RoundSpec('27-下午一', 20260827, 17, 10, 17, 25),
    RoundSpec('27-晚上二', 20260827, 18, 55, 19, 10),
    RoundSpec('28-上午一', 20260828, 8, 55, 9, 10),
    RoundSpec('28-上午二', 20260828, 10, 15, 10, 30),
    RoundSpec('28-下午一', 20260828, 14, 45, 15, 0),
    RoundSpec('28-下午二', 20260828, 16, 5, 16, 20),
    RoundSpec('28-下午三', 20260828, 16, 55, 17, 10),
    RoundSpec('29-上午一', 20260829, 8, 30, 8, 45),
    RoundSpec('29-上午二', 20260829, 9, 15, 9, 30),
    RoundSpec('29-上午三', 20260829, 9, 55, 10, 10),
)


def parse_trackdata(path: str | Path, frame: LocalFrame = DEFAULT_FRAME) -> list[dict]:
    """解析单个 .TrackData 文件，返回记录列表。

    每条记录含 t_ms / srcid / freq(MHz) / lon / lat / x / y / speed / az。
    文件头 96 字节后按 68 字节步进读取，不足一完整记录时停止。
    """
    data = Path(path).read_bytes()
    if len(data) < HEADER_BYTES + RECORD_BYTES:
        return []
    body = data[HEADER_BYTES:]
    count = len(body) // RECORD_BYTES
    out: list[dict] = []
    for i in range(count):
        chunk = body[i * RECORD_BYTES:(i + 1) * RECORD_BYTES]
        ts = struct.unpack('<Q', chunk[REC_TS[0]:REC_TS[1]])[0]
        srcid = struct.unpack('<Q', chunk[REC_SRCID[0]:REC_SRCID[1]])[0]
        freq = struct.unpack('<Q', chunk[REC_FREQ[0]:REC_FREQ[1]])[0]
        lon = struct.unpack('<i', chunk[REC_LON[0]:REC_LON[1]])[0] / 1e6
        lat = struct.unpack('<i', chunk[REC_LAT[0]:REC_LAT[1]])[0] / 1e6
        speed = struct.unpack('<d', chunk[REC_SPEED[0]:REC_SPEED[1]])[0]
        az = struct.unpack('<d', chunk[REC_AZ[0]:REC_AZ[1]])[0]
        x, y = frame.to_xy(lon, lat)
        out.append({
            't_ms': ts, 'srcid': srcid, 'freq': freq / 1e6,
            'lon': lon, 'lat': lat, 'x': x, 'y': y,
            'speed': speed, 'az': az,
        })
    return out


def load_trackdata(track_rst_dir: str | Path,
                   frame: LocalFrame = DEFAULT_FRAME) -> list[dict]:
    """加载某天的 TrackRst 根目录下全部 .TrackData 记录（不做频率清洗）。

    参数 track_rst_dir 指向含 <srcid>/ 子目录、每个子目录内 *.TrackData 的根目录。
    """
    base = Path(track_rst_dir)
    pts: list[dict] = []
    if not base.is_dir():
        return pts
    for fp in glob.glob(os.path.join(str(base), '*', '*.TrackData')):
        pts.extend(parse_trackdata(fp, frame))
    return pts


def load_round(track_rst_dir: str | Path, round_spec: RoundSpec,
               frame: LocalFrame = DEFAULT_FRAME) -> list[dict]:
    """加载某一轮时间窗内的全部 TrackData 记录（含 x/y/freq 字段）。"""
    t0, t1 = round_spec.time_range_ms()
    pts = load_trackdata(track_rst_dir, frame)
    return [p for p in pts if t0 <= p['t_ms'] < t1]
