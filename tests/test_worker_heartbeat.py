import json
from emr import worker

def test_transient_windows_replace_denial_does_not_lose_heartbeat(tmp_path,monkeypatch):
    original=worker.os.replace;calls=[]
    def blocked_twice(src,dest):
        calls.append(1)
        if len(calls)<=2:raise PermissionError('TEST WinError 5 reader holds file')
        return original(src,dest)
    monkeypatch.setattr(worker.os,'replace',blocked_twice)
    assert worker.publish_heartbeat(tmp_path,delay_s=0)
    assert json.loads((tmp_path/'worker_heartbeat.json').read_text())['pid']==worker.os.getpid()
    assert not (tmp_path/'worker_heartbeat.tmp').exists()

def test_persistent_denial_keeps_old_json_and_next_cycle_can_recover(tmp_path,monkeypatch,capsys):
    assert worker.publish_heartbeat(tmp_path)
    before=(tmp_path/'worker_heartbeat.json').read_bytes();original=worker.os.replace
    def deny(*args):raise PermissionError('TEST persistent file lock')
    monkeypatch.setattr(worker.os,'replace',deny)
    assert worker.publish_heartbeat(tmp_path,attempts=2,delay_s=0) is False
    assert (tmp_path/'worker_heartbeat.json').read_bytes()==before
    assert 'will retry next cycle' in capsys.readouterr().err
    monkeypatch.setattr(worker.os,'replace',original)
    assert worker.publish_heartbeat(tmp_path)
