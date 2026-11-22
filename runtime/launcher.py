"""唯一Python前台入口：提供本地网页/API和单工作进程，Ctrl+C清理；不执行业务算法。"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOT = PROJECT_ROOT / '.runtime' / 'cpython-3.11.14-windows-x86_64-none'
STARTUP_TIMEOUT_S = 60.0
SHUTDOWN_TIMEOUT_S = 10.0
POLL_INTERVAL_S = 0.5
HEALTH_TIMEOUT_S = 2.0
DEFAULT_PORT = 8768


def bootstrap() -> int | None:
    """仅初始化项目内虚拟环境；使用包内3.11解释器或现有项目venv，不安装全局依赖。"""
    virtual_python = PROJECT_ROOT / '.venv' / 'Scripts' / 'python.exe'
    if not virtual_python.exists():
        runtime_python = RUNTIME_ROOT / 'python.exe'
        if not runtime_python.exists():
            raise RuntimeError('缺少项目Python环境，请完整解压含.runtime的Python启动版包。')
        subprocess.run([str(runtime_python), '-m', 'venv', '--without-pip', '--system-site-packages', str(PROJECT_ROOT / '.venv')], check=True)
        source_link = PROJECT_ROOT / '.venv' / 'Lib' / 'site-packages' / 'emr-platform.pth'
        source_link.write_text('import sys; sys.path.insert(0, ' + json.dumps(str(PROJECT_ROOT / 'backend'), ensure_ascii=True) + ')\n', encoding='ascii')
    if Path(sys.executable).resolve() != virtual_python.resolve():
        if os.environ.get('EMR_PYTHON_ENTRY') == str(PROJECT_ROOT):
            raise RuntimeError('项目解释器切换失败，请检查.venv是否来自其他目录。')
        environment = dict(os.environ, EMR_PYTHON_ENTRY=str(PROJECT_ROOT))
        try:
            return subprocess.call([str(virtual_python), str(Path(__file__).resolve()), *sys.argv[1:]], env=environment)
        except KeyboardInterrupt:
            return 130
    if sys.version_info[:2] != (3, 11):
        raise RuntimeError('平台运行环境必须为Python3.11。')
    return None


def read_record(data_directory: Path) -> dict | None:
    """读取本数据目录的服务记录；工程归属不一致时拒绝控制进程。"""
    record_path = data_directory / 'processes.json'
    if not record_path.exists():
        return None
    try:
        record = json.loads(record_path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return None
    if Path(record['root']).resolve() != PROJECT_ROOT:
        raise RuntimeError(f'PID记录不属于本项目，拒绝控制：{record_path}')
    if Path(record['data']).resolve() != data_directory:
        raise RuntimeError(f'PID记录的数据目录不一致：{record_path}')
    return record


def managed_process(record: dict, role: str):
    """核对PID、创建时刻、解释器路径和模块参数；PID复用或外部进程均不能终止。"""
    import psutil
    if not record.get(role):
        return None
    try:
        process = psutil.Process(int(record[role]))
        expected_created = record.get('process_created', {}).get(role)
        if expected_created is not None and abs(process.create_time() - expected_created) > 0.001:
            return None
        executable = Path(process.exe()).resolve()
        allowed = {PROJECT_ROOT / '.venv' / 'Scripts' / 'python.exe', RUNTIME_ROOT / 'python.exe'}
        command = process.cmdline()
        valid_module = 'emr.worker' in command if role == 'worker' else 'uvicorn' in command and 'emr.api:app' in command
        if executable not in allowed or not valid_module:
            raise RuntimeError(f'PID {process.pid} 的身份不匹配，拒绝控制。')
        return process
    except psutil.NoSuchProcess:
        return None


def stop_record(record: dict, data_directory: Path) -> None:
    """终止已核实的服务进程树；秒级超时后强制退出，不触及其他工程或原始数据。"""
    import psutil
    parents = [managed_process(record, role) for role in ('api', 'worker')]
    processes = []
    for parent in parents:
        if parent is None:
            continue
        try:
            processes.extend(parent.children(recursive=True))
            processes.append(parent)
        except psutil.NoSuchProcess:
            continue
    for process in reversed(processes):
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            continue
    _, remaining = psutil.wait_procs(processes, timeout=SHUTDOWN_TIMEOUT_S)
    for process in remaining:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            continue
    _, still_running = psutil.wait_procs(remaining, timeout=SHUTDOWN_TIMEOUT_S)
    if still_running:
        raise RuntimeError('部分进程未退出，保留PID记录以便排查。')
    for filename in ('processes.json', 'worker_heartbeat.json'):
        (data_directory / filename).unlink(missing_ok=True)


@contextlib.contextmanager
def launcher_lock(data_directory: Path):
    """启动/停止操作独占一个数据目录，避免并发命令创建重复API或工作进程。"""
    import msvcrt
    data_directory.mkdir(parents=True, exist_ok=True)
    with (data_directory / 'launcher.lock').open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError('另一个Python入口正在启动或停止本数据目录，请稍后重试。') from error
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def health_for(record: dict) -> dict:
    """查询同一数据目录API的健康状态；超时以秒计，拒绝将其他实例视为本实例。"""
    with urllib.request.urlopen(f"http://127.0.0.1:{record['port']}/api/health", timeout=HEALTH_TIMEOUT_S) as response:
        health = json.load(response)
    if Path(health['data_dir']).resolve() != Path(record['data']).resolve():
        raise RuntimeError('此端口响应属于其他数据目录。')
    return health


def child_environment(data_directory: Path) -> dict:
    """为子进程指定数据目录、UTF8和可选本地原件根；不修改操作系统环境设置。"""
    environment = dict(os.environ, EMR_DATA_DIR=str(data_directory), PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    deployment_path = PROJECT_ROOT / 'deployment.json'
    if deployment_path.exists():
        deployment = json.loads(deployment_path.read_text(encoding='utf-8-sig'))
        roots = deployment.get('raw_data_roots', [])
        if not isinstance(roots, list) or any(not isinstance(value, str) for value in roots):
            raise ValueError('deployment.json的raw_data_roots必须是路径字符串数组。')
        environment['EMR_RAW_ROOTS'] = json.dumps(roots, ensure_ascii=False)
    return environment


def check_port(port: int) -> None:
    """启动前试绑定本机端口；端口占用时明确失败，不停止占用者。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(('127.0.0.1', port))
        except OSError as error:
            raise RuntimeError(f'端口{port}已占用或不可用，请换端口或先停止原实例。') from error


