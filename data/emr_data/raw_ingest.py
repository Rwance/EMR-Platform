"""Raw input lifecycle. Candidate records are kept separate from published datasets."""
from pathlib import Path,PurePosixPath
import os,json,hashlib,time,sqlite3
from .common import ROOT,uid,utcnow,write_json,read_json,digest,inside,clean,to_ns

class RawStopped(Exception):
    def __init__(self,state):self.state=state;super().__init__(state)

class RawStore:
    def __init__(self,store):
        self.store=store;self.root=store.data/'raw_ingestion';self.root.mkdir(exist_ok=True)
        with store.connect() as c:c.executescript('''
        CREATE TABLE IF NOT EXISTS raw_session(id TEXT PRIMARY KEY,name TEXT,mode TEXT,state TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS raw_asset(id TEXT PRIMARY KEY,session_id TEXT,relative_path TEXT,path TEXT,size INTEGER,mtime INTEGER,sha256 TEXT,state TEXT, UNIQUE(session_id,relative_path));
        CREATE TABLE IF NOT EXISTS raw_part(asset_id TEXT,n INTEGER,size INTEGER,sha256 TEXT,PRIMARY KEY(asset_id,n));
        CREATE TABLE IF NOT EXISTS raw_work(run_id TEXT,asset_id TEXT,state TEXT,next_record INTEGER DEFAULT 0,error TEXT,PRIMARY KEY(run_id,asset_id));
        CREATE TABLE IF NOT EXISTS raw_record(run_id TEXT,asset_id TEXT,ordinal INTEGER,kind TEXT,time_candidate TEXT,frequency REAL,station TEXT,payload TEXT,PRIMARY KEY(run_id,asset_id,ordinal,kind));
        CREATE INDEX IF NOT EXISTS raw_query ON raw_record(run_id,kind,frequency,ordinal);
        CREATE INDEX IF NOT EXISTS raw_identity ON raw_record(json_extract(payload,'$.id'));
        CREATE TABLE IF NOT EXISTS raw_control(run_id TEXT PRIMARY KEY,action TEXT);
        CREATE TABLE IF NOT EXISTS raw_decision(id TEXT PRIMARY KEY,session_id TEXT,created TEXT,payload TEXT);
        CREATE TABLE IF NOT EXISTS raw_release(id TEXT PRIMARY KEY,run_id TEXT,decision_id TEXT,batch_id TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS raw_prepared(run_id TEXT PRIMARY KEY,batch_id TEXT,payload TEXT);
        ''')
    def roots(self):
        configured=os.environ.get('EMR_RAW_ROOTS')
        paths=json.loads(configured) if configured else ['G:/随州电磁态势实验数据']
        return [{'id':str(i),'label':Path(p).name,'available':Path(p).is_dir(),'path':str(Path(p).resolve())} for i,p in enumerate(paths)]
    def source(self,root_id,relative):
        roots=self.roots();root=next((Path(r['path']) for r in roots if r['id']==root_id and r['available']),None)
        if root is None:raise ValueError('服务端来源未登记或不可访问；远程客户端请上传文件')
        return inside(root,relative)
    def create(self,name,mode):
        if mode not in ('upload','registered'):raise ValueError('导入方式不支持')
        sid=uid('raw-')
        with self.store.connect() as c:c.execute('INSERT INTO raw_session VALUES(?,?,?,?,?)',(sid,name,mode,'created',utcnow()))
        return self.session(sid)
    def session(self,sid):
        with self.store.connect() as c:
            s=c.execute('SELECT * FROM raw_session WHERE id=?',(sid,)).fetchone()
            if not s:raise KeyError('原始导入不存在')
            counts=[dict(r) for r in c.execute('SELECT state,count(*) n,sum(size) bytes FROM raw_asset WHERE session_id=? GROUP BY state',(sid,))]
        return {**dict(s),'assets_by_state':counts}
    def sessions(self):
        with self.store.connect() as c:ids=[r[0] for r in c.execute('SELECT id FROM raw_session ORDER BY created DESC')]
        return [self.session(s) for s in ids]
    def asset(self,id):
        with self.store.connect() as c:r=c.execute('SELECT * FROM raw_asset WHERE id=?',(id,)).fetchone()
        if not r:raise KeyError('原始文件不存在')
        return dict(r)
    def assets(self,sid,limit=100,offset=0):
        self.session(sid)
        with self.store.connect() as c:
            rows=[dict(r) for r in c.execute('SELECT * FROM raw_asset WHERE session_id=? ORDER BY relative_path LIMIT ? OFFSET ?',(sid,min(max(limit,1),1000),max(offset,0)))];n=c.execute('SELECT count(*) FROM raw_asset WHERE session_id=?',(sid,)).fetchone()[0]
        return {'rows':rows,'total':n}
    def register_file(self,sid,p,relative):
        p=Path(p).resolve();st=p.stat();aid='asset-'+hashlib.sha256((sid+'|'+relative).encode()).hexdigest()[:24]
        with self.store.connect() as c:
            old=c.execute('SELECT * FROM raw_asset WHERE id=?',(aid,)).fetchone()
            if old and (old['size']!=st.st_size or old['mtime']!=st.st_mtime_ns):raise ValueError('登记来源已变化，请新建导入版本')
            c.execute('INSERT OR IGNORE INTO raw_asset VALUES(?,?,?,?,?,?,?,?)',(aid,sid,relative,str(p),st.st_size,st.st_mtime_ns,None,'registered'))
        return aid
    def declare_upload(self,sid,relative,size):
        s=self.session(sid)
        if s['mode']!='upload':raise ValueError('不是上传会话')
        rel=PurePosixPath(relative.replace('\\','/'))
        if rel.is_absolute() or '..' in rel.parts or ':' in str(rel) or not rel.name:raise ValueError('上传路径非法')
        if size<0:raise ValueError('文件长度非法')
        aid='asset-'+hashlib.sha256((sid+'|'+str(rel)).encode()).hexdigest()[:24];dest=self.root/'uploads'/aid/'content';dest.parent.mkdir(parents=True,exist_ok=True)
        with self.store.connect() as c:
            old=c.execute('SELECT * FROM raw_asset WHERE id=?',(aid,)).fetchone()
            if old and old['size']!=size:raise ValueError('同名文件长度冲突，请新建会话')
            c.execute('INSERT OR IGNORE INTO raw_asset VALUES(?,?,?,?,?,?,?,?)',(aid,sid,str(rel),str(dest),size,0,None,'uploading'))
        return self.asset(aid)
    def upload_state(self,aid):
        a=self.asset(aid)
        with self.store.connect() as c:parts=[dict(r) for r in c.execute('SELECT n,size,sha256 FROM raw_part WHERE asset_id=? ORDER BY n',(aid,))]
        return {'asset':a,'part_size':4*1024**2,'parts':parts}
    async def part(self,aid,n,request,expected):
        a=self.asset(aid)
        if a['state']!='uploading':raise ValueError('文件已封存，不可覆盖')
        size=4*1024**2
        if n<0 or n*size>=max(a['size'],1):raise ValueError('块编号超界')
        folder=Path(a['path']).parent;tmp=folder/(str(n)+'.'+uid()+'.tmp');h=hashlib.sha256();length=0
        try:
            with tmp.open('wb') as f:
                async for block in request.stream():
                    length+=len(block)
                    if length>size:raise ValueError('单块超过4MiB')
                    h.update(block);f.write(block)
            if length!=min(size,max(0,a['size']-n*size)):raise ValueError('块长度不符')
            if h.hexdigest()!=expected:raise ValueError('块SHA256不符')
            with self.store.connect() as c:
                old=c.execute('SELECT * FROM raw_part WHERE asset_id=? AND n=?',(aid,n)).fetchone()
                if old:
                    if old['sha256']!=expected:raise ValueError('重复块内容冲突')
                else:
                    os.replace(tmp,folder/(str(n)+'.part'));c.execute('INSERT INTO raw_part VALUES(?,?,?,?)',(aid,n,length,expected))
            return {'n':n,'bytes':length,'sha256':expected}
        finally:
            if tmp.exists():tmp.unlink()
    def seal(self,aid,expected=None,run_id=None):
        a=self.asset(aid)
        if a['state']=='ready':
            if expected and expected!=a['sha256']:raise ValueError('封存SHA不符')
            return a
        state=self.upload_state(aid);parts=state['parts'];count=(a['size']+4*1024**2-1)//(4*1024**2)
        if [p['n'] for p in parts]!=list(range(count)):raise ValueError('尚有上传块缺失')
        dest=Path(a['path']);tmp=dest.with_suffix('.tmp');h=hashlib.sha256()
        with tmp.open('wb') as f:
            for p in parts:
                chunk=dest.parent/(str(p['n'])+'.part')
                if digest(chunk)!=p['sha256']:raise ValueError('磁盘分块已变化')
                with chunk.open('rb') as source:
                    for block in iter(lambda:source.read(1024**2),b''):
                        if run_id:self.check(run_id)
                        h.update(block);f.write(block)
        if tmp.stat().st_size!=a['size'] or expected and h.hexdigest()!=expected:tmp.unlink();raise ValueError('整文件校验失败')
        os.replace(tmp,dest)
        with self.store.connect() as c:c.execute('UPDATE raw_asset SET state=?,sha256=?,mtime=? WHERE id=?',('ready',h.hexdigest(),dest.stat().st_mtime_ns,aid))
        return self.asset(aid)
    def check(self,run):
        with self.store.connect() as c:r=c.execute('SELECT action FROM raw_control WHERE run_id=? OR run_id=(SELECT parent_id FROM runs WHERE id=?)',(run,run)).fetchone()
        if r and r[0] in ('pause','cancel'):raise RawStopped('paused' if r[0]=='pause' else 'cancelled')
    def action(self,run,action):
        r=self.store.run(run)
        if r['task'] not in ('raw_process','raw_scan','raw_seal','raw_analysis'):raise ValueError('不是原始处理作业')
        if action not in ('pause','cancel','resume','retry'):raise ValueError('动作不支持')
        if action in ('resume','retry'):
            if r['status'] not in ('paused','interrupted','failed','partial'):raise ValueError('当前状态不能继续')
            if r['status']=='partial' and r['result_path']:
                return self.store.queue(r['task'],r.get('batch_id'),r['config'],parent_id=r['id'])
            with self.store.connect() as c:c.execute('DELETE FROM raw_control WHERE run_id=?',(run,))
            self.store.update(run,status='queued',error=None,message='从检查点继续')
        else:
            if r['status'] not in ('queued','running'):raise ValueError('当前状态不能暂停/取消')
            with self.store.connect() as c:c.execute('INSERT OR REPLACE INTO raw_control VALUES(?,?)',(run,action))
            if r['status']=='queued':self.store.update(run,status='paused' if action=='pause' else 'cancelled')
        return self.store.run(run)
    def checkpoint(self,run,asset,state,next_record,error=None,records=()):
        with self.store.connect() as c:
            for row in records:
                c.execute('INSERT OR IGNORE INTO raw_record VALUES(?,?,?,?,?,?,?,?)',(run,asset,row['ordinal'],row['kind'],row.get('time_candidate_h1_ns'),row.get('frequency_hz'),row.get('station_id'),json.dumps(clean(row),ensure_ascii=False,allow_nan=False)))
            c.execute('INSERT OR REPLACE INTO raw_work VALUES(?,?,?,?,?)',(run,asset,state,next_record,error))
    def records(self,run,kind=None,frequency=None,limit=100,cursor=0):
        where='run_id=?';args=[run]
        if kind:where+=' AND kind=?';args.append(kind)
        if frequency is not None:where+=' AND frequency=?';args.append(frequency)
        with self.store.connect() as c:
            n=c.execute('SELECT count(*) FROM raw_record WHERE '+where,args).fetchone()[0]
            rows=[json.loads(x[0]) for x in c.execute('SELECT payload FROM raw_record WHERE '+where+' ORDER BY asset_id,ordinal,kind LIMIT ? OFFSET ?',args+[min(max(limit,1),500),max(cursor,0)])]
        return {'rows':rows,'total':n,'next_cursor':cursor+len(rows) if cursor+len(rows)<n else None}
    def summary(self,run):
        with self.store.connect() as c:
            work=[dict(r) for r in c.execute('SELECT * FROM raw_work WHERE run_id=?',(run,))];counts={r[0]:r[1] for r in c.execute('SELECT kind,count(*) FROM raw_record WHERE run_id=? GROUP BY kind',(run,))}
        return {'work':work,'counts':counts,'readiness':{'diagnostics':'available' if counts else 'empty','occupancy':'automatic_noise_estimation','trajectory':'requires_positions_or_bearings_and_pose','field':'requires_calibrated_positioned_measurements'}}
    def verify_profile(self,sid,profile):
        if not profile.get('evidence_asset_ids'):raise ValueError('设备格式档案缺少元数据来源')
        for aid in profile['evidence_asset_ids']:
            a=self.asset(aid)
            if a['session_id']!=sid or not a['sha256']:raise ValueError('设备元数据来源不属于本导入或未校验')


