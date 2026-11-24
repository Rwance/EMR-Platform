"""Read-only source audit; backups and reports stay in recognition artifacts."""
from pathlib import Path
import sys,json,hashlib,subprocess,zipfile,datetime
import verify_freeze
ROOT=Path(__file__).resolve().parents[5]
MODULE=ROOT/'ui/src/modules/recognition'
OUT=MODULE/'artifacts/full-platform-repair-20261125'
def git(*args,root=ROOT):
    return subprocess.check_output(['git',*args],cwd=root).decode('utf8',errors='replace')
def sha(p):return verify_freeze.sha(p)
def module_files():return {str(p.relative_to(MODULE)):sha(p) for p in MODULE.rglob('*') if p.is_file() and not {'artifacts','__pycache__'}&set(p.parts)}
def initial():
    OUT.mkdir(parents=True,exist_ok=True)
    target=OUT/'baseline_before.json'
    if target.exists():raise RuntimeError('Never replace baseline')
    data={'time':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
          'head':git('rev-parse','HEAD').strip(),'branch':git('branch','--show-current').strip(),
          'main':git('rev-parse','main').strip(),'origin_main_local':git('rev-parse','origin/main').strip(),
          'status':git('status','--short'),'main_status':git('status','--short',root=Path('F:/EMR-Platform')),
          'worktrees':git('worktree','list'),'history':git('log','-6','--oneline','--decorate'),
          'protected':verify_freeze.inventory(),'recognition':module_files()}
    with zipfile.ZipFile(OUT/'recognition_before.zip','w',zipfile.ZIP_DEFLATED) as z:
        for name in data['recognition']:z.write(MODULE/name,name)
    dist=ROOT/'ui/dist'
    with zipfile.ZipFile(OUT/'production_dist_before.zip','w',zipfile.ZIP_DEFLATED) as z:
        for p in dist.rglob('*'):
            if p.is_file():z.write(p,p.relative_to(dist))
    target.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    (OUT/'git_status_before.txt').write_text(data['status'],encoding='utf8')
    print(json.dumps({'head':data['head'],'branch':data['branch'],'protected_files':len(data['protected']),'backup':str(OUT/'recognition_before.zip')},ensure_ascii=False))
def final():
    b=json.loads((OUT/'baseline_before.json').read_text(encoding='utf8'))
    actual=verify_freeze.inventory()
    for p in b['protected']:
        if p not in actual and Path(p).is_file():actual[p]=sha(Path(p))
    changed=[p for p,h in b['protected'].items() if actual.get(p)!=h]
    added=sorted(set(actual)-set(b['protected']))
    module=module_files()
    source_changes=[p for p,h in module.items() if b['recognition'].get(p)!=h]
    removed=sorted(set(b['recognition'])-set(module))
    status=git('status','--short')
    baseline_diff=git('diff','--name-status','main','--','ui/src/app','ui/src/shared','ui/src/modules/reconstruction','ui/src/modules/prediction','reconstruction','prediction','backend','runtime')
    r={'passed':not changed and not added and not baseline_diff and git('rev-parse','HEAD').strip()==b['head'],
       'branch':git('branch','--show-current').strip(),'baseline_commit':b['main'],'head':git('rev-parse','HEAD').strip(),
       'protected_files':len(b['protected']),'changed_or_removed':changed,'added':added,'protected_diff_vs_main':baseline_diff,
       'recognition_changes_this_round':source_changes,'recognition_removed':removed,
       'before_hashes':b['protected'],'after_hashes':actual,
       'scope':'tracked/nonignored source in both platform checkouts; algorithm source/models and selected history; generated worktree ui/dist intentionally rebuilt; caches/runtime heartbeat excluded'}
    (OUT/'protected_modules_hash_check.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf8')
    (OUT/'git_status_final.txt').write_text(status,encoding='utf8')
    summary='HEAD/main: '+r['head']+'\n\n'+git('diff','--stat','main')+'\n'+git('diff','--name-status','main')+'\nUntracked:\n'+git('ls-files','--others','--exclude-standard')+'\nThis round:\n'+'\n'.join(source_changes)+'\n\nProtected vs main:\n'+(baseline_diff or '(no differences)\n')
    (OUT/'git_diff_summary.txt').write_text(summary,encoding='utf8')
    print(json.dumps({k:v for k,v in r.items() if k not in ['before_hashes','after_hashes']},ensure_ascii=False,indent=2))
    assert r['passed']
if __name__=='__main__':initial() if sys.argv[1]=='before' else final()
