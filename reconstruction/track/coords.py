"""经纬度 <-> 局部 ENU 平面坐标转换。

坐标约定（与工程规范一致）：
  - 局部平面坐标：原点 = 两观测站中点，x 向东、y 向北，单位米。
  - 经纬度：度，轴顺序 (lon, lat)。
  - 参考原点与米/度换算系数均可参数化传入，不硬编码某一场地。

默认参考（随州场地，两站中点）：
  站1 (113.511252, 31.854775)、站2 (113.504970, 31.851204)，
  中点 (113.508111, 31.8529895)。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class LocalFrame:
    """局部平面坐标框架：参考原点和米/度换算系数。

    字段：
      ref_lon, ref_lat 原点经纬度（度）
      m_per_lat        纬度方向每度米数（≈111320）
      m_per_lon        经度方向每度米数（随纬度 cos 缩放）
    """
    ref_lon: float = 113.508111
    ref_lat: float = 31.8529895
    m_per_lat: float = 111320.0
    m_per_lon: float = 111320.0 * float(np.cos(np.deg2rad(31.8529895)))

    def to_xy(self, lon: float, lat: float) -> tuple[float, float]:
        """经纬度（度）-> 局部平面坐标（米，x 东 y 北）。"""
        x = (lon - self.ref_lon) * self.m_per_lon
        y = (lat - self.ref_lat) * self.m_per_lat
        return x, y

    def to_lonlat(self, x: float, y: float) -> tuple[float, float]:
        """局部平面坐标（米）-> 经纬度（度）。"""
        lon = self.ref_lon + x / self.m_per_lon
        lat = self.ref_lat + y / self.m_per_lat
        return lon, lat


# 默认框架（随州场地），供无显式参数时使用。
DEFAULT_FRAME = LocalFrame()
