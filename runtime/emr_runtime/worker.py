import time,sys,os,threading
from .store import Store
from .pipeline import execute
from .common import write_json,utcnow,BUILD_ID

def publish_heartbeat(data,attempts=5,delay_s=.05):
    """Windows readers/scanners may briefly prevent replacement; preserve valid old JSON."""
    temp=data/'worker_heartbeat.tmp'
    for attempt in range(attempts):
        try:
            write_json(temp,{'pid':os.getpid(),'time':utcnow(),'build_id':BUILD_ID,'runtime_contract_version':1})
            os.replace(temp,data/'worker_heartbeat.json')
            return True
        except OSError as error:
            if attempt+1<attempts:time.sleep(delay_s)
            else:print('heartbeat publication delayed; will retry next cycle:',repr(error),file=sys.stderr,flush=True)
    return False

def main():
    store=Store();lock=open(store.data/'worker.lock','a+b')
    try:
        if os.name=='nt':
            import msvcrt
            lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:raise SystemExit('已有本项目工作进程，拒绝重复启动')
    recovered=store.recover();print('worker started; recovered',recovered,flush=True)
    def heartbeat():
        while True:
            publish_heartbeat(store.data);time.sleep(2)
    threading.Thread(target=heartbeat,daemon=True).start()
    while True:
        run=store.claim()
        if run:
            try:execute(store,run)
            except Exception as e:print('task failed',run['id'],repr(e),flush=True)
        else:time.sleep(.3)

if __name__=='__main__':main()
