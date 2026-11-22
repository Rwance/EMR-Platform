"""生成GitHub源码交付：只选择平台源码/锁文件/许可/必要文档，不遍历监测数据、环境和缓存。

输出新的EMR-Platform目录、逐文件SHA清单和ZIP；目标已存在则拒绝覆盖。
不包含编译后的ui/dist，首次安装按README构建；不发布到远端。
"""
from __future__ import annotations
import argparse
import hashlib
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
SOURCE_DIRECTORIES = (
    'backend', 'runtime', 'data/emr_data', 'data/processing', 'reconstruction',
    'recognition', 'prediction', 'config', 'configs', 'ui/src', 'ui/public', 'ui/tools', 'tests', 'licenses',
)
DOCUMENTS = ('docs/AGENTS_Python.md','docs/input_format.md','docs/stage_ui_contract.md')
SCRIPTS = ('install.ps1','score_export.py','audit_formal_field_acceptance.py',
           'build_github_release.py','update_github_checkout.py')
ROOT_FILES = ('README.md','run_platform.py','pyproject.toml','requirements-lock.txt','.gitignore',
              'deployment.example.json','data/README.md','ui/README.md','ui/AGENTS.md',
              'ui/package.json','ui/package-lock.json','ui/index.html','ui/vite.config.ts',
              'ui/tsconfig.json','ui/tsconfig.reconstruction.json','ui/tsconfig.recognition.json','ui/tsconfig.prediction.json')
MANAGED_ROOTS = ('backend/','runtime/','data/emr_data/','data/processing/','reconstruction/',
                 'recognition/','prediction/','config/','configs/','ui/','frontend/','tests/','docs/','scripts/','licenses/')
EXCLUDED_PARTS = {'__pycache__','node_modules','.venv','.git','.pytest_cache','dist','dist-modules'}


def checksum(path: Path) -> str:
    """按块计算文件SHA256；不将整个文件读入内存。"""
    hasher=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            hasher.update(block)
    return hasher.hexdigest()


def selected_files(project: Path) -> list[Path]:
    """严格源码白名单；data只选择两个代码子目录，安装元数据与字节码不入包。"""
    selected={project/name for name in (*ROOT_FILES,*DOCUMENTS)}
    selected.update(project/'scripts'/name for name in SCRIPTS)
    for directory in SOURCE_DIRECTORIES:
        for path in (project/directory).rglob('*'):
            if not path.is_file():
                continue
            relative=path.relative_to(project)
            if any(part in EXCLUDED_PARTS or part.endswith('.egg-info') for part in relative.parts):
                continue
            if path.suffix.lower() in ('.pyc','.pyo','.sqlite','.db','.iq','.shr','.wav','.dp','.trackdata','.locdetaildata'):
                continue
            if path.is_symlink():
                raise ValueError('源码白名单内存在符号链接，请先核查：'+str(relative))
            selected.add(path)
    absent=[str(path.relative_to(project)) for path in selected if not path.is_file()]
    if absent:
        raise FileNotFoundError('缺少发布文件：'+', '.join(absent))
    return sorted(selected)


def build(output: Path, project: Path = PROJECT) -> dict:
    """创建全新发布目录并校验ZIP回读；不修改工作区或用户原件。"""
    output=output.resolve()
    if output.exists():
        raise FileExistsError('发布目录已存在，拒绝覆盖：'+str(output))
    sources=selected_files(project)
    folder=output/'EMR-Platform'
    folder.mkdir(parents=True)
    for source in sources:
        target=folder/source.relative_to(project)
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
    files={path.relative_to(folder).as_posix():checksum(path) for path in folder.rglob('*') if path.is_file()}
    manifest={'format':'emr-github-source-v1','created_utc':datetime.now(timezone.utc).isoformat(),
              'files':files,'managed_roots':MANAGED_ROOTS,'managed_root_files':(*ROOT_FILES,'release_manifest.json'),
              'contains_raw_monitoring_data':False,'contains_dependencies':False,'requires_frontend_build':True}
    (folder/'release_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=output/'EMR-Platform_GitHub_Source_20261121.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as package:
        for path in folder.rglob('*'):
            if path.is_file():
                package.write(path,'EMR-Platform/'+path.relative_to(folder).as_posix())
    with zipfile.ZipFile(archive) as package:
        if package.testzip() is not None:
            raise ValueError('源码ZIP回读失败')
        for name,expected in files.items():
            if hashlib.sha256(package.read('EMR-Platform/'+name)).hexdigest()!=expected:
                raise ValueError('ZIP成员校验失败：'+name)
    shutil.copyfile(folder/'README.md',output/'平台代码结构与操作手册.md')
    result={'files':len(files)+1,'archive':str(archive),'archive_bytes':archive.stat().st_size,'archive_sha256':checksum(archive)}
    (output/'checksums.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='生成不含用户数据/依赖的GitHub源码包')
    parser.add_argument('--output',type=Path,required=True)
    print(json.dumps(build(parser.parse_args().output),ensure_ascii=False,indent=2))
