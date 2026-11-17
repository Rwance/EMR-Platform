"""可复现的合成观测生成器，不读取实测数据，不写平台数据库。

运行：python -m simulation.generate --output-dir simulation/output --seed 42
场强显式保留UNCALIBRATED/ESTIMATED，不能作为实测标定或官方评分参考。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def generate(output_dir: Path, seed: int = 42, duration_s: int = 60) -> dict:
    if not 1 <= duration_s <= 600:
        raise ValueError('duration_s须在1至600之间')
    output_dir = Path(output_dir).resolve()
    # mkdir的排他检查避免覆盖用户手动修改的观测或先前输出。
    output_dir.mkdir(parents=True, exist_ok=False)
    rng = np.random.default_rng(seed)
    start_ns = 1767225600000000000  # 2026-01-01T00:00:00Z
    frequency_hz, bandwidth_hz = 800_000_000, 25_000
    stations = [(100., 100.), (900., 100.), (100., 900.), (900., 900.), (500., 500.)]
    edges = np.linspace(frequency_hz - bandwidth_hz / 2, frequency_hz + bandwidth_hz / 2, 17)
    field, spectrum, locations, field_truth, trajectory_truth, occupancy_truth = [], [], [], [], [], []
    for second in range(duration_s):
        time_ns = start_ns + second * 10**9
        target = np.array([250. + 4. * second, 400. + 80. * np.sin(second / 15.)])
        occupied = second % 20 < 12
        truth_position = {'time_ns': str(time_ns), 'source_id': 'SIM-T1', 'x_m': float(target[0]), 'y_m': float(target[1])}
        trajectory_truth.append(truth_position)
        noisy = target + rng.normal(0., 2., 2)
        locations.append({'record_kind': 'LocationFix', 'observation_id': f'SIM-L-{second}',
                          'time_ns': str(time_ns), 'frequency_hz': frequency_hz,
                          'x_m': float(noisy[0]), 'y_m': float(noisy[1]), 'coordinate_frame': 'ENU',
                          'quality': 64, 'source_type': 'simulation'})
        for index, position in enumerate(stations):
            station = f'SIM-R{index + 1}'
            distance = max(float(np.linalg.norm(np.asarray(position) - target)), 1.)
            true_field = -25. - 20. * np.log10(distance)
            record = {'record_kind': 'FieldObservation', 'observation_id': f'SIM-F-{index}-{second}',
                      'station_id': station, 'time_ns': str(time_ns), 'frequency_hz': frequency_hz,
                      'bandwidth_hz': bandwidth_hz, 'x_m': position[0], 'y_m': position[1],
                      'coordinate_frame': 'ENU', 'height_m': 1.5, 'height_datum': 'SIMULATION_PLANE',
                      'detector': 'RMS', 'polarization': 'SIMULATION_ISOTROPIC', 'unit': 'dBV/m',
                      'value': float(true_field + rng.normal(0., 1.)), 'quality': 68,
                      'source_type': 'simulation', 'calibration_basis': 'simulation_uncalibrated'}
            field.append(record)
            field_truth.append({'observation_id': record['observation_id'], 'value_dbv_per_m': float(true_field)})
            noise = np.full(16, 1e-12)
            psd = noise * (10. if occupied else 1.)
            spectrum.append({'record_kind': 'SpectrumFrame', 'observation_id': f'SIM-S-{index}-{second}',
                             'station_id': station, 'time_ns': str(time_ns), 'end_ns': str(time_ns + 10**9),
                             'frequency_hz': frequency_hz, 'frequency_edges_hz': edges.tolist(),
                             'psd_linear_per_hz': psd.tolist(), 'noise_linear_per_hz': noise.tolist(),
                             'psd_unit': 'W/Hz', 'noise_unit': 'W/Hz', 'quality': 64, 'source_type': 'simulation'})
            occupancy_truth.append({'observation_id': f'SIM-S-{index}-{second}', 'occupied': occupied})
    for name, kind, records in [('field', 'FieldObservation', field), ('spectrum', 'SpectrumFrame', spectrum), ('locations', 'LocationFix', locations)]:
        write_json(output_dir/'observations'/f'{name}.json', {'source_type': 'simulation', 'record_kind': kind, 'records': records})
    write_json(output_dir/'truth'/'reference.json', {'source_type': 'simulation', 'field': field_truth,
                                                  'trajectory': trajectory_truth, 'occupancy': occupancy_truth})
    manifest = {'source_type': 'simulation', 'seed': seed, 'duration_s': duration_s, 'start_ns': str(start_ns),
                'frequency_hz': frequency_hz, 'bandwidth_hz': bandwidth_hz,
                'counts': {'field': len(field), 'spectrum': len(spectrum), 'locations': len(locations)},
                'model': '二维自由空间距离衰减示意；未包含真实建筑、多径、天线标定或设备模型',
                'field_quality': 'ESTIMATED|UNCALIBRATED；实测场强严格模式应拒绝',
                'files': {str(p.relative_to(output_dir).as_posix()): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(output_dir.rglob('*.json'))}}
    write_json(output_dir/'manifest.json', manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--duration-s', type=int, default=60)
    args = parser.parse_args()
    result = generate(args.output_dir, args.seed, args.duration_s)
    print(json.dumps({'output_dir': str(args.output_dir.resolve()), 'source_type': 'simulation', 'counts': result['counts']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
