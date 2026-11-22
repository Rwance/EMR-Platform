"""发布工具在临时Git仓库验证，不修改现有工程、远端或监测数据。"""
import importlib.util
import json
import subprocess
from pathlib import Path
import pytest


def load(name):
    file=Path(__file__).parents[1]/'scripts'/(name+'.py')
    specification=importlib.util.spec_from_file_location(name,file)
    module=importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def fixture(tmp_path):
    builder=load('build_github_release')
    output=tmp_path/'release'
    builder.build(output)
    checkout=tmp_path/'checkout'
    checkout.mkdir()
    subprocess.run(['git','init','-q',str(checkout)],check=True)
    (checkout/'ui/src').mkdir(parents=True)
    (checkout/'ui/src/OldPage.vue').write_text('old',encoding='utf-8')
    (checkout/'data_active_real').mkdir()
    (checkout/'data_active_real/keep.txt').write_text('user runtime',encoding='utf-8')
    subprocess.run(['git','-C',str(checkout),'add','.'],check=True)
    subprocess.run(['git','-C',str(checkout),'-c','user.name=Release Test','-c','user.email=release-test@example.invalid',
                    'commit','-qm','temporary fixture'],check=True)
    return output/'EMR-Platform',checkout


def test_source_manifest_contains_code_not_monitoring_data_or_dependencies(tmp_path):
    source,_=fixture(tmp_path)
    manifest=json.loads((source/'release_manifest.json').read_text(encoding='utf-8'))
    assert 'data/emr_data/store.py' in manifest['files']
    assert 'ui/src/modules/prediction/Module.vue' in manifest['files']
    assert not any(name.startswith(('data_active_real/','.venv/','frontend/','ui/node_modules/','ui/dist/')) for name in manifest['files'])
    assert not any(name.endswith(('.sqlite','.iq','.shr','.wav')) for name in manifest['files'])


def test_preview_changes_nothing_and_lists_retired_ui_file(tmp_path):
    source,checkout=fixture(tmp_path)
    updater=load('update_github_checkout')
    result=updater.update(source,checkout)
    assert 'ui/src/OldPage.vue' in result['removed']
    assert (checkout/'ui/src/OldPage.vue').exists()
    assert not (checkout/'README.md').exists()


def test_apply_replaces_source_but_preserves_runtime_and_git_history(tmp_path):
    source,checkout=fixture(tmp_path)
    updater=load('update_github_checkout')
    head=updater.git(checkout,'rev-parse','HEAD')
    result=updater.update(source,checkout,True)
    assert result['applied']
    assert not (checkout/'ui/src/OldPage.vue').exists()
    assert (checkout/'run_platform.py').read_bytes()==(source/'run_platform.py').read_bytes()
    assert (checkout/'data_active_real/keep.txt').read_text()=='user runtime'
    assert updater.git(checkout,'rev-parse','HEAD')==head


def test_dirty_checkout_is_rejected_without_removing_user_changes(tmp_path):
    source,checkout=fixture(tmp_path)
    (checkout/'ui/src/OldPage.vue').write_text('uncommitted change')
    with pytest.raises(ValueError,match='不干净'):
        load('update_github_checkout').update(source,checkout,True)
    assert (checkout/'ui/src/OldPage.vue').read_text()=='uncommitted change'


def test_tampered_release_is_rejected_before_any_copy(tmp_path):
    source,checkout=fixture(tmp_path)
    (source/'run_platform.py').write_text('tampered')
    with pytest.raises(ValueError,match='校验失败'):
        load('update_github_checkout').update(source,checkout,True)
    assert not (checkout/'README.md').exists()


def test_manifest_cannot_expand_management_to_git_or_runtime_data(tmp_path):
    source,checkout=fixture(tmp_path)
    path=source/'release_manifest.json'
    manifest=json.loads(path.read_text(encoding='utf-8'))
    manifest['managed_root_files'].append('data_active_real/keep.txt')
    path.write_text(json.dumps(manifest),encoding='utf-8')
    with pytest.raises(ValueError,match='未授权'):
        load('update_github_checkout').update(source,checkout,True)
    assert (checkout/'data_active_real/keep.txt').exists()


def test_updater_rejects_traversal_and_publishing_over_source_itself(tmp_path):
    updater=load('update_github_checkout')
    with pytest.raises(ValueError,match='非法'):
        updater.safe_path(tmp_path,'../outside')
    source,checkout=fixture(tmp_path)
    with pytest.raises(ValueError,match='独立目录'):
        updater.update(source,source,True)
