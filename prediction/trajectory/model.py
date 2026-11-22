"""轨迹末段恒速基线：历史定位点→未来分钟位置；不推断身份、不补未知高度或误差。

仅末个连续分段参与拟合，使用最后两点；模型说明见docs/stage_ui_contract.md。
"""
from collections import defaultdict
import numpy as np


def forecast(result: dict, cutoff_ns: int, configuration: dict) -> dict:
    """输入UTC纳秒和m坐标；输出每目标五点，未知U/误差为null，保留输入身份质量。"""
    grouped = defaultdict(list)
    for point in result.get('points',[]):
        if int(point['time_ns']) <= cutoff_ns:
            grouped[point['track_id']].append(point)
    predictions, history, failures = [], [], []
    scale = configuration['nanoseconds_per_second']
    for track_id, points in grouped.items():
        points.sort(key=lambda point:int(point['time_ns']))
        last = points[-1]
        segment = [point for point in points if point['segment_id']==last['segment_id']]
        # 同时刻记录不能通过极小Δt制造巨大速度
        distinct = {int(point['time_ns']):point for point in segment}
        segment = list(distinct.values())
        age_s = (cutoff_ns-int(last['time_ns']))/scale
        if len(segment) < configuration['minimum_velocity_points'] or age_s > configuration['maximum_velocity_interval_s']:
            failures.append({'track_id':track_id,'reason':'末段不足两个不同时间点，或最后观测距截止过久'})
            continue
        first, last = segment[-2:]
        duration_s = (int(last['time_ns'])-int(first['time_ns']))/scale
        if duration_s > configuration['maximum_velocity_interval_s']:
            failures.append({'track_id':track_id,'reason':'末两点间隔超过配置上限，不跨长断档估计速度'})
            continue
        dimension = min(len(first['position_m']),len(last['position_m']))
        positions = np.asarray([first['position_m'][:dimension],last['position_m'][:dimension]],dtype=float)
        if not np.isfinite(positions).all():
            failures.append({'track_id':track_id,'reason':'坐标包含无效值'})
            continue
        velocity = (positions[1]-positions[0])/duration_s
        history.extend(points)
        for minute in configuration['horizons_minutes']:
            future_ns = cutoff_ns+minute*configuration['seconds_per_minute']*scale
            position = positions[1]+velocity*((future_ns-int(last['time_ns']))/scale)
            predictions.append({'record_id':f'{track_id}:{minute}','track_id':track_id,
                'segment_id':last['segment_id'],'source_id':last.get('source_id'),
                'horizon_minutes':minute,'time_ns':str(future_ns),'position_m':position.tolist(),
                'model':configuration['trajectory_model'],'position_uncertainty_m':None,
                'cutoff_position_m':(positions[1]+velocity*age_s).tolist(),
                'fix_identity_state':last.get('fix_identity_state'),'relative_time_only':last.get('relative_time_only'),
                'input_record_ids':[first['record_id'],last['record_id']],'quality':last.get('quality'),
                'point_type':'forecast','uncertainty_note':'恒速基线未提供经标定的不确定度'})
    return {'history':history,'predictions':predictions,'failures':failures,
            'backtest':{'position_rmse_m':None,'reason':'未提供独立未来真值；不把历史拟合误差称为预测精度'},
            'origin_lon_lat_alt':result.get('origin_lon_lat_alt'),
            'coordinate_definition':result.get('coordinate_definition','沿用第一阶段米制坐标；地理转换须使用该版本原点'),
            'limitations':['恒速是明确选择的基线，转弯/停止/身份错误将导致外推偏差','每分钟一个位置；连线仅供阅读，不代表逐秒运行','二维输入不生成高度']}
