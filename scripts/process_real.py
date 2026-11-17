"""Read-only registration -> real analysis -> verifiable result export."""
import argparse,json,os,time
from pathlib import Path
from emr.store import Store
from emr.collections import Collections
from emr.pipeline import run_sync
from emr.common import write_json

def main():
    ap=argparse.ArgumentParser();ap.add_argument('source',type=Path);ap.add_argument('--data-dir',type=Path);ap.add_argument('--preview',action='store_true');ap.add_argument('--all-bandwidth',action='store_true');args=ap.parse_args()
    source=args.source.resolve()
    if not source.exists():raise SystemExit('原始目录不存在')
    store=Store(args.data_dir);service=Collections(store)
    root=next((r for r in service.raw.roots() if source.is_relative_to(Path(r['path']))),None)
    if root is None:
        heartbeat=store.data/'worker_heartbeat.json'
        if heartbeat.exists() and time.time()-heartbeat.stat().st_mtime<15:raise SystemExit('当前工作进程未挂载该目录，请通过浏览器选择文件上传')
        os.environ['EMR_RAW_ROOTS']=json.dumps([str(source.parent)],ensure_ascii=False);root=service.raw.roots()[0]
    col=service.create(source.name,'registered');wall=time.perf_counter()
    print('collection',col['id'],flush=True)
    run_sync(store,'raw_scan',config={'session_id':col['session_id'],'root_id':root['id'],'relative_path':str(source.relative_to(Path(root['path'])))})
    job=run_sync(store,'raw_analysis',config={'session_id':col['session_id'],'collection_id':col['id'],'mode':'preview' if args.preview else 'full','frequency_mode':'all' if args.all_bandwidth else 'center_1mhz','frame_ms':10,'nperseg':8192})
    result=store.result(job['id']);print('analysis',job['status'],result['raw_counts'],flush=True)
    exp=run_sync(store,'export',config={'run_id':job['id']})
    report={'collection_id':col['id'],'analysis_run_id':job['id'],'status':job['status'],'source':str(source),'files':result['actual_files'],'counts':result['raw_counts'],'groups':result['groups'],'backgrounds':[{k:v for k,v in b.items() if k!='settings'} for b in result['backgrounds']],'capabilities':result['capabilities'],'issues':result['file_issues'],'wall_s':time.perf_counter()-wall,'export':str(Path(exp['result_path'])/'result.zip'),'metrics':result.get('metrics')}
    write_json(store.data/'reports/latest_real_analysis.json',report);print(json.dumps({k:v for k,v in report.items() if k not in ('groups','backgrounds','issues')},ensure_ascii=True,indent=2),flush=True)

if __name__=='__main__':main()
