"""独立回读锁定ZIP和可选参考进行评分；不调用重建器，不将参考写入算法输入。

输出JSON、逐点CSV与Markdown报告。缺参考明确未验证。依据方案第9章。
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np

from emr.common import csv_write, read_json, write_json
from emr.calculation.configuration import parameters
from emr.calculation.scoring import occupancy_score, field_score, trajectory_score, combined_occupancy_credit


def checked_archive(path: Path) -> zipfile.ZipFile:
    """独立流式核对清单及每个ZIP成员SHA；不解压也不打开任何原始输入路径。"""
    archive = zipfile.ZipFile(path)
    try:
        manifest = json.loads(archive.read('manifest.json'))
        if len(archive.namelist()) != len(set(archive.namelist())) or set(archive.namelist()) != {*manifest['files'], 'manifest.json'}:
            raise ValueError('ZIP成员不完整或重复')
        for name, checksum in manifest['files'].items():
            hasher = hashlib.sha256()
            with archive.open(name) as stream:
                for block in iter(lambda: stream.read(parameters()['upload_chunk_bytes']), b''):
                    hasher.update(block)
            if hasher.hexdigest() != checksum:
                raise ValueError('ZIP成员SHA不符：' + name)
        return archive
    except Exception:
        archive.close()
        raise


def evaluate(archive: zipfile.ZipFile, reference: dict | None) -> dict:
    """仅根据导出版本和参考计算；位置m、场强dBV/m，缺失保留评分分母。"""
    result = json.loads(archive.read('result.json'))
    task_kind = result['metadata']['task_kind']
    if reference is None:
        return {'score_status': 'unverified_no_reference', 'run_id': result['metadata']['run_id'], 'task_kind': task_kind,
                'reason': 'ZIP完整性通过；未提供独立参考，不代表真实精度通过', 'official_total_score': None}
    if reference.get('task_kind') != task_kind:
        raise ValueError('参考任务与导出版本不一致')
    if task_kind == 'occupancy':
        from emr.calculation.competition_reference import validate_occupancy_reference
        validate_occupancy_reference(result['metadata']['configuration']['options'], reference)
        scored = occupancy_score([*result['summaries'], *result.get('source_statistics', [])], reference)
        scored['frequency_points'] = evaluate_frequency_points(archive, result, reference)
        scored['combined'] = combined_occupancy_credit(scored, scored['frequency_points'])
    else:
        if reference.get('origin_lon_lat_alt') != result['origin_lon_lat_alt']:
            raise ValueError('参考与输出坐标原点不一致')
        if task_kind == 'field':
            submission=result.get('competition_submission')
            if submission:
                from emr.calculation.competition_reference import validate_field_reference
                validate_field_reference(submission, reference)
            scored = field_score(result['slices'], reference, lambda item: archive_array(archive, item['array_references']['values']))
        else:
            scored = trajectory_score(result['points'], reference, result['metadata']['configuration']['options'])
    return {**scored, 'run_id': result['metadata']['run_id'], 'task_kind': task_kind, 'configuration_hash': result['metadata']['config_hash']}


def archive_array(archive: zipfile.ZipFile, reference: dict) -> np.ndarray:
    """有界读取一个ZIP内.npy，保留原始精度；不做渲染抽样。"""
    information = archive.getinfo(reference['uri'])
    if information.file_size > parameters()['structured_file_maximum_bytes']:
        raise ValueError('评分单数组超过内存预算')
    return np.load(io.BytesIO(archive.read(reference['uri'])), allow_pickle=False)


def evaluate_frequency_points(archive: zipfile.ZipFile, result: dict, reference: dict) -> dict:
    """在原始采样频点逐点比较，频点不匹配计未达，不插值放大评分。"""
    from emr.calculation.frequency_scoring import score_frequency_points
    return score_frequency_points(result,reference,lambda item:archive_array(archive,item))


def main() -> None:
    """Windows命令行入口；写三种报告，失败返回非零，不修改平台数据库。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zip', required=True, type=Path)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    arguments = parser.parse_args()
    with checked_archive(arguments.zip) as archive:
        report = evaluate(archive, read_json(arguments.reference) if arguments.reference else None)
    arguments.output.mkdir(parents=True, exist_ok=True)
    write_json(arguments.output/'evaluation.json', report)
    rows = [{key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value for key, value in row.items()} for row in report.get('rows', [])]
    csv_write(arguments.output/'evaluation.csv', rows)
    (arguments.output/'evaluation.md').write_text('# 独立导出回读报告\n\n状态：'+report['score_status']+'\n\n运行版本：'+report['run_id']+'\n\n逐点指标见evaluation.json及evaluation.csv。软件完整性、真实精度与官方模板分别验收。\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
