"""统一实验工作区的版本引用。只保存显式关联，不改原结果，不按时间/频率猜测同一实验。"""
import json
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .common import uid, utcnow

TASKS=('occupancy','field','trajectory')


class WorkspaceSelection(BaseModel):
    """命名实验工作区；三类结果可独立为空，关联不意味着坐标、时频或源身份已验证。"""
    model_config=ConfigDict(extra='forbid')
    name: str = Field(min_length=1,max_length=150)
    runs: dict[str,str]


def describe_workspace(store, identifier: str, name: str, runs: dict, saved: bool) -> dict:
    """检查引用，返回导入会话及关联依据；跨会话保持待核实，禁止默认叠加。"""
    if set(runs)-set(TASKS):
        raise HTTPException(422,'工作区包含未知子任务')
    selected={}
    sessions=set()
    for task,run_id in runs.items():
        if not run_id:
            continue
        with store.connect() as connection:
            if connection.execute('SELECT 1 FROM removed_calculation_records WHERE run_id=?',(run_id,)).fetchone():
                raise HTTPException(422,'关联版本已从平台记录中移除：'+run_id)
        run=store.run(run_id)
        if run['task']!='raw_compute' or run['config'].get('task_kind')!=task:
            raise HTTPException(422,'工作区结果类型不匹配：'+task)
        selected[task]={'id':run_id,'name':run['config'].get('name'),
                        'session_id':run['config'].get('session_id'),'status':run['status']}
        sessions.add(run['config'].get('session_id'))
    if not selected:
        raise HTTPException(422,'至少选择一个真实重建版本')
    return {'id':identifier,'name':name,'runs':{task:row['id'] for task,row in selected.items()},
        'versions':selected,'saved':saved,'association_state':'same_import_session' if len(sessions)==1 and None not in sessions else 'manual_unverified',
        'association_notice':'同一导入会话，空间叠加仍需核对时频及坐标' if len(sessions)==1 and None not in sessions else '手动关联的跨会话结果；尚未证实同一实验，不自动叠图或确认同源'}


def mount_workspaces(app,store):
    """单库保存工作区引用；GET对实际历史会话生成只读候选，不自动创建计算。"""
    with store.connect() as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS analysis_workspaces(id TEXT PRIMARY KEY,name TEXT,runs TEXT,updated TEXT)')
    router=APIRouter(prefix='/api/workspaces',tags=['实验工作空间'])

    @router.get('')
    def list_workspaces():
        with store.connect() as connection:
            saved=connection.execute('SELECT * FROM analysis_workspaces ORDER BY updated DESC').fetchall()
            rows=connection.execute("""SELECT id,config FROM runs WHERE task='raw_compute'
                AND status IN ('succeeded','partial') AND id NOT IN (SELECT run_id FROM removed_calculation_records)
                ORDER BY created DESC""").fetchall()
        output=[]
        for row in saved:
            try:
                output.append(describe_workspace(store,row['id'],row['name'],json.loads(row['runs']),True))
            except (KeyError,HTTPException) as error:
                output.append({'id':row['id'],'name':row['name'],'runs':{},'versions':{},'saved':True,
                               'association_state':'invalid_reference','association_notice':str(error)})
        sessions={}
        for row in rows:
            configuration=json.loads(row['config'])
            session=configuration.get('session_id')
            if not session:
                continue
            entry=sessions.setdefault(session,{'name':configuration.get('name',session),'runs':{}})
            entry['runs'].setdefault(configuration['task_kind'],row['id'])
        output.extend(describe_workspace(store,'session:'+identifier,entry['name'],entry['runs'],False)
                      for identifier,entry in sessions.items())
        return output

    @router.post('',status_code=201)
    def create_workspace(body: WorkspaceSelection):
        workspace=describe_workspace(store,uid('workspace-'),body.name,body.runs,True)
        with store.connect() as connection:
            connection.execute('INSERT INTO analysis_workspaces VALUES(?,?,?,?)',
                (workspace['id'],body.name,json.dumps(workspace['runs']),utcnow()))
        return workspace

    @router.put('/{identifier}')
    def update_workspace(identifier: str,body: WorkspaceSelection):
        workspace=describe_workspace(store,identifier,body.name,body.runs,True)
        with store.connect() as connection:
            if not connection.execute('SELECT 1 FROM analysis_workspaces WHERE id=?',(identifier,)).fetchone():
                raise HTTPException(404,'工作区不存在')
            connection.execute('UPDATE analysis_workspaces SET name=?,runs=?,updated=? WHERE id=?',
                               (body.name,json.dumps(workspace['runs']),utcnow(),identifier))
        return workspace

    app.include_router(router)
