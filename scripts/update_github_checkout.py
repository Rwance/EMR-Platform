"""校验源码发布清单并更新独立Git克隆；默认仅列计划，--apply才改文件，不提交或推送。

只同步清单指定的源码目录及根文件。用户数据、环境、部署配置和.git不在管理范围。
必须在干净的Git工作树中操作，防止覆盖其他开发者尚未提交的改动。
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path, PurePosixPath

ALLOWED_ROOTS=('backend/','runtime/','data/emr_data/','data/processing/','reconstruction/',
               'recognition/','prediction/','config/','configs/','ui/','frontend/','tests/','docs/','scripts/','licenses/')
ALLOWED_ROOT_FILES={'README.md','run_platform.py','pyproject.toml','requirements-lock.txt','.gitignore',
                    'deployment.example.json','data/README.md','release_manifest.json'}


def git(root: Path, *arguments: str) -> str:
    """只在指定克隆调用Git，命令参数不经过shell，不修改全局设置。"""
    return subprocess.check_output(['git','-C',str(root),*arguments],text=True,encoding='utf-8').strip()


def digest(path: Path) -> str:
    hasher=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            hasher.update(block)
    return hasher.hexdigest()


def safe_path(root: Path, relative: str) -> Path:
    """拒绝越界及目录联接；即使联接指向仓库内部，也不经别名改动源文件。"""
    parts=PurePosixPath(relative)
    if parts.is_absolute() or '..' in parts.parts or '\\' in relative or ':' in relative:
        raise ValueError('非法清单路径：'+relative)
    target=root.joinpath(*parts.parts)
    for current in (target,*target.parents):
        if current==root:
            break
        if current.exists() and (current.is_symlink() or getattr(current.stat(),'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0)):
            raise ValueError('路径含联接/符号链接，请使用全新Git克隆：'+str(current))
    if not target.resolve().is_relative_to(root):
        raise ValueError('路径超出仓库：'+relative)
    return target


def plan(source: Path, checkout: Path) -> dict:
    """校验发布成员、Git根与干净状态，返回精确新增/替换/删除计划。"""
    source,checkout=source.resolve(),checkout.resolve()
    if source==checkout or source.is_relative_to(checkout) or checkout.is_relative_to(source):
        raise ValueError('源码包与Git克隆必须使用互不包含的独立目录')
    if Path(git(checkout,'rev-parse','--show-toplevel')).resolve()!=checkout:
        raise ValueError('--checkout必须是Git仓库根目录')
    if git(checkout,'status','--porcelain','--untracked-files=normal'):
        raise ValueError('Git工作树不干净，请先提交/另存改动，再预览更新；不自动清理用户改动')
    manifest=json.loads((source/'release_manifest.json').read_text(encoding='utf-8'))
    if manifest.get('format')!='emr-github-source-v1':
        raise ValueError('不是本平台已校验源码包')
    files=manifest['files']
    if set(manifest['managed_roots'])-set(ALLOWED_ROOTS):
        raise ValueError('发布清单要求了未授权的源码管理目录')
    for name,expected in files.items():
        if name not in ALLOWED_ROOT_FILES and not name.startswith(ALLOWED_ROOTS):
            raise ValueError('发布文件不属于平台源码白名单：'+name)
        path=safe_path(source,name)
        if not path.is_file() or digest(path)!=expected:
            raise ValueError('源码清单校验失败：'+name)
    incoming=set(files)|{'release_manifest.json'}
    tracked=set(git(checkout,'ls-files','-z').split('\0'))-{''}
    roots=tuple(manifest['managed_roots']);root_files=set(manifest['managed_root_files'])
    if any(name not in ALLOWED_ROOT_FILES and not name.startswith(ALLOWED_ROOTS) for name in root_files):
        raise ValueError('清单含未授权的根文件管理范围')
    removed=sorted(name for name in tracked-incoming if name.startswith(roots) or name in root_files)
    added,changed=[],[]
    for name in sorted(incoming):
        destination=safe_path(checkout,name)
        if not destination.exists():
            added.append(name)
        elif digest(destination)!=digest(safe_path(source,name)):
            if name not in tracked:
                raise ValueError('存在未跟踪的同名文件，拒绝覆盖：'+name)
            changed.append(name)
    for name in removed:
        safe_path(checkout,name)
    return {'source':str(source),'checkout':str(checkout),'head':git(checkout,'rev-parse','HEAD'),
            'added':added,'changed':changed,'removed':removed,'preserved':'未管理目录、未跟踪文件、运行数据、.venv和deployment.json不清理'}


def update(source: Path, checkout: Path, apply: bool = False) -> dict:
    """默认只预览；应用前所有成员已通过校验，源码写入采用同目录临时文件替换。"""
    result=plan(source,checkout)
    if not apply:
        return result
    source,checkout=source.resolve(),checkout.resolve()
    for name in result['added']+result['changed']:
        destination=safe_path(checkout,name)
        destination.parent.mkdir(parents=True,exist_ok=True)
        temporary=destination.with_name(destination.name+'.release-pending')
        if temporary.exists():
            raise ValueError('存在未处理的发布中间文件：'+str(temporary))
        shutil.copyfile(safe_path(source,name),temporary)
        os.replace(temporary,destination)
    for name in result['removed']:
        safe_path(checkout,name).unlink()
    result['applied']=True
    result['next']='运行测试，git diff检查后自行commit/push；本工具没有提交或推送'
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='默认预览新版源码对旧Git克隆的更新计划')
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--checkout',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    arguments=parser.parse_args()
    print(json.dumps(update(arguments.source,arguments.checkout,arguments.apply),ensure_ascii=False,indent=2))
