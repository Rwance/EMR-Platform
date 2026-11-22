"""预测版本查询、受控数组切片及结果下载；不重算模型或混入其他历史版本。"""
from pathlib import Path
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import FileResponse
from emr.common import clean

router = APIRouter(prefix='/results')


@router.get('')
def versions(request: Request):
    with request.app.state.store.connect() as connection:
        rows = connection.execute("SELECT id,status,progress,message,error,config,created FROM runs WHERE task='prediction' ORDER BY created DESC").fetchall()
    import json
    return [{**dict(row),'config':json.loads(row['config'])} for row in rows]


def prediction_result(store, identifier: str):
    if store.run(identifier)['task'] != 'prediction':
        raise HTTPException(422,'不是预测结果版本')
    return store.result(identifier)


@router.get('/{identifier}')
def result(identifier: str, request: Request):
    return clean(prediction_result(request.app.state.store,identifier))


@router.get('/{identifier}/grid')
def grid(identifier: str, request: Request, index: int):
    from emr.calculation.storage import load_array
    import numpy as np
    store = request.app.state.store
    result = prediction_result(store,identifier)
    if result['metadata']['task_kind']!='field' or not 0<=index<len(result['predictions']):
        raise HTTPException(422,'场强预测索引无效')
    references = result['predictions'][index]['array_references']
    return {name:clean(np.asarray(load_array(references[name],store.data))) for name in ('values','state') if name in references}


@router.get('/{identifier}/download')
def download(identifier: str, request: Request):
    store = request.app.state.store
    prediction_result(store,identifier)
    return FileResponse(Path(store.run(identifier)['result_path'])/'result.zip',filename=identifier+'.zip',media_type='application/zip')
