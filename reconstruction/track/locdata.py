"""LocDetailData 二进制解析（数据源4 交会定位结果明细）。

协议依据：数据源4 随附协议「定位结果协议格式」。

每条记录 272 字节 = LocationResultFileData(72B) + MonitorDeviceFileData[5](200B)。

LocationResultFileData（72B）:
  locationTime  qint64   毫秒时间戳（UTC epoch ms）
  syncHead      qint32   同步头 202602
  templateID    qint64   模板 ID（不能作为身份标签）
  centerFreqHz  qint64   中心频率 Hz
  bandwidthHz   qint32   带宽 Hz
  locationCount quint32  定位次数（0 = 无效点）
  scoutSpotID   char[11]
  longitude     qint32   0.000001° WGS-84
  latitude      qint32   0.000001°
  altitude      qint32   米
  speed         quint32  0.01 m/s
  reserve       char[9]

MonitorDeviceFileData（每设备 40B）:
  deviceID      qint32
  longitude     qint32
  latitude      qint32
  altitude      qint32
  centerFreqHz  qint64
  bandwidthHz   qint32
  direct        quint16  0.01° 方位角 0~36000
  level         qint16   0.01 dBμV
  timeStamp     quint16  毫秒（相对数据时间）
  takeCross     quint8   0 未参与 / 1 参与 / 2 测高俯仰
  reserve       char[5]

本模块只解析二进制、不做任何关联/轨迹，独立于算法。
与 trackdata.py（TrackData）不同：LocDetailData 是测向交会出的定位结果，
携带中心频率（centerFreqHz），是筛选车 RTK33（按频点）的唯一数据源——
TrackData 中无车。
"""
from __future__ import annotations

import struct
from pathlib import Path

_LOC = struct.Struct('<q i q q i I 11s i i i I 9s')
_DEV = struct.Struct('<i i i i q i H h H B 5s')
RECORD_SIZE = _LOC.size + _DEV.size * 5  # 272


def parse_locdetail(path: str | Path) -> list[dict]:
    """解析单个 LocDetailData 文件，返回记录列表。

    每条记录 dict:
      t_ms, syncHead, templateID, centerFreqHz, bandwidthHz,
      locationCount, scoutSpotID, lon, lat, alt, speed,
      devices: list[dict]（5 个，含 deviceID/direct/takeCross/centerFreqHz 等）
    """
    data = Path(path).read_bytes()
    n = len(data) // RECORD_SIZE
    recs: list[dict] = []
    for i in range(n):
        base = i * RECORD_SIZE
        (t_ms, sync_head, template_id, center_freq, bandwidth,
         location_count, spot_id, lon, lat, alt, speed, _reserve) = _LOC.unpack_from(data, base)
        devices: list[dict] = []
        for j in range(5):
            off = base + _LOC.size + j * _DEV.size
            (device_id, dlon, dlat, dalt, dcf, dbw,
             direct, level, dts, take_cross, _dreserve) = _DEV.unpack_from(data, off)
            devices.append({
                'deviceID': device_id,
                'lon': dlon, 'lat': dlat, 'alt': dalt,
                'centerFreqHz': dcf, 'bandwidthHz': dbw,
                'direct': direct, 'level': level,
                'timeStamp': dts, 'takeCross': take_cross,
            })
        recs.append({
            't_ms': t_ms,
            'syncHead': sync_head,
            'templateID': template_id,
            'centerFreqHz': center_freq,
            'bandwidthHz': bandwidth,
            'locationCount': location_count,
            'scoutSpotID': spot_id,
            'lon': lon, 'lat': lat, 'alt': alt, 'speed': speed,
            'devices': devices,
        })
    return recs


def valid_records(recs: list[dict]) -> list[dict]:
    """过滤：locationCount > 0 的有效定位点（无效点 locationCount=0）。"""
    return [r for r in recs if r['locationCount'] > 0]
