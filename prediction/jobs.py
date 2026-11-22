"""单worker预测任务发布及导出；输入锁定历史版本，输出不可变结果与逐文件校验清单。

API不执行数值模型；失败/恢复沿用运行表，原始结果和数组不覆盖。
"""
import importlib
import json
import shutil
import zipfile
from pathlib import Path
from emr.common import write_json, digest, utcnow, BUILD_ID, inside


def execute_prediction(store, run: dict):
    """执行单项基线并原子发布；任何失败保留明确失败状态，不登记成功空函数。"""
    temporary = store.data/'tmp'/run['id']
    try:
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir()
        configuration = run['config']
        parent = store.run(configuration['parent_run_id'])
        result = store.result(parent['id'])
        store.update(run['id'],progress=10,message='读取对应第一阶段已发布版本')
        model = importlib.import_module('emr.prediction.'+configuration['task_kind']+'.model')
        source = result
        if configuration['task_kind']=='occupancy':
            from emr.calculation.storage import record_rows
            source = record_rows(store,parent['id'],'OccupancyDecision')
        predicted = model.forecast(source,int(configuration['cutoff_ns']),configuration['configuration'])
        predicted['history_quality'] = result.get('quality')
        predicted['history_limitations'] = result.get('limitations',[])
        if not predicted['predictions']:
            raise ValueError('模型没有可用输出：'+json.dumps(predicted.get('failures',[]),ensure_ascii=False))
        predicted['metadata'] = {'run_id':run['id'],'parent_run_id':parent['id'],
            'task_kind':configuration['task_kind'],'cutoff_ns':configuration['cutoff_ns'],
            'configuration':configuration,'created':utcnow(),'build_id':BUILD_ID,
            'parent_result_sha256':digest(Path(parent['result_path'])/'result.json')}
        write_json(temporary/'result.json',predicted)
        # 每个数组只导出一次；结果引用保留原URI与SHA，以便追溯历史网格
        members = {}
        for selected in predicted.get('predictions',[]):
            for reference in selected.get('array_references',{}).values():
                source_path = inside(store.data,reference['uri'])
                if digest(source_path)!=reference['sha256']:
                    raise ValueError('历史数组校验失败')
                members['arrays/'+reference['sha256']+'.npy'] = source_path
        write_json(temporary/'array_manifest.json',{name:digest(path) for name,path in members.items()})
        package_checksums = {name:digest(path) for name,path in members.items()}
        package_checksums.update({name:digest(temporary/name) for name in ('result.json','array_manifest.json')})
        write_json(temporary/'manifest.json',{'format':'forecast-package-v1','run_id':run['id'],'files':package_checksums})
        package = temporary/'result.zip'
        with zipfile.ZipFile(package,'w',zipfile.ZIP_DEFLATED) as archive:
            archive.write(temporary/'result.json','result.json')
            archive.write(temporary/'array_manifest.json','array_manifest.json')
            archive.write(temporary/'manifest.json','manifest.json')
            for name,path in members.items():
                archive.write(path,name)
        with zipfile.ZipFile(package) as archive:
            if archive.testzip() is not None:
                raise ValueError('预测结果包回读失败')
            import hashlib
            for name, checksum in package_checksums.items():
                if hashlib.sha256(archive.read(name)).hexdigest()!=checksum:
                    raise ValueError('预测结果包成员SHA校验失败：'+name)
        status = 'partial' if predicted.get('failures') else 'succeeded'
        write_json(temporary/'artifact_manifest.json',{'request_hash':run['config_hash'],
            'publish_status':status,'files':{path.name:digest(path) for path in temporary.iterdir() if path.is_file()}})
        final = store.data/'runs'/run['id']
        if final.exists():
            raise ValueError('预测版本目录已存在，拒绝覆盖')
        temporary.replace(final)
        store.update(run['id'],status=status,progress=100,result_path=str(final),message='基线预测已发布；实际未来精度未验证',error=None)
    except Exception as error:
        store.update(run['id'],status='failed',error=f'{type(error).__name__}: {error}',message='预测失败；未发布未来结果')
        raise
