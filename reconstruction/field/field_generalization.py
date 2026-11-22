"""冻结真实接收估值的逐站/跨时段诊断。训练集与被留出记录隔离，不读取官方50点答案。

专家审查S07：评估的是工程接收估值的一致性，不能代替独立标定仪器的绝对场强验收。
"""
import copy
from pathlib import Path
import numpy as np
from ..common import BUILD_ID, digest
from ..workbench.runner import atomic_json
from .configuration import parameters, rules, nanoseconds_per_second
from .field_gp import RadioMapEstimator
from .storage import load_array, record_rows


def generalization_metrics(records: list[dict]) -> dict:
    """dB误差含所有留出项分母，缺失不获3/6dB达标；同时报告可算误差和覆盖。审查S07。"""
    errors = np.array([row['error_db'] for row in records if row.get('error_db') is not None])
    absolute = np.abs(errors)
    total = len(records)
    return {'evaluation_count': total, 'predicted_count': len(errors), 'missing_count': total-len(errors),
        'coverage_ratio': len(errors)/total if total else None,
        'mae_db': float(absolute.mean()) if len(errors) else None,
        'rmse_db': float(np.sqrt(np.mean(errors**2))) if len(errors) else None,
        'absolute_error_quantiles_db': np.quantile(absolute, parameters()['error_quantiles']).tolist() if len(errors) else [],
        'within_3_db_ratio_all_points': float((absolute<=rules()['field']['scoring_error_limits_db'][0]).sum()/total) if total else None,
        'within_6_db_ratio_all_points': float((absolute<=rules()['field']['scoring_error_limits_db'][1]).sum()/total) if total else None}


def refit_without_group(positions, values, variances, groups: list[set[str]], held_group: str, configuration: dict) -> list[dict]:
    """同切片整站留出；重新估计训练均值，禁止被留出值泄漏到均值/残差/核拟合。"""
    held = np.array([held_group in group for group in groups])
    training = ~held
    if not training.any():
        return [{'group': held_group, 'point_index': int(index), 'error_db': None, 'reason': '留出后无训练位置'} for index in np.flatnonzero(held)]
    model = RadioMapEstimator.fit(positions[training], values[training], np.sqrt(variances[training]), copy.deepcopy(configuration))
    prediction = model.predict(positions[held])
    return [{'group': held_group, 'point_index': int(index), 'reference_dbv_per_m': float(values[index]),
             'predicted_dbv_per_m': float(predicted) if np.isfinite(predicted) else None,
             'error_db': float(predicted-values[index]) if np.isfinite(predicted) else None,
             'prediction_state': int(state)}
            for index, predicted, state in zip(np.flatnonzero(held), prediction['values'], prediction['state'])]


def evaluate_field_generalization(store, run_id: str) -> dict:
    """返回逐站留出/前一时段预测后一时段的JSON报告；不修改冻结场图和评分。审查S07。"""
    run = store.run(run_id)
    result = store.result(run_id)
    observations = {row['observation_id']: row for row in record_rows(store, run_id, 'CalibratedFieldObservation')}
    spatial_records, temporal_records = [], []
    prior_slices = {}
    for selected in sorted(result['slices'], key=lambda row:int(row['time_ns'])):
        if selected.get('model', {}).get('algorithm') != 'matern_5_2_residual_gp':
            continue
        if selected['model']['mean_model']['kind'] != 'constant':
            raise ValueError('此诊断入口只支持训练常数均值；传播均值须在每折重新拟合先验，不能复用全训练参数')
        arrays = {name.removeprefix('model_'):load_array(reference, store.data) for name,reference in selected['array_references'].items() if name.startswith('model_')}
        positions, values, variances = arrays['training_positions_m'], arrays['training_values_dbv_per_m'], arrays['training_variances_db2']
        configuration = copy.deepcopy(selected['model']['configuration'])
        groups = [{observations[identifier]['station_id'] for identifier in identifiers if identifier in observations} for identifiers in selected['support_observation_ids']]
        for index, group in enumerate(groups):
            if not group:
                group.add('unknown_station_position:'+str(tuple(positions[index])))
        for held_group in sorted(set().union(*groups)):
            spatial_records.extend({**row,'slice_id':selected['slice_id']} for row in refit_without_group(positions,values,variances,groups,held_group,configuration))
        condition = tuple(str(selected.get(key)) for key in ('frequency_hz','bandwidth_hz','height_m','height_datum','height_reference','polarization','detector'))
        previous = prior_slices.get(condition)
        maximum_gap_s = configuration['time_tolerance_s']*2
        age_s = (int(selected['time_ns'])-int(previous[0]['time_ns']))/nanoseconds_per_second() if previous else None
        prediction = previous[1].predict(positions) if previous and 0<age_s<=maximum_gap_s else None
        for index, reference in enumerate(values):
            predicted = float(prediction['values'][index]) if prediction is not None else None
            temporal_records.append({'slice_id':selected['slice_id'],'point_index':index,'data_age_s':age_s,
                'error_db':predicted-float(reference) if predicted is not None and np.isfinite(predicted) else None,
                'reason':None if predicted is not None else '无足够接近且同测量定义的前一切片；不跨长断档'})
        prior_slices[condition] = (selected, RadioMapEstimator.restore(selected['model'], arrays))
    report = {'run_id':run_id,'build_id':BUILD_ID,'parent_result_sha256':digest(Path(run['result_path'])/'result.json'),
        'spatial':generalization_metrics(spatial_records),'temporal':generalization_metrics(temporal_records),
        'spatial_records':spatial_records,'temporal_records':temporal_records,
        'interpretation':'真实接收工程估值的诊断；未解决绝对校准、同步或高度误差；不是独立现场精度或正式50点评分。整站留出后均值重新拟合，未随机拆分同站近邻记录。'}
    target=store.data/'reports'/'field_generalization'/(run_id+'.json')
    target.parent.mkdir(parents=True,exist_ok=True)
    atomic_json(target,report)
    return report
