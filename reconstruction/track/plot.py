"""十宫格 / 四宫格出图。

产出：
  - 42/52/54 各一张十宫格（10 轮）。
  - 43 一张四宫格（43 号出现的 4 轮）。

配色：灰=原始段，蓝=观测点，红x=匀速补点，绿△/绿线=拟合形状。
"""
from __future__ import annotations

import os
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

matplotlib.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei']
matplotlib.rcParams['axes.unicode_minus'] = False

from .regions import R43_XMIN, R43_XMAX, R43_YMIN, R43_YMAX
from .rebuild_43 import R43_ROUND_NAMES


def plot_grid_10(kind: str, round_names, results, out_path: str | Path) -> None:
    """results: list of dict(segments, points)，按轮对齐 round_names。"""
    fig, axes = plt.subplots(2, 5, figsize=(24, 10))
    axes = axes.ravel()
    for i, name in enumerate(round_names):
        ax = axes[i]
        r = results[i]
        ax.plot([R43_XMIN, R43_XMAX, R43_XMAX, R43_XMIN, R43_XMIN],
                [R43_YMIN, R43_YMIN, R43_YMAX, R43_YMAX, R43_YMIN],
                '--', color='orange', lw=0.8, alpha=0.5)
        if r is None or not r['segments']:
            ax.set_title(f'{name}\n(无)', fontsize=8)
            ax.set_aspect('equal')
            ax.tick_params(labelsize=6)
            continue
        for seg in r['segments']:
            xs = [p['x'] for p in seg]
            ys = [p['y'] for p in seg]
            ax.plot(xs, ys, '-', lw=0.6, color='lightgray', alpha=0.6)
        if r['points']:
            for p in r['points']:
                if p['type'] == 'obs':
                    ax.scatter(p['x'], p['y'], s=8, c='steelblue', alpha=0.7, zorder=3)
                else:
                    ax.scatter(p['x'], p['y'], s=12, c='crimson', marker='x', zorder=4)
            pts_s = sorted(r['points'], key=lambda p: p['t_ms'])
            ax.plot([p['x'] for p in pts_s], [p['y'] for p in pts_s],
                    '-', lw=1.0, color='darkblue', alpha=0.5, zorder=2)
        nseg = len(r['segments'])
        nfill = sum(1 for p in r['points'] if p['type'] == 'fill')
        ax.set_title(f'{name}\n{nseg}段 补{nfill}点', fontsize=8)
        ax.set_aspect('equal')
        ax.tick_params(labelsize=6)
    fig.suptitle(f'{kind} 号轨迹重建(十轮)：灰=原始段 蓝=观测 红x=匀速补点', fontsize=13)
    plt.tight_layout(rect=[0, 0, 1, 0.96])
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(str(out_path), dpi=120, bbox_inches='tight')
    plt.close(fig)


def plot_grid_car(round_names, results, out_path: str | Path) -> None:
    """车 RTK33 十宫格出图。

    results: list[dict]，按轮对齐 round_names，每项含：
      raw_points 车原始观测点（含 x/y）
      all_pts    重建轨迹点（type ∈ {'smooth','fill'}）
      stats      统计信息
    """
    fig, axes = plt.subplots(2, 5, figsize=(24, 10))
    axes = axes.ravel()
    for i, name in enumerate(round_names):
        ax = axes[i]
        r = results[i]
        if r is None or not r['raw_points']:
            ax.set_title(f'{name}\n(无车)', fontsize=8)
            ax.set_aspect('equal')
            ax.tick_params(labelsize=6)
            continue
        # 原始观测点（灰，细连线）
        raw = sorted(r['raw_points'], key=lambda p: p['t_ms'])
        ax.plot([p['x'] for p in raw], [p['y'] for p in raw],
                '-', lw=0.6, color='lightgray', alpha=0.7)
        ax.scatter([p['x'] for p in raw], [p['y'] for p in raw],
                   s=8, c='steelblue', alpha=0.5, zorder=3)
        # 重建轨迹（平滑点 + 补点）
        if r['all_pts']:
            pts_s = sorted(r['all_pts'], key=lambda p: p['t_ms'])
            smooth = [p for p in pts_s if p['type'] == 'smooth']
            fill = [p for p in pts_s if p['type'] == 'fill']
            if smooth:
                ax.plot([p['x'] for p in smooth], [p['y'] for p in smooth],
                        '-', lw=1.2, color='darkblue', alpha=0.8, zorder=4)
            if fill:
                ax.scatter([p['x'] for p in fill], [p['y'] for p in fill],
                           s=12, c='crimson', marker='x', zorder=5)
        st = r['stats']
        ax.set_title(f'{name}\n{st["n_seg"]}段 平滑+补{st["n_fill"]}点', fontsize=8)
        ax.set_aspect('equal')
        ax.tick_params(labelsize=6)
    fig.suptitle('车RTK33 轨迹重建(十轮)：灰=原始观测 蓝=Welch平滑 红x=匀速补点', fontsize=13)
    plt.tight_layout(rect=[0, 0, 1, 0.96])
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(str(out_path), dpi=120, bbox_inches='tight')
    plt.close(fig)


def plot_grid_43(results, out_path: str | Path) -> None:
    """results: dict[round_name] -> 重建结果。"""
    fig, axes = plt.subplots(1, 4, figsize=(24, 6))
    axes = axes.ravel()
    for i, name in enumerate(R43_ROUND_NAMES):
        res = results.get(name)
        ax = axes[i]
        ax.plot([R43_XMIN, R43_XMAX, R43_XMAX, R43_XMIN, R43_XMIN],
                [R43_YMIN, R43_YMIN, R43_YMAX, R43_YMAX, R43_YMIN],
                '--', color='orange', lw=1.2)
        if res is None:
            ax.set_title(f'{name} (无数据)', fontsize=10)
            ax.set_aspect('equal')
            continue
        obs = res['obs']
        fill = res['fill']
        verts = res['verts']
        ox = [p['x'] for p in obs]
        oy = [p['y'] for p in obs]
        ax.plot(ox, oy, '-', lw=0.8, color='gray', alpha=0.5)
        ax.scatter(ox, oy, s=12, c='steelblue', alpha=0.7, label='观测', zorder=3)
        if fill:
            ax.scatter([p['x'] for p in fill], [p['y'] for p in fill],
                       s=18, c='crimson', marker='x', label='补点', zorder=4)
        V = np.vstack([verts, verts[0]])
        mode = res.get('mode', 'rect')
        label = '拟合矩形' if mode == 'rect' else '拐点轮廓'
        ax.plot(V[:, 0], V[:, 1], '-', lw=2.0, color='green', label=label, zorder=5)
        st = res['stats']
        ax.set_title(f'{name}[{mode}]\n观测{st["n_obs"]}点 补{st["n_fill"]}点 '
                     f'v={st["v_avg"]:.1f}m/s 约{st["n_laps"]:.1f}圈', fontsize=9)
        ax.set_aspect('equal')
        ax.legend(fontsize=7, loc='upper left')
    fig.suptitle('43号轨迹重建：灰=观测 红x=补点 绿=封闭形状 橙虚线=区域', fontsize=13)
    plt.tight_layout(rect=[0, 0, 1, 0.97])
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(str(out_path), dpi=130, bbox_inches='tight')
    plt.close(fig)
