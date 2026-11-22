"""逐频率/已有高度层的最后可用网格保持基线；保留掩码、校准和外推状态，不制造新高度。"""
from emr.prediction.shared import field_available_time_ns


def forecast(result: dict, cutoff_ns: int, configuration: dict) -> dict:
    """输入已发布场图；输出同几何同数组引用的五个预测时刻，模型性质显式为保持基线。"""
    groups = {}
    history = []
    for selected in result.get('slices',[]):
        if not selected.get('supported_fraction',0) or field_available_time_ns(selected)>cutoff_ns:
            continue
        identity = (selected['frequency_hz'],selected.get('bandwidth_hz'),selected.get('layer_z_m'),
                    selected.get('height_m'),selected.get('height_datum'),selected.get('polarization'),selected.get('detector'))
        history.append(selected)
        if identity not in groups or int(selected['time_ns']) > int(groups[identity]['time_ns']):
            groups[identity] = selected
    predictions = []
    for selected in groups.values():
        for minute in configuration['horizons_minutes']:
            future_ns = cutoff_ns+minute*configuration['seconds_per_minute']*configuration['nanoseconds_per_second']
            time_shift_s = (future_ns-int(selected['time_ns']))/configuration['nanoseconds_per_second']
            predictions.append({**selected,'history_slice_id':selected['slice_id'],
                'slice_id':f"{selected['slice_id']}:forecast:{minute}",
                'time_ns':str(future_ns),
                'history_time_ns':selected['time_ns'],'horizon_minutes':minute,
                'history_data_age_s':selected.get('data_age_s'),
                'data_age_s':(future_ns-field_available_time_ns(selected))/configuration['nanoseconds_per_second'],
                'history_support_time_offsets_s':selected.get('support_time_offsets_s'),
                'support_time_offsets_s':[[offset-time_shift_s for offset in group] for group in selected.get('support_time_offsets_s',[])],
                'history_temporal_basis':selected.get('temporal_basis'),'temporal_basis':'forecast_persistence',
                'spatial_support_basis':'inherited_history_geometry_not_forecast_validation',
                'forecast_model':configuration['field_model'],'forecast_uncertainty_db':None,
                'point_type':'forecast','forecast_note':'最后可用网格保持基线；相同数值是模型输出，不表示未来场已实测'})
    return {'history':history,'predictions':predictions,'origin_lon_lat_alt':result.get('origin_lon_lat_alt'),
            'vertical_definition':result.get('vertical_definition'),'engineering_estimate':result.get('engineering_estimate'),
            'backtest':{'mae_db':None,'reason':'尚无同测量条件独立未来网格，不计算现场精度'},
            'limitations':['保持模型不刻画发射开关、运动与环境变化','保留历史外推/工程估计属性及缺值，不生成新高度层']}