def execute_raw(store,run,out,progress):
    raw=RawStore(store);cfg=run['config'];sid=cfg['session_id'];raw.session(sid)
    if run['task']=='raw_analysis':
        from .collections import analyze
        return analyze(store,run,out,progress)
    if run['task']=='raw_seal':return {'asset':raw.seal(cfg['asset_id'],cfg.get('sha256'),run['id'])}
    if run['task']=='raw_scan':
        target=raw.source(cfg['root_id'],cfg.get('relative_path',''));root=raw.source(cfg['root_id'],'');n=0;pending=[]
        if not target.exists():raise ValueError('登记目录或文件不存在')
        candidates=(p for p in target.rglob('*') if p.is_file()) if target.is_dir() else [target]
        def flush():
            with store.connect() as c:
                for p in pending:
                    if not p.resolve().is_relative_to(root.resolve()):raise ValueError('来源符号链接越出选择目录')
                    st=p.stat();relative=p.relative_to(root).as_posix();aid='asset-'+hashlib.sha256((sid+'|'+relative).encode()).hexdigest()[:24]
                    old=c.execute('SELECT * FROM raw_asset WHERE id=?',(aid,)).fetchone()
                    if old and (old['size']!=st.st_size or old['mtime']!=st.st_mtime_ns):raise ValueError('登记来源已变化，请新建导入版本')
                    if old and old['path']!=str(p.resolve()):raise ValueError('同名来源目录冲突，请新建导入版本')
                    c.execute('INSERT OR IGNORE INTO raw_asset VALUES(?,?,?,?,?,?,?,?)',(aid,sid,relative,str(p.resolve()),st.st_size,st.st_mtime_ns,None,'registered'))
            pending.clear()
        for p in candidates:
            raw.check(run['id']);pending.append(p);n+=1
            if len(pending)>=500:flush();progress(min(95,n//1000),f'已登记{n}个原始文件（仅元数据）')
        flush()
        return {'session_id':sid,'files':n,'mode':'registered_readonly'}
    from .raw_parsers import parse_asset
    with store.connect() as c:assets=[dict(r) for r in c.execute('SELECT * FROM raw_asset WHERE session_id=? ORDER BY relative_path',(sid,))]
    chosen=set(cfg.get('asset_ids') or [a['id'] for a in assets]);selected=[a for a in assets if a['id'] in chosen]
    if chosen-set(a['id'] for a in assets):raise ValueError('选择了未知文件')
    reuse=cfg.get('reuse_successful_from')
    if reuse:
        parent=store.run(reuse)
        if parent['task']!='raw_process' or parent['config'].get('session_id')!=sid:raise ValueError('解析缓存不属于本实验')
        for i,a in enumerate(selected):
            raw.check(run['id'])
            with store.connect() as c:
                exists=c.execute('SELECT 1 FROM raw_work WHERE run_id=? AND asset_id=?',(run['id'],a['id'])).fetchone()
                old=c.execute("SELECT * FROM raw_work WHERE run_id=? AND asset_id=? AND state='parsed'",(reuse,a['id'])).fetchone()
                versions=[r[0] for r in c.execute("SELECT DISTINCT json_extract(payload,'$.parser_version') FROM raw_record WHERE run_id=? AND asset_id=?",(reuse,a['id']))]
            if exists or not old or not versions or any(v not in ('raw-parsers-2.0.0','raw-parsers-2.0.1') for v in versions):continue
            progress(int(20*i/max(len(selected),1)),f'校验并复用已完成文件{i+1}/{len(selected)}')
            if not a['sha256'] or digest(Path(a['path']))!=a['sha256']:raise ValueError('复用解析的原始文件已变化')
            with store.connect() as c:
                c.execute('INSERT OR IGNORE INTO raw_record SELECT ?,asset_id,ordinal,kind,time_candidate,frequency,station,payload FROM raw_record WHERE run_id=? AND asset_id=?',(run['id'],reuse,a['id']))
                c.execute('INSERT OR IGNORE INTO raw_work VALUES(?,?,?,?,?)',(run['id'],a['id'],'parsed',old['next_record'],None))
    for i,a in enumerate(selected):
        raw.check(run['id'])
        with store.connect() as c:old=c.execute('SELECT * FROM raw_work WHERE run_id=? AND asset_id=?',(run['id'],a['id'])).fetchone()
        if old and old['state']=='parsed':continue
        try:
            p=Path(a['path']);st=p.stat()
            if a['state'] not in ('ready','registered'):raise ValueError('文件上传尚未封存')
            if st.st_size!=a['size'] or st.st_mtime_ns!=a['mtime']:raise ValueError('原始来源发生变化，请重新导入')
            h=hashlib.sha256()
            with p.open('rb') as f:
                for block in iter(lambda:f.read(4*1024**2),b''):raw.check(run['id']);h.update(block)
            sha=h.hexdigest()
            if a['sha256'] and a['sha256']!=sha:raise ValueError('源文件内容SHA已变化')
            with store.connect() as c:c.execute('UPDATE raw_asset SET sha256=? WHERE id=?',(sha,a['id']))
            a['sha256']=sha;parse_asset(raw,run,a,assets,int(old['next_record']) if old else 0,progress)
        except RawStopped:raise
        except Exception as exc:raw.checkpoint(run['id'],a['id'],'failed',int(old['next_record']) if old else 0,str(exc))
        progress(int((i+1)/max(len(selected),1)*95),f'处理文件{i+1}/{len(selected)}')
    return {'session_id':sid,**raw.summary(run['id'])}
