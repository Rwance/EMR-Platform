"""只读核查现有场强版本、冻结产物校验和及正式评估缺口，输出JSON/CSV与报告。

输入本地真实API和其锁定结果目录，不重算、不上传、不创建参考或任务；不扫描原始IQ。
报告中的满分条件仅对应规范2.2.1逐点计分，不代替现场验证和组委会验收。
"""
import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from urllib.request import urlopen

from emr.calculation.field_acceptance import audit_field_acceptance
from emr.common import BUILD_ID, digest, read_json, utcnow, write_json
from emr.workbench.contracts import settings


def verify_frozen_artifacts(result_folder: Path) -> dict:
    """校验发布清单及派生数组，输出逐文件失败原因；不读取200GB原始资料。方案第8章。"""
    manifest_path = result_folder / 'artifact_manifest.json'
    if not manifest_path.is_file():
        return {'verified': False, 'reason': '缺少冻结产物清单', 'checked_count': 0, 'failures': []}
    manifest = read_json(manifest_path)
    failures = []
    checked_count = 0
    for base, entries in ((result_folder, manifest.get('files', {})),
                          (result_folder.parent.parent, manifest.get('external_files', {}))):
        for relative_path, expected_checksum in entries.items():
            file_path = (base / relative_path).resolve()
            if not file_path.is_relative_to(base.resolve()):
                failures.append({'path': relative_path, 'reason': '清单路径超出结果根目录'})
                continue
            try:
                actual_checksum = digest(file_path)
                checked_count += 1
                if actual_checksum != expected_checksum:
                    failures.append({'path': relative_path, 'reason': 'SHA256不一致'})
            except OSError as error:
                failures.append({'path': relative_path, 'reason': str(error)})
    result_is_locked = 'result.json' in manifest.get('files', {})
    return {'verified': result_is_locked and not failures, 'checked_count': checked_count,
            'result_json_listed': result_is_locked, 'manifest_sha256': digest(manifest_path),
            'failures': failures, 'scope': '冻结结果与派生文件；不代表原件完整校准或真实精度验证'}


def audit_existing_run(run: dict, output: Path) -> dict:
    """核查唯一已发布版本，保留原运行ID和配置哈希；输出不写回原结果。方案第8、9章。"""
    folder = Path(run['result_path'])
    result = read_json(folder / 'result.json')
    integrity = verify_frozen_artifacts(folder)
    audit = audit_field_acceptance(result)
    if result.get('metadata', {}).get('run_id') != run['id']:
        integrity['verified'] = False
        integrity['failures'].append({'path': 'result.json', 'reason': '运行ID与API索引不一致'})
    if not integrity['verified']:
        audit['assessment_status'] = 'blocked_artifact_integrity'
        audit['ready_for_formal_evaluation'] = False
        audit['full_credit_achieved'] = None
        audit['score_out_of_ten'] = None
        audit['blocking_check_ids'].append('frozen_artifact_integrity')
    configuration = result.get('metadata', {}).get('configuration', {})
    report = {
        'run_id': run['id'], 'name': run.get('config', {}).get('name'), 'compute_status': run['status'],
        'configuration_sha256': result.get('metadata', {}).get('config_hash'),
        'result_sha256': digest(folder / 'result.json'), 'integrity': integrity, 'formal_acceptance': audit,
        'readiness': result.get('readiness', {}), 'height_readiness': result.get('height_readiness', {}),
        'scoring_status': result.get('scoring', {}).get('score_status'),
        'reference_file_ids': configuration.get('reference_file_ids', []),
        'slices': [{key: item.get(key) for key in (
            'slice_id', 'time_ns', 'frequency_hz', 'unit', 'shape', 'grid_size_m', 'temporal_basis',
            'spatial_height_verified', 'calibration_basis', 'unique_measurement_points',
            'measurement_supported_fraction', 'model_extrapolated_fraction', 'quality',
        )} for item in result.get('slices', [])],
    }
    write_json(output / 'runs' / (run['id'] + '.json'), report)
    return report


