"""Python入口的错误边界，不操作正式服务或用户数据库。"""
import importlib.util
import json
from pathlib import Path
import socket
import pytest

specification=importlib.util.spec_from_file_location('platform_launcher',Path(__file__).resolve().parents[1]/'runtime'/'launcher.py')
launcher=importlib.util.module_from_spec(specification)
specification.loader.exec_module(launcher)


def test_process_record_from_other_project_is_rejected(tmp_path):
    (tmp_path/'processes.json').write_text(json.dumps({'root':str(tmp_path),'data':str(tmp_path)}))
    with pytest.raises(RuntimeError,match='不属于本项目'):
        launcher.read_record(tmp_path)


def test_missing_process_record_means_not_running(tmp_path):
    assert launcher.read_record(tmp_path) is None


def test_missing_partial_spawn_pid_is_not_operating_system_process_zero():
    assert launcher.managed_process({'api':0},'api') is None


def test_pid_reuse_does_not_control_a_new_process():
    import psutil,os
    process=psutil.Process(os.getpid())
    assert launcher.managed_process({'api':process.pid,'process_created':{'api':process.create_time()-100}},'api') is None


def test_matching_pid_with_wrong_command_is_rejected():
    import os
    with pytest.raises(RuntimeError,match='身份不匹配'):
        launcher.managed_process({'api':os.getpid()},'api')


def test_bound_port_is_rejected_without_stopping_owner():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen()
        with pytest.raises(RuntimeError,match='占用或不可用'):
            launcher.check_port(listener.getsockname()[1])
        assert listener.fileno()!=-1


def test_empty_raw_roots_configuration_does_not_restore_old_drive(tmp_path,monkeypatch):
    monkeypatch.setattr(launcher,'PROJECT_ROOT',tmp_path)
    (tmp_path/'deployment.json').write_text('{"raw_data_roots":[]}')
    environment=launcher.child_environment(tmp_path/'runtime')
    assert json.loads(environment['EMR_RAW_ROOTS'])==[]
    assert environment['EMR_DATA_DIR']==str(tmp_path/'runtime')


def test_malformed_roots_configuration_is_rejected(tmp_path,monkeypatch):
    monkeypatch.setattr(launcher,'PROJECT_ROOT',tmp_path)
    (tmp_path/'deployment.json').write_text('{"raw_data_roots":"G:/old"}')
    with pytest.raises(ValueError,match='路径字符串数组'):
        launcher.child_environment(tmp_path)


def test_launcher_mutex_rejects_parallel_start_for_same_data_directory(tmp_path):
    with launcher.launcher_lock(tmp_path):
        with pytest.raises(RuntimeError,match='另一个Python入口'):
            with launcher.launcher_lock(tmp_path):
                raise AssertionError('并发锁未生效')


def test_only_foreground_python_command_is_exposed():
    import subprocess, sys
    entry = Path(launcher.__file__)
    response = subprocess.run([sys.executable, str(entry), '--help'], capture_output=True, text=True)
    assert response.returncode == 0
    assert '--port' in response.stdout and '--data-dir' in response.stdout
    assert '--background' not in response.stdout and '--open-browser' not in response.stdout
    for obsolete in ('start', 'stop', 'status', 'check', '--background'):
        response = subprocess.run([sys.executable, str(entry), obsolete], capture_output=True)
        assert response.returncode == 2
