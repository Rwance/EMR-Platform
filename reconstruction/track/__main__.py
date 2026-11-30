"""track 子包命令行入口：十轮身份判定 + 42/43/52/54 重建 + 出图。

用法（数据根目录参数化传入）：
  python -m reconstruction.track <TrackRst根目录> [输出目录]

  TrackRst 根目录：含 <srcid>/ 子目录、每个子目录内 *.TrackData 的目录。
  输出目录：可选，默认 <本文件>/output。

示例（29 日）：
  python -m reconstruction.track "E:/研究生文件/电磁竞赛/竞赛数据/数据源4/20260829_测向设备_测向定位数据/data_20260829/20260829/TrackRst"
"""
from __future__ import annotations

import sys
from pathlib import Path

from .trackdata import ROUNDS
from .segmentation import segment_round
from .identity import classify_identity
from .rebuild_43 import rebuild_43, R43_ROUND_NAMES
from .rebuild_52 import rebuild_52
from .rebuild_42_54 import rebuild_42, rebuild_54
from .plot import plot_grid_10, plot_grid_43


def _resolve_track_rst_dir(args) -> dict[str, str]:
    """把命令行 TrackRst 根目录解析成 {round_name: track_rst_dir} 映射。

    支持两种形式：
      1. 单个目录：该目录用于所有轮次（适合只处理某一天）。
      2. 三个目录（按天）：依次为 27 日、28 日、29 日的 TrackRst 根目录。
    """
    if not args:
        raise SystemExit('用法: python -m reconstruction.track <TrackRst根目录...> [输出目录]')
    if len(args) >= 3:
        by_day = {20260827: args[0], 20260828: args[1], 20260829: args[2]}
        return {round_spec.name: by_day[round_spec.day] for round_spec in ROUNDS}
    return {round_spec.name: args[0] for round_spec in ROUNDS}


def run(track_rst_dirs: dict[str, str], out_dir: str | Path) -> None:
    """全量重建 42/43/52/54，输出十宫格/四宫格图。

    track_rst_dirs: {round_name: track_rst_dir}。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    round_names = [round_spec.name for round_spec in ROUNDS]

    kinds = {'42': [], '52': [], '54': []}
    for name in round_names:
        tracks, _, _ = segment_round(track_rst_dirs[name], _spec(name))
        identity = classify_identity(tracks)
        for k in kinds:
            kinds[k].append({'name': name, 'segments': identity['r' + k]})

    for k in ('42', '52', '54'):
        results = []
        for r in kinds[k]:
            segs = r['segments']
            if k == '52':
                pts, _ = rebuild_52(segs)
            elif k == '42':
                pts = rebuild_42(segs)
            else:
                pts = rebuild_54(segs)
            results.append({'segments': segs, 'points': pts})
        print(f'=== {k} 号 ===')
        for name, r in zip(round_names, results):
            if r['segments']:
                nfill = sum(1 for p in r['points'] if p['type'] == 'fill')
                print(f'  {name}: {len(r["segments"])}段 补{nfill}点')
        plot_grid_10(k, round_names, results, out / f'rebuild_{k}_10.png')

    # 43 号（出现的 4 轮）
    results_43 = {}
    for name in R43_ROUND_NAMES:
        tracks, _, _ = segment_round(track_rst_dirs[name], _spec(name))
        results_43[name] = rebuild_43(tracks, name)
    print('=== 43 号 ===')
    for name, res in results_43.items():
        if res:
            st = res['stats']
            print(f'  {name}[{res["mode"]}]: 观测{st["n_obs"]} 补{st["n_fill"]} '
                  f'v={st["v_avg"]:.1f}m/s 约{st["n_laps"]:.1f}圈')
    plot_grid_43(results_43, out / 'rebuild_43.png')


def _spec(name: str):
    for s in ROUNDS:
        if s.name == name:
            return s
    raise KeyError(name)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit('用法: python -m reconstruction.track <TrackRst根目录> [输出目录]')
    track_rst_dirs = _resolve_track_rst_dir(sys.argv[1:])
    out_dir = sys.argv[2] if len(sys.argv) > 2 else str(Path(__file__).parent / 'output')
    run(track_rst_dirs, out_dir)
    print(f'[输出] 图已保存到 {out_dir}')


if __name__ == '__main__':
    main()
