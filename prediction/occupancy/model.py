"""有效历史分钟占用率保持基线；从判决区间统计，不把未观测当空闲，不预测IQ/PSD。"""
from collections import defaultdict


def union_duration(intervals: list[tuple[int,int]]) -> int:
    """半开纳秒区间并集长度；重复/重叠不会重复计数。"""
    total = 0
    right = None
    for start, end in sorted(intervals):
        if right is None or start >= right:
            total += end-start
        elif end > right:
            total += end-right
        right = max(end,right) if right is not None else end
    return total


def forecast(decisions, cutoff_ns: int, configuration: dict) -> dict:
    """输入真实判决流；按截止向前的分钟窗求并集，输出覆盖率与未来0～1占用率。"""
    minute_ns = configuration['seconds_per_minute']*configuration['nanoseconds_per_second']
    groups = defaultdict(lambda: {'valid':[],'occupied':[]})
    descriptors = {}
    for row in decisions:
        if row['state'] not in ('OCCUPIED','IDLE'):
            continue
        start, end = int(row['start_ns']), min(int(row['end_ns']),cutoff_ns)
        if start >= end:
            continue
        identity = (row['station_id'],row['channel_id'])
        previous_quality = descriptors.get(identity,{}).get('quality',0)
        descriptors[identity] = {key:row.get(key) for key in ('station_id','channel_id','frequency_low_hz','frequency_high_hz')}
        descriptors[identity]['quality'] = previous_quality | int(row.get('quality') or 0)
        first_bin = (start-cutoff_ns)//minute_ns
        last_bin = (end-1-cutoff_ns)//minute_ns
        for bin_index in range(first_bin,last_bin+1):
            left = cutoff_ns+bin_index*minute_ns
            interval = (max(start,left),min(end,left+minute_ns))
            group = groups[(*identity,bin_index)]
            group['valid'].append(interval)
            if row['state']=='OCCUPIED':
                group['occupied'].append(interval)
    history, predictions, errors = [], [], []
    for identity, descriptor in descriptors.items():
        observed = []
        for group_key, intervals in groups.items():
            if group_key[:2] != identity:
                continue
            valid_ns = union_duration(intervals['valid'])
            ratio = union_duration(intervals['occupied'])/valid_ns if valid_ns else None
            observed.append({**descriptor,'time_ns':str(cutoff_ns+(group_key[2]+1)*minute_ns),
                'occupancy_ratio':ratio,'valid_s':valid_ns/configuration['nanoseconds_per_second'],
                'coverage_ratio':valid_ns/minute_ns,'point_type':'history'})
        observed.sort(key=lambda row:int(row['time_ns']))
        history.extend(observed)
        if not observed:
            continue
        errors.extend(abs(right['occupancy_ratio']-left['occupancy_ratio']) for left,right in zip(observed,observed[1:])
                      if int(right['time_ns'])-int(left['time_ns'])==minute_ns)
        latest = observed[-1]
        for minute in configuration['horizons_minutes']:
            predictions.append({**descriptor,'time_ns':str(cutoff_ns+minute*minute_ns),'horizon_minutes':minute,
                'occupancy_ratio':latest['occupancy_ratio'],'model':configuration['occupancy_model'],
                'history_coverage_ratio':latest['coverage_ratio'],'confidence':None,'point_type':'forecast'})
    return {'history':history,'predictions':predictions,'backtest':{
        'mae':sum(errors)/len(errors) if errors else None,'denominator':len(errors),
        'definition':'相邻有效分钟的一步保持回测；缺失分钟不参与，不能代表独立未来测试'},
        'limitations':['未来分钟占用率是最后有效历史分钟的保持基线，不是未来IQ或PSD',
                        '低覆盖输入保留低覆盖说明；没有数据的分钟不当作0']}