def create_children(port: int, data_directory: Path) -> dict:
    """创建一个API和一个工作进程；日志写文件，失败时清理已创建的本项目子进程。"""
    import psutil
    environment = child_environment(data_directory)
    log_directory = data_directory / 'logs'
    log_directory.mkdir(exist_ok=True)
    record = {'root':str(PROJECT_ROOT), 'data':str(data_directory), 'port':port, 'process_created':{}}
    commands = {'worker':['-m','emr.worker'], 'api':['-m','uvicorn','emr.api:app','--host','127.0.0.1','--port',str(port)]}
    try:
        for role, command in commands.items():
            with (log_directory / f'{role}.out.log').open('ab') as output, (log_directory / f'{role}.err.log').open('ab') as errors:
                process = subprocess.Popen([sys.executable, *command], cwd=PROJECT_ROOT, env=environment, stdout=output, stderr=errors, creationflags=subprocess.CREATE_NO_WINDOW)
            record[role] = process.pid
            record['process_created'][role] = psutil.Process(process.pid).create_time()
        pending = data_directory / 'processes.pending.json'
        pending.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        pending.replace(data_directory / 'processes.json')
        return record
    except BaseException:
        stop_record({**record, 'api':record.get('api', 0), 'worker':record.get('worker', 0)}, data_directory)
        raise


