from __future__ import annotations
import argparse,json,time,os,subprocess,sys
from contextlib import contextmanager
import psutil
from pathlib import Path
from .common import DEFAULT_ALGORITHM,write_json,read_json,ROOT
from .store import Store
from .pipeline import run_sync

@contextmanager
def local_worker(store):
    """CLI orchestration also uses the same single-worker queue as HTTP."""
    heartbeat=store.data/'worker_heartbeat.json';process=None;log=None;owned=set()
    def live():
        if not heartbeat.exists() or time.time()-heartbeat.stat().st_mtime>15:return False
        try:return 'emr.worker' in ' '.join(psutil.Process(read_json(heartbeat)['pid']).cmdline())
        except (psutil.Error,ValueError,KeyError):return False
    if not live():
        if heartbeat.exists():heartbeat.unlink()
        log=(store.data/'logs/cli_worker.log').open('a',encoding='utf8')
        process=subprocess.Popen([sys.executable,'-m','emr.worker'],env={**os.environ,'EMR_DATA_DIR':str(store.data)},stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        deadline=time.monotonic()+20
        while not live():
            if process.poll() is not None:raise RuntimeError('命令行工作进程启动失败；见cli_worker.log')
            if time.monotonic()>deadline:process.terminate();raise TimeoutError('工作进程启动超时')
            time.sleep(.1)
        owned.add(read_json(heartbeat)['pid'])
    try:yield
    finally:
        if process is not None:
            try:
                parent=psutil.Process(process.pid)
                for child in reversed(parent.children(recursive=True)):
                    owned.add(child.pid);child.kill()
                parent.kill();process.wait(timeout=10)
            except psutil.NoSuchProcess:pass
            if heartbeat.exists() and read_json(heartbeat)['pid'] in owned:heartbeat.unlink()
            log.close()

def main():
    ap=argparse.ArgumentParser(description='真实电磁资料处理')
    ap.add_argument('--data-dir');sub=ap.add_subparsers(dest='command',required=True)
    sub.add_parser('init')
    p=sub.add_parser('analyze');p.add_argument('source',type=Path);p.add_argument('--preview',action='store_true')
    p=sub.add_parser('run');p.add_argument('batch_id');p.add_argument('task',choices=['occupancy','field','trajectory'])
    p=sub.add_parser('export');p.add_argument('run_id')
    args=ap.parse_args();store=Store(args.data_dir)
    if args.command=='init':print(store.data);return
    with local_worker(store):
        if args.command=='analyze':
            from .collections import Collections
            source=args.source.resolve()
            if not source.exists():raise ValueError('原始资料不存在')
            # Worker gets mounted roots from its launch environment. Browser workflow is preferred.
            service=Collections(store);roots=service.raw.roots()
            root=next((r for r in roots if source.is_relative_to(Path(r['path']))),None)
            if not root:raise ValueError('目录未在EMR_RAW_ROOTS登记；可运行scripts/process_real.py或通过浏览器上传')
            c=service.create(source.name,'registered')
            run_sync(store,'raw_scan',config={'session_id':c['session_id'],'root_id':root['id'],'relative_path':str(source.relative_to(Path(root['path'])))})
            print(run_sync(store,'raw_analysis',config={'collection_id':c['id'],'session_id':c['session_id'],'mode':'preview' if args.preview else 'full'})['id'])
        elif args.command=='run':print(run_sync(store,args.task,args.batch_id)['id'])
        elif args.command=='export':print(run_sync(store,'export',config={'run_id':args.run_id})['id'])
if __name__=='__main__':main()
