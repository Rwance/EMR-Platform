"""Snapshot/recheck frozen source and research artifacts. Writes only this module."""
from pathlib import Path
import sys,json,hashlib,subprocess,datetime,shutil
ROOT=Path(__file__).resolve().parents[5]
MODULE=ROOT/'ui/src/modules/recognition'
OUT=MODULE/'artifacts/ui-simplification-20261124'

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()

def git(root,*args):return subprocess.check_output(['git',*args],cwd=root).decode('utf8',errors='replace')

def inventory():
    paths=set()
    for root in [ROOT,Path('F:/EMR-Platform')]:
        for name in git(root,'ls-files','--cached','--others','--exclude-standard','-z').split('\0'):
            if not name:continue
            p=root/name
            if root==ROOT and (p==MODULE or MODULE in p.parents):continue
            if p.is_file():paths.add(p)
    algorithm=Path('F:/emitter_detection')
    for folder in ['src','scripts','models']:
        for p in (algorithm/folder).rglob('*'):
            if p.is_file() and p.suffix in ['.py','.pt','.ckpt','.joblib','.json','.yaml']:paths.add(p)
    for folder in ['identity_confidence','identity_confidence_stage2','identity_confidence_stage3','identity_accuracy_stage3','identity_accuracy_root_cause','identity_accuracy_stage2','identity_evidence','identification_validation','real','submission']:
        for p in (algorithm/'outputs'/folder).rglob('*'):
            if p.is_file() and p.suffix in ['.csv','.json','.md','.joblib','.pt'] and not any(x in p.parts for x in ['dependencies','data','__pycache__','reproductions','source_snapshot','ui-build','ui-build-full','node_modules','.vite']):paths.add(p)
    return {str(p):sha(p) for p in sorted(paths)}

def main(action):
    OUT.mkdir(parents=True,exist_ok=True);snapshot=OUT/'freeze_before.json'
    if action=='before':
        if snapshot.exists():raise RuntimeError('baseline already exists;never replace it')
        data=dict(time=datetime.datetime.now().isoformat(),branch=git(ROOT,'branch','--show-current').strip(),
            worktrees=git(ROOT,'worktree','list'),git_status=git(ROOT,'status','--short'),main_status=git(Path('F:/EMR-Platform'),'status','--short'),
            source_history=git(ROOT,'log','-5','--oneline'),frozen_sha256=inventory(),
            module_sha256={str(p.relative_to(MODULE)):sha(p) for p in MODULE.rglob('*') if p.is_file() and 'artifacts' not in p.parts})
        for name in data['module_sha256']:
            target=OUT/'before'/(name+'.snapshot');target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(MODULE/name,target)
        snapshot.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
        print('SNAPSHOT',len(data['frozen_sha256']),'frozen files;branch',data['branch'])
    else:
        before=json.loads(snapshot.read_text(encoding='utf8'));after=inventory();old=before['frozen_sha256']
        for name in old:
            if name not in after and Path(name).is_file():after[name]=sha(Path(name))
        changed=[p for p,h in old.items() if after.get(p)!=h];added=sorted(set(after)-set(old))
        current={str(p.relative_to(MODULE)):sha(p) for p in MODULE.rglob('*') if p.is_file() and 'artifacts' not in p.parts}
        touched=[p for p,h in current.items() if before['module_sha256'].get(p)!=h]
        removed=sorted(set(before['module_sha256'])-set(current))
        result=dict(passed=not changed and not added,branch=git(ROOT,'branch','--show-current').strip(),frozen_files=len(old),
            frozen_changed_or_removed=changed,frozen_added=added,recognition_changed_or_added=touched,recognition_removed=removed,
            preexisting_git_status=before['git_status'],current_git_status=git(ROOT,'status','--short'),
            commit_executed=False,push_executed=False,main_modified=False,
            scope='tracked and nonignored platform files;algorithm source/models and stage2/3 results;raw IQ never written;tool caches excluded')
        (OUT/'freeze_verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps(result,ensure_ascii=False,indent=2));assert result['passed']

if __name__=='__main__':main(sys.argv[1])