def write_readable_report(output: Path, summary: dict, reports: list[dict]) -> None:
    """生成人工可读结论及逐项CSV；没有参考不输出0分或“验收通过”。规范2.2.1。"""
    lines = [
        '# 现有真实场强版本正式验收检查', '',
        '本次检查不重算场图、不修改已发布数据。规范规定5格×10个分钟起点，共50点；'
        '误差≤3dB计0.2、≤6dB计0.1，否则0，缺失不从分母删除。规范未给独立通过分数线。', '',
        f"检查版本：{len(reports)}；冻结文件校验通过：{summary['integrity_verified_run_count']}；"
        f"具备正式评估条件：{summary['ready_for_formal_evaluation_count']}；"
        f"达到50点满分条件：{summary['full_credit_achieved_count']}。", '',
        '无完整独立参考时，实际误差、10分分项成绩及是否达标均未验证。'
        '既有工程估计、训练点残差和三维展示不能替代正式验收。', '',
        '|运行版本|计算状态|正式评估状态|独立参考条数|', '|---|---|---|---|',
    ]
    for report in reports:
        audit = report['formal_acceptance']
        lines.append(f"|{report['run_id']}|{report['compute_status']}|{audit['assessment_status']}|{audit['provided_reference_count']}|")
    lines.extend(['', '逐版本原因见runs目录；gate_checks.csv包含所有缺口与已满足项。', '',
                  '检查范围：冻结结果与清单完整性、任务/校准/时间/高度/50点参考的元数据准入。'
                  '来源声明需要实际文件支撑，校准真实性和现场精度仍由独立数据验证。'])
    (output / 'formal_acceptance_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    with (output / 'gate_checks.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=['run_id', 'name', 'check_id', 'satisfied', 'reason'])
        writer.writeheader()
        for report in reports:
            for check in report['formal_acceptance']['checks']:
                writer.writerow({'run_id': report['run_id'], 'name': report['name'], **check})


def main() -> int:
    """CLI入口：API只读，输出至独立报告目录；--fail-if-blocked为验收流程提供退出码。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8768/api')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--run-id', action='append', default=[])
    parser.add_argument('--timeout-seconds', type=float, default=30., help='只读HTTP超时，不是计算或比赛参数')
    parser.add_argument('--fail-if-blocked', action='store_true')
    arguments = parser.parse_args()
    with urlopen(arguments.api.rstrip('/') + '/compute/runs?task_kind=field', timeout=arguments.timeout_seconds) as response:
        runs = json.load(response)
    selected = [run for run in runs if not arguments.run_id or run['id'] in arguments.run_id]
    unknown = set(arguments.run_id) - {run['id'] for run in selected}
    if unknown:
        raise ValueError('API中没有这些场强运行版本：' + ','.join(sorted(unknown)))
    arguments.output.mkdir(parents=True, exist_ok=True)
    write_json(arguments.output / 'audit_policy.json', {
        'rules': settings()['rules'], 'calculation_parameters': settings()['algorithm']['calculation'],
        'rules_basis': 'current_verified_competition_rules',
        'scope': '按本次核实规范检查历史版本适用性，不改写原版本规则、得分或数据',
    })
    reports = [audit_existing_run(run, arguments.output) for run in selected if run['status'] in ('succeeded', 'partial')]
    summary = {
        'created_utc': utcnow(), 'auditor_build_id': BUILD_ID, 'api': arguments.api,
        'published_run_count': len(reports), 'unpublished_run_count': len(selected) - len(reports),
        'integrity_verified_run_count': sum(report['integrity']['verified'] for report in reports),
        'checked_file_count': sum(report['integrity']['checked_count'] for report in reports),
        'ready_for_formal_evaluation_count': sum(report['formal_acceptance']['ready_for_formal_evaluation'] for report in reports),
        'full_credit_achieved_count': sum(report['formal_acceptance']['full_credit_achieved'] is True for report in reports),
        'blocked_gate_counts': dict(Counter(gate for report in reports for gate in report['formal_acceptance']['blocking_check_ids'])),
        'official_acceptance_passed': None, 'scope': '只读软件准入和冻结产物检查，不是实际50点精度验证',
    }
    write_json(arguments.output / 'summary.json', summary)
    write_readable_report(arguments.output, summary, reports)
    write_json(arguments.output / 'report_checksums.json', {
        file.relative_to(arguments.output).as_posix(): digest(file)
        for file in arguments.output.rglob('*') if file.is_file() and file.name != 'report_checksums.json'
    })
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    blocked = not reports or summary['ready_for_formal_evaluation_count'] != len(reports)
    return 2 if arguments.fail_if_blocked and blocked else 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