def wait_ready(record: dict) -> None:
    """等待API和单工作进程真实就绪，秒级截止；不因进程创建成功就报告启动完成。"""
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    last_error = ''
    while time.monotonic() < deadline:
        if any(managed_process(record, role) is None for role in ('api','worker')):
            raise RuntimeError('API或工作进程提前退出，请查看data_active_real/logs。')
        try:
            health=health_for(record)
            if health['worker_alive']:
                if not health.get('worker_build_matches'):
                    raise RuntimeError('API和工作进程构建不一致，启动未就绪')
                return
        except (OSError, ValueError, urllib.error.URLError) as error:
            last_error = str(error)
        time.sleep(POLL_INTERVAL_S)
    raise RuntimeError(f'启动超时：{last_error}；请检查日志。')


def start(port: int, data_directory: Path) -> dict:
    """在排他锁内启动单机平台；重复启动拒绝，失败回滚，只保留可追溯日志。"""
    if not (PROJECT_ROOT / 'ui' / 'dist' / 'index.html').exists():
        raise RuntimeError('缺少前端构建，请完整解压平台包。')
    with launcher_lock(data_directory):
        existing = read_record(data_directory)
        if existing:
            if any(managed_process(existing, role) for role in ('api', 'worker')):
                raise RuntimeError('本数据目录已有平台进程，请在原运行窗口按Ctrl+C停止后再启动。')
            stale_path = data_directory / 'logs' / f'processes.stale.{time.time_ns()}.json'
            stale_path.parent.mkdir(exist_ok=True)
            (data_directory / 'processes.json').replace(stale_path)
        check_port(port)
        record = create_children(port, data_directory)
        try:
            wait_ready(record)
        except BaseException:
            stop_record(record, data_directory)
            raise
        return record


def supervise(record: dict, data_directory: Path) -> None:
    """前台持有进程生命周期；Ctrl+C停止本次实例，外部stop后自然退出。"""
    try:
        while all(managed_process(record, role) is not None for role in ('api', 'worker')):
            time.sleep(POLL_INTERVAL_S)
        current = read_record(data_directory)
        if current and current.get('api') == record['api']:
            raise RuntimeError('服务子进程异常退出，请检查日志。')
    except KeyboardInterrupt:
        print('\n正在停止本次平台实例……', flush=True)
    finally:
        with launcher_lock(data_directory):
            current = read_record(data_directory)
            if current and current.get('api') == record['api']:
                stop_record(record, data_directory)


def interrupt_supervisor(signum, frame) -> None:
    """将终端中断转换为清理路径；不将信号直接广播给其他实例。"""
    raise KeyboardInterrupt


def main() -> int:
    """解析Python启动命令；所有端口只监听127.0.0.1，不扩展到外网部署。"""
    parser = argparse.ArgumentParser(description='电磁态势融合重建平台：Python启动入口')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--data-dir', type=Path, default=PROJECT_ROOT/'data_active_real')
    arguments = parser.parse_args()
    switched = bootstrap()
    if switched is not None:
        return switched
    data_directory = arguments.data_dir.resolve()
    if not 0 < arguments.port < 65536:
        raise ValueError('端口必须在1至65535之间。')
    signal.signal(signal.SIGTERM, interrupt_supervisor)
    if hasattr(signal, 'SIGBREAK'):
        signal.signal(signal.SIGBREAK, interrupt_supervisor)
    record = start(arguments.port, data_directory)
    address = f'http://127.0.0.1:{arguments.port}/'
    print(f'平台已启动：{address}\n数据目录：{data_directory}\n日志目录：{data_directory / "logs"}', flush=True)
    print('请在浏览器打开上述地址。保持当前Python进程运行，按Ctrl+C停止平台。', flush=True)
    supervise(record, data_directory)
    return 0


def entrypoint() -> None:
    """唯一Python命令的退出码与错误显示，不增加后台或GUI启动模式。"""
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'平台操作失败：{error}', file=sys.stderr, flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    entrypoint()
