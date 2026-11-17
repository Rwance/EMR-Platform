from __future__ import annotations
import sqlite3,os,json,shutil,time
from pathlib import Path
from .common import ROOT,uid,utcnow,write_json,read_json,config_hash,clean

class Store:
    def __init__(self,data=None):
        self.data=Path(data or os.environ.get('EMR_DATA_DIR',ROOT/'data_active_real')).resolve()
        for name in ['batches','runs','exports','tmp','reports','logs']: (self.data/name).mkdir(parents=True,exist_ok=True)
        self.db=self.data/'platform.sqlite'
        with self.connect() as c:
            c.executescript('''PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY,name TEXT,path TEXT,created TEXT,manifest TEXT,quality TEXT);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,batch_id TEXT,task TEXT,status TEXT,progress INTEGER,message TEXT,config TEXT,config_hash TEXT,created TEXT,updated TEXT,result_path TEXT,error TEXT,parent_id TEXT,stale INTEGER DEFAULT 0,idempotency_key TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS ix_idempotent ON runs(idempotency_key) WHERE idempotency_key IS NOT NULL;
            CREATE INDEX IF NOT EXISTS ix_task_status ON runs(status,created);
            CREATE TABLE IF NOT EXISTS entities(batch_id TEXT,run_id TEXT,id TEXT,kind TEXT,time_ns INTEGER,station_id TEXT,source_id TEXT,payload TEXT,PRIMARY KEY(batch_id,run_id,id));
            CREATE INDEX IF NOT EXISTS ix_entity_time ON entities(batch_id,kind,time_ns);
            CREATE INDEX IF NOT EXISTS ix_station_time ON entities(station_id,time_ns);
            CREATE INDEX IF NOT EXISTS ix_source_time ON entities(source_id,time_ns);
            CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,run_id TEXT,new_run_id TEXT,created TEXT,revision TEXT);
            ''')
    def connect(self):
        c=sqlite3.connect(self.db,timeout=30);c.row_factory=sqlite3.Row;return c
    def dataset(self,id):
        with self.connect() as c:r=c.execute('SELECT * FROM datasets WHERE id=?',(id,)).fetchone()
        if r is None:raise KeyError('批次不存在')
        d=dict(r);d['manifest']=json.loads(d['manifest']);d['quality']=json.loads(d['quality']);return d
    def datasets(self):
        with self.connect() as c:return [dict(r) for r in c.execute('SELECT id,name,created,quality FROM datasets ORDER BY created DESC')]
    def run(self,id):
        with self.connect() as c:r=c.execute('SELECT * FROM runs WHERE id=?',(id,)).fetchone()
        if r is None:raise KeyError('任务不存在')
        d=dict(r);d['config']=json.loads(d['config']);return d
    def runs(self):
        with self.connect() as c:return [dict(r) for r in c.execute('SELECT id,batch_id,task,status,progress,message,created,error,stale,parent_id,result_path FROM runs ORDER BY created DESC LIMIT 200')]
    def queue(self,task,batch_id=None,config=None,key=None,parent_id=None,initial_status='queued'):
        cfg=config or {};id=uid('r-');now=utcnow()
        if batch_id:self.dataset(batch_id)
        with self.connect() as c:
            if key:
                old=c.execute('SELECT id,task,batch_id,config_hash FROM runs WHERE idempotency_key=?',(key,)).fetchone()
                if old:
                    if old['task']!=task or old['batch_id']!=batch_id or old['config_hash']!=config_hash(cfg):raise ValueError('幂等键与原始请求不一致')
                    return self.run(old['id'])
            c.execute('INSERT INTO runs(id,batch_id,task,status,progress,message,config,config_hash,created,updated,parent_id,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(id,batch_id,task,initial_status,0,'等待工作进程' if initial_status=='queued' else '命令行单进程计算',json.dumps(cfg,ensure_ascii=False),config_hash(cfg),now,now,parent_id,key))
        return self.run(id)
    def update(self,id,**values):
        allowed={'progress','message','status','result_path','error','stale','batch_id'}
        if not set(values)<=allowed:raise ValueError('非法任务字段')
        values['updated']=utcnow()
        with self.connect() as c:c.execute('UPDATE runs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),id))
    def claim(self):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');r=c.execute("SELECT id FROM runs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if not r:return None
            c.execute("UPDATE runs SET status='running',message='开始计算',updated=? WHERE id=?",(utcnow(),r['id']))
        return self.run(r['id'])
    def recover(self):
        # Recover the narrow file-rename / SQLite-commit crash window only after
        # validating request identity and every published artifact checksum.
        from .common import digest,inside
        with self.connect() as c:pending=[dict(r) for r in c.execute("SELECT * FROM runs WHERE status='running'")]
        for r in pending:
            final=self.data/'runs'/r['id'];mp=final/'artifact_manifest.json'
            if not mp.exists():continue
            try:
                m=read_json(mp)
                if m.get('request_hash')!=r['config_hash'] or m.get('publish_status') not in ('succeeded','partial'):continue
                if any(digest(inside(final,name))!=sha for name,sha in m['files'].items()):continue
                if any(digest(inside(self.data,name))!=sha for name,sha in m.get('external_files',{}).items()):continue
                result=read_json(final/'result.json')
                if result['metadata']['run_id']!=r['id']:continue
                from .pipeline import _records
                with self.connect() as c:
                    for row in _records(result):
                        c.execute('INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)',(r['batch_id'] or '',r['id'],row['id'],row['kind'],int(row.get('time_ns',row.get('start_ns',0))),row.get('station_id'),row.get('source_id'),json.dumps(clean(row),ensure_ascii=False,allow_nan=False)))
                    c.execute('UPDATE runs SET status=?,progress=100,result_path=?,message=?,updated=? WHERE id=?',(m['publish_status'],str(final),'重启后校验并恢复完整结果',utcnow(),r['id']))
            except (OSError,ValueError,KeyError):continue
        with self.connect() as c:
            ids=[r[0] for r in c.execute("SELECT id FROM runs WHERE status='running'")]
            c.execute("UPDATE runs SET status='failed',error='工作进程中断，任务未发布；请重新运行',message='重启恢复：已失败',updated=? WHERE status='running'",(utcnow(),))
            for id in ids:c.execute("UPDATE runs SET status='interrupted',message='原始处理已中断，可从检查点继续',error=NULL WHERE id=? AND task LIKE 'raw_%'",(id,))
        for id in ids:
            tmp=self.data/'tmp'/id
            if tmp.exists():shutil.rmtree(tmp)
        return ids
    def index(self,batch_id,run_id,records):
        with self.connect() as c:
            c.executemany('INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)',[(batch_id,run_id,str(r['id']),r.get('kind','record'),int(r.get('time_ns',r.get('start_ns',0))),r.get('station_id'),r.get('source_id'),json.dumps(clean(r),ensure_ascii=False,allow_nan=False)) for r in records])
    def evidence(self,id,batch_id=None,run_id=None):
        sql='SELECT * FROM entities WHERE id=?';args=[id]
        if batch_id:sql+=' AND batch_id=?';args.append(batch_id)
        if run_id:sql+=' AND run_id IN (?,?)';args.extend([run_id,''])
        with self.connect() as c:rows=list(c.execute(sql,args))
        if not rows:raise KeyError('证据不存在')
        result=[]
        for row in rows:
            r=dict(row);r['record']=json.loads(r.pop('payload'));result.append(r)
        return result
    def result(self,run_id):
        r=self.run(run_id)
        if r['status'] not in ('succeeded','partial'):raise ValueError('任务尚无已发布结果')
        return read_json(Path(r['result_path'])/'result.json')
