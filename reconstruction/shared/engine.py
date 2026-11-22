"""三任务调度内部计算：原地/上传文件→有限片段→规范实体→派生结果。

评分参考被输入层排除；不全量物化IQ。依据stage2_plan第1至3节。
"""
from itertools import islice

import numpy as np

from ..common import Quality, config_hash, read_json
from ..workbench.runner import check_run_control
from .configuration import parameters, rules, nanoseconds_per_second
from .inputs import source_observations, validate_file, calibration_records, is_reference, source_record_range
from .storage import commit_chunk, initialize_storage, store_array, record_rows, save_records, source_cursor, load_array
from .occupancy import decide_frame, interval_summary, activity_events
from .field import normalize_field_observations, reconstruct_slice
from .trajectory import prepare_fixes, track_fixes
from .field_checkpoint import recover_or_compute_slice
from .background import apply_background


def compute_chunk(store, run: dict, source: dict, observations: list[dict], folder) -> tuple:
    """每片段生成标量实体和必要计数数组；输入PSD不会全量持久化。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    records, frame_ids, arrays, bin_groups = [], [], [], {}
    if run['config']['task_kind'] == 'field':
        from .field_receiver import expand_loc_receivers, expand_dp_receiver
        expanded_observations = []
        for observation in observations:
            if observation['record_kind'] == 'LocationFixCandidate' and 'receivers' in observation:
                expanded_observations.extend(expand_loc_receivers(observation))
            elif observation['record_kind'] == 'BearingObservationCandidate' and 'received_level_dbuv' in observation:
                expanded_observations.append(expand_dp_receiver(observation))
            elif observation['record_kind'] == 'SpectrumFrame':
                from .field_frequency import received_band_observation
                try:
                    target_band = run['config']['options'].get('field_target_band')
                    if not target_band:
                        raise ValueError('频谱转场强需要显式field_target_band及接收位置/物理缩放/校准')
                    expanded_observations.append(received_band_observation(observation, target_band))
                except ValueError as error:
                    expanded_observations.append({key: value for key, value in observation.items() if key not in ('arrays', 'psd_linear_per_hz', 'frequency_edges_hz')})
                    expanded_observations[-1].update(record_kind='UnsupportedInput', reason=str(error), quality=int(Quality.UNSUPPORTED))
            else:
                expanded_observations.append(observation)
        observations = expanded_observations
    for observation in observations:
        check_run_control(store, run['id'])
        apply_background(store, run, observation)
        options=run['config']['options']
        # 方案第6章：接收机名义时钟在绑定校准后才可与UTC任务窗口比较
        deferred_time = run['config']['task_kind'] == 'field' and observation.get('record_kind') == 'ReceiverFieldObservation'
        if observation.get('record_kind')!='StationPose' and not deferred_time and observation.get('time_ns') is not None:
            observation_start=int(observation['time_ns'])
            observation_end=int(observation.get('end_ns',observation_start+1))
            tolerance=parameters()['field']['time_tolerance_s']*nanoseconds_per_second() if run['config']['task_kind']=='field' else 0
            if ('start_ns' in options and observation_end<=int(options['start_ns'])-tolerance) or ('end_ns' in options and observation_start>=int(options['end_ns'])+tolerance):
                continue
        if run['config']['task_kind'] == 'occupancy' and observation.get('record_kind') == 'SpectrumFrame':
            if options.get('analysis_profile') == 'competition' and (
                int(observation['time_ns']) < int(options['start_ns']) or int(observation['end_ns']) > int(options['end_ns'])):
                observation['quality'] = int(observation.get('quality',0)) | int(Quality.INVALID | Quality.TIME_UNCERTAIN)
            decisions, counts = decide_frame(observation, run['config']['options'])
            with store.connect() as connection:
                duplicate = connection.execute('SELECT 1 FROM calculation_frames WHERE run_id=? AND frame_id=?', (run['id'], counts['frame_id'])).fetchone()
            if duplicate or counts['frame_id'] in frame_ids:
                continue
            frame_ids.append(counts['frame_id'])
            records.extend(decisions)
            grid_id = config_hash([counts['station_id'], counts['frequency_edges_hz'].tolist()])
            if grid_id not in bin_groups:
                bin_groups[grid_id] = counts
            else:
                bin_groups[grid_id]['valid_counts'] += counts['valid_counts']
                bin_groups[grid_id]['occupied_counts'] += counts['occupied_counts']
                bin_groups[grid_id]['time_ns'] = str(min(int(bin_groups[grid_id]['time_ns']), int(counts['time_ns'])))
                bin_groups[grid_id]['end_ns'] = str(max(int(bin_groups[grid_id]['end_ns']), int(counts['end_ns'])))
            if not any(record.get('record_kind') == 'SpectrumPreview' and record.get('grid_id') == grid_id for record in records):
                references = {name:store_array(folder, name, values) for name, values in counts['preview_arrays'].items()}
                arrays.extend(references.values())
                records.append({'record_kind':'SpectrumPreview','record_id':observation['observation_id'], 'time_ns':observation['time_ns'],
                                'array_references':references,'source_file_id':source['id'],'grid_id':grid_id,'quality':observation.get('quality',0),
                                'value_unit': observation.get('psd_unit', observation.get('value_unit'))})
        else:
            metadata = {key:value for key,value in observation.items() if key not in ('arrays','frequency_sample_hz','received_native_values','psd_linear_per_hz','noise_linear_per_hz','frequency_edges_hz','valid_mask')}
            metadata['record_kind'] = metadata.get('record_kind') or 'UnsupportedInput'
            records.append(metadata)
    for grid_id, counts in bin_groups.items():
        references = {name:store_array(folder, grid_id + '_' + name, counts[name]) for name in ('frequency_edges_hz','valid_counts','occupied_counts')}
        arrays.extend(references.values())
        records.append({'record_kind':'FrequencyCountContribution','record_id':config_hash([str(folder),grid_id]),
                        'time_ns': counts['time_ns'], 'end_ns': counts['end_ns'],
                        'grid_id':grid_id,'station_id':counts['station_id'],'array_references':references,
                        'analysis_frequency_low_hz':counts['analysis_frequency_low_hz'],'analysis_frequency_high_hz':counts['analysis_frequency_high_hz']})
    return records, frame_ids, arrays


def ingest_source(store, run: dict, source: dict, source_index: int) -> None:
    """有界读取并按片段检查点提交；恢复不重复计数，源文件变更显式失败。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    cursor = source_cursor(store, run['id'], source['id'])
    base,maximum=source_record_range(source,run['config']['sources'],run['config'])
    start = max(cursor,base)
    remaining = maximum - (start-base)
    if remaining <= 0:
        return
    observations = source_observations(source, run['config']['sources'], run['config'], start, remaining)
    while True:
        check_run_control(store, run['id'])
        chunk = list(islice(observations, parameters()['chunk_records']))
        if not chunk:
            break
        folder = store.data / 'derived' / run['id'] / f'source_{source_index}' / f'chunk_{start}'
        folder.mkdir(parents=True, exist_ok=True)
        records, frame_ids, arrays = compute_chunk(store, run, source, chunk, folder)
        next_record = chunk[-1]['record_index'] + 1
        if next_record-base>parameters()['maximum_observations']:
            raise ValueError('完整读取超过单任务观测限额，未将截取部分宣称完整')
        commit_chunk(store, run['id'], source['id'], next_record, folder, records, frame_ids, arrays)
        start = next_record
        expected_records = min(chunk[-1].get('total_records', maximum), maximum)
        file_fraction = min(1, (next_record-base) / max(1,expected_records))
        progress = int(parameters()['ingestion_progress_maximum'] * (source_index + file_fraction) / len(run['config']['sources']))
        store.update(run['id'], progress=progress, message=f"处理{source['relative_path']}，已到记录{next_record}")
        with store.connect() as connection:
            count = connection.execute('SELECT count(*) FROM calculation_rows WHERE run_id=?', (run['id'],)).fetchone()[0]
        if count > parameters()['maximum_decisions']:
            raise ValueError('计算记录数超过配置资源上限，请缩小时间/频率范围')
    validate_file(source)


def compute_occupancy_result(store, run: dict) -> dict:
    """跨帧/跨文件去重统计与事件；不平均比例，完整窗口未知时返回null。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    with store.connect() as connection:
        groups = list(connection.execute("SELECT DISTINCT station_id,channel_id FROM calculation_rows WHERE run_id=? AND record_kind='OccupancyDecision'", (run['id'],)))
        extent = connection.execute("SELECT min(time_ns),max(CAST(json_extract(payload,'$.end_ns') AS INTEGER)) FROM calculation_rows WHERE run_id=? AND record_kind IN ('OccupancyDecision','FrequencyCountContribution')", (run['id'],)).fetchone()
    if not groups:
        window_start = run['config']['options'].get('start_ns', str(extent[0]) if extent[0] is not None else None)
        window_end = run['config']['options'].get('end_ns', str(extent[1]) if extent[1] is not None else None)
        missing_sources = source_statistics(store, run, int(window_start), int(window_end)) if window_start is not None and window_end is not None else []
        return {'summaries':[], 'events_count':0, 'regional':[], 'source_statistics':missing_sources, 'point_statistics': combine_frequency_counts(store, run),
                'window_start_ns': window_start, 'window_end_ns': window_end,
                'limitations':['没有支持完整比赛信道的频谱帧；可用频谱和频点次数仍单独保留'], 'quality':int(Quality.UNSUPPORTED)}
    start_ns = int(run['config']['options'].get('start_ns', extent[0]))
    end_ns = int(run['config']['options'].get('end_ns', extent[1]))
    if end_ns<=start_ns:
        raise ValueError('请求窗口与已有频谱时间范围不形成有效统计区间')
    summaries, event_count = [], 0
    for group in groups:
        check_run_control(store, run['id'])
        decisions = list(record_rows(store, run['id'], 'OccupancyDecision', group['station_id'], group['channel_id']))
        statistic, cells = interval_summary(decisions, start_ns, end_ns)
        channel = {name:decisions[0][name] for name in ('channel_id','frequency_low_hz','frequency_high_hz')}
        summary = {**statistic, **channel, 'station_id':group['station_id'], 'start_ns':str(start_ns), 'end_ns':str(end_ns),
                   'record_kind':'OccupancySummary','record_id':config_hash([group['station_id'],group['channel_id']]),
                   'quality':int(np.bitwise_or.reduce([record['quality'] for record in decisions]))}
        events = activity_events(cells, group['station_id'], channel)
        save_records(store, run['id'], [summary,*events])
        summaries.append(summary)
        event_count += len(events)
    regional=regional_statistics(store,run,groups,start_ns,end_ns)
    quality = int(np.bitwise_or.reduce([summary['quality'] for summary in summaries]))
    if not any(summary['valid_s'] > 0 for summary in summaries):
        quality |= int(Quality.UNSUPPORTED)
    return {'summaries':summaries,'events_count':event_count,'source_statistics':source_statistics(store,run,start_ns,end_ns),
            'regional':regional,'time_frequency_area':time_frequency_area(regional), 'quality':quality, 'point_statistics':combine_frequency_counts(store,run),
            'window_start_ns':str(start_ns),'window_end_ns':str(end_ns),
            'limitations':['占用率分母为有效观测时长，覆盖率另列','无已确认活动—源映射不产生源级占用','估计噪声不代表真实噪声精度已验证']}


def regional_statistics(store,run:dict,groups:list,start_ns:int,end_ns:int)->list:
    """同信道多站可见性区间去重；返回站集合与覆盖率，不代表整个区域无源活动。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    summaries=[]
    for channel_id in sorted({group['channel_id'] for group in groups}):
        decisions=list(record_rows(store,run['id'],'OccupancyDecision',channel_id=channel_id))
        summary,cells=interval_summary(decisions,start_ns,end_ns)
        stations=sorted({decision['station_id'] for decision in decisions if decision['state'] in ('OCCUPIED', 'IDLE')})
        summaries.append({**summary,'channel_id':channel_id,'frequency_low_hz':decisions[0]['frequency_low_hz'],
                          'frequency_high_hz':decisions[0]['frequency_high_hz'],'covered_station_ids':stations,'object_type':'covered_station_visibility'})
        records=[{**cell,'record_kind':'OccupancyCell','channel_id':channel_id,'record_id':config_hash(['region',channel_id,cell['start_ns']])} for cell in cells]
        save_records(store,run['id'],records)
    return summaries


def time_frequency_area(summaries: list[dict]) -> dict:
    """对不重叠比赛信道求Hz·s面积；多站已先去重，不对各站比例取平均。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    occupied = sum((row['frequency_high_hz']-row['frequency_low_hz']) * row['occupied_s'] for row in summaries)
    observed = sum((row['frequency_high_hz']-row['frequency_low_hz']) * row['valid_s'] for row in summaries)
    requested = sum((row['frequency_high_hz']-row['frequency_low_hz']) * row['window_s'] for row in summaries)
    return {'occupied_hz_s': occupied, 'observed_hz_s': observed, 'requested_channel_hz_s': requested,
            'occupancy_ratio': occupied / observed if observed else None,
            'coverage_ratio': observed / requested if requested else None,
            'scope': 'covered_station_visibility_over_defined_channels'}


def source_statistics(store,run:dict,start_ns:int,end_ns:int)->list:
    """仅显式事件—源关联计算源级占用，区间求并集，不靠同频或轨迹位置确认。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from .source_occupancy import source_assignment_statistics
    assignments=list(record_rows(store,run['id'],'SourceChannelAssignment'))
    if assignments:
        if next(record_rows(store,run['id'],'EventSourceAssociation'),None) is not None:
            raise ValueError('一次运行请选择源—信道定义或事件—源映射中的一种')
        return source_assignment_statistics(store,run,assignments,start_ns,end_ns)
    associations=list(record_rows(store,run['id'],'EventSourceAssociation'))
    candidates = {}
    for record in associations:
        if record.get('identity_basis') in ('trusted_external', 'explicit_user_mapping'):
            candidates.setdefault(record['event_id'], set()).add(record['source_id'])
    confirmed = {event_id: next(iter(source_ids)) for event_id, source_ids in candidates.items() if len(source_ids) == 1}
    conflicts = [{'record_kind': 'SourceAssociationConflict', 'record_id': config_hash(['source_conflict', event_id]),
                  'event_id': event_id, 'candidate_source_ids': sorted(source_ids), 'quality': int(Quality.IDENTITY_UNCERTAIN)}
                 for event_id, source_ids in candidates.items() if len(source_ids) > 1]
    save_records(store, run['id'], conflicts)
    if not confirmed:
        return []
    events=list(record_rows(store,run['id'],'SignalEvent'))
    summaries=[]
    for source_id in sorted(set(confirmed.values())):
        selected=[event for event in events if confirmed.get(event['record_id'])==source_id]
        channels={event['channel_id'] for event in selected}
        observed=[decision for channel_id in channels for decision in record_rows(store,run['id'],'OccupancyDecision',channel_id=channel_id)]
        denominator,_=interval_summary(observed,start_ns,end_ns)
        numerator,_=interval_summary([{**event,'state':'OCCUPIED'} for event in selected],start_ns,end_ns)
        valid_s=denominator['valid_s']
        summaries.append({'source_id':source_id,'object_type':'explicit_event_source_mapping','occupied_s':numerator['occupied_s'],
                          'window_s': (end_ns-start_ns)/nanoseconds_per_second(), 'start_ns':str(start_ns), 'end_ns':str(end_ns),
                          'full_window_occupancy_ratio': numerator['occupied_s']/valid_s if valid_s and valid_s == (end_ns-start_ns)/nanoseconds_per_second() else None,
                          'valid_s':valid_s,'channel_occupancy_ratio':numerator['occupied_s']/valid_s if valid_s else None,
                          'observation_coverage_ratio':denominator['observation_coverage_ratio'],'event_ids':[event['record_id'] for event in selected]})
    return summaries


def combine_frequency_counts(store, run: dict) -> list[dict]:
    """逐网格合并次数，驻留内存只含一个频率网格；返回派生数组引用。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    with store.connect() as connection:
        grids = [row[0] for row in connection.execute("SELECT DISTINCT json_extract(payload,'$.grid_id') FROM calculation_rows WHERE run_id=? AND record_kind='FrequencyCountContribution'", (run['id'],))]
    if len(grids) > parameters()['maximum_channels']:
        raise ValueError('采样网格数量超过单任务资源限制，请按频段分批')
    return [combine_one_frequency_grid(store, run['id'], grid_id) for grid_id in grids]


def combine_one_frequency_grid(store, run_id: str, grid_id: str) -> dict:
    """合并一个站点频率网格；分母为有效帧次数，缺失仍为NaN数组/null接口。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    import json
    with store.connect() as connection:
        payloads = connection.execute("SELECT payload FROM calculation_rows WHERE run_id=? AND record_kind='FrequencyCountContribution' AND json_extract(payload,'$.grid_id')=?", (run_id, grid_id))
        counts = None
        for payload in payloads:
            contribution = json.loads(payload['payload'])
            references = contribution['array_references']
            if counts is None:
                counts = {name: np.array(load_array(references[name], store.data)) for name in ('frequency_edges_hz', 'valid_counts', 'occupied_counts')}
                station_id = contribution['station_id']
                frequency_low_hz=contribution.get('analysis_frequency_low_hz')
                frequency_high_hz=contribution.get('analysis_frequency_high_hz')
            else:
                counts['valid_counts'] += load_array(references['valid_counts'], store.data)
                counts['occupied_counts'] += load_array(references['occupied_counts'], store.data)
    ratios = np.divide(counts['occupied_counts'], counts['valid_counts'], out=np.full(counts['valid_counts'].shape, np.nan), where=counts['valid_counts'] > 0)
    centers = (counts['frequency_edges_hz'][:-1] + counts['frequency_edges_hz'][1:]) / 2
    folder = store.data / 'derived' / run_id / 'frequency_statistics'
    references = {name: store_array(folder, grid_id+'_'+name, values) for name, values in {**counts, 'frequency_centers_hz': centers, 'frequency_occupancy_ratio': ratios}.items()}
    return {'grid_id': grid_id, 'station_id': station_id, 'array_references': references,
            'frequency_low_hz':frequency_low_hz,'frequency_high_hz':frequency_high_hz,
            'frequency_point_selection':'center_half_open',
            'frequency_point_count':int(np.count_nonzero((centers>=frequency_low_hz)&(centers<frequency_high_hz))) if frequency_low_hz is not None else int(np.count_nonzero(counts['valid_counts']))}


def task_observations(store, run: dict) -> list[dict]:
    """读取有界任务观测，明确排除参考；源角色由输入协议决定。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    kinds = ('StationPose','FieldObservation','FieldSourcePrior','LocationFix','LocationFixCandidate','BearingObservation','BearingObservationCandidate','ReceiverLevelBundle','ReceivedSpectrumObservation','SpectrumSweep','ReceiverFieldObservation')
    observations = []
    for kind in kinds:
        for observation in record_rows(store,run['id'],kind):
            observations.append(observation)
            if len(observations) > parameters()['maximum_observations']:
                raise ValueError('观测数量超过资源限额，请按实际时段分批')
    poses={record['observation_id']:record for record in observations if record['record_kind']=='StationPose'}
    for record in observations:
        if not record.get('pose_id'):
            continue
        pose=poses.get(record['pose_id'])
        invalid_pose = pose is None or pose.get('time_ns') is None
        if not invalid_pose:
            invalid_pose = bool(pose.get('quality', 0) & int(Quality.MISSING | Quality.INVALID | Quality.TIME_UNCERTAIN))
            invalid_pose |= pose.get('station_id') != record.get('station_id')
            invalid_pose |= abs(int(pose['time_ns'])-int(record['time_ns'])) > parameters()['field']['time_tolerance_s']*nanoseconds_per_second()
        if invalid_pose:
            record['quality'] |= int(Quality.INVALID)
            record['pose_exclusion_reason'] = '采集位姿缺失、质量/测站不符或时间偏移超限'
            continue
        for name in ('x_m','y_m','longitude_deg','latitude_deg','altitude_m'):
            if name in pose:
                record[name]=pose[name]
        if record['record_kind'] in ('FieldObservation', 'ReceiverFieldObservation'):
            from .field_coordinates import POSITION_DEFINITION_FIELDS
            for name in (*POSITION_DEFINITION_FIELDS, 'z_m'):
                if name in pose:
                    record[name] = pose[name]
        if record.get('angle_frame')=='platform_relative' and 'heading_deg' in pose:
            record['azimuth_deg']=(record['azimuth_deg']+pose['heading_deg'])%360
            record['angle_frame']='north_clockwise'
    return [record for record in observations if record['record_kind']!='StationPose']


def origin_for(observations: list[dict], options: dict) -> list[float]:
    """显式原点优先；自动原点只作显示/二维相对计算，不冒充比赛坐标基准。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    if 'origin_lon_lat_alt' in options:
        return options['origin_lon_lat_alt']
    point = next((record for record in observations if record.get('longitude_deg') is not None and record.get('latitude_deg') is not None
                  and np.isfinite([record['longitude_deg'], record['latitude_deg']]).all()
                  and -180 <= record['longitude_deg'] <= 180 and -90 <= record['latitude_deg'] <= 90), None)
    return [point['longitude_deg'],point['latitude_deg'],0] if point else [0,0,0]


def compute_field_result(store, run: dict) -> dict:
    """全场强链路；缺标定时发布受限原因和空支撑掩码，不捏造物理值。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from .field_receiver import prepare_receiver_observations
    from .field_planning import slice_plans
    observations = task_observations(store, run)
    receivers = [row for row in observations if row['record_kind'] == 'ReceiverFieldObservation']
    options = {**parameters()['field'], **run['config']['options']}
    options.pop('engineering_defaults', None)
    from .field_workflow import receiver_origin, describe_field_workflow
    origin = receiver_origin(observations, options) or origin_for(observations, options)
    options['origin_lon_lat_alt'] = origin
    options['source_priors'] = [row for row in observations if row['record_kind'] == 'FieldSourcePrior']
    observations = [row for row in observations if row['record_kind'] != 'FieldSourcePrior']
    calibrations = calibration_records(run['config']['sources'], run['config'])
    prepared, binding_exclusions = prepare_receiver_observations(observations, calibrations, options.get('field_calibration_mode', 'strict'), origin, options)
    accepted, excluded = normalize_field_observations(prepared, calibrations, origin)
    excluded = binding_exclusions + excluded
    from .field_frequency import select_field_band
    accepted, frequency_exclusions = select_field_band(accepted, options)
    excluded.extend(frequency_exclusions)
    if options.get('analysis_profile') == 'competition':
        from .field_receiver import filter_competition_observations
        accepted, competition_exclusions = filter_competition_observations(accepted, calibrations, options)
        excluded.extend(competition_exclusions)
    readiness = {'raw_receiver_count': len(receivers), 'accepted_field_count': len(accepted),
                 'excluded_count': len(excluded),
                 'unique_receiver_positions': len({(row.get('longitude_deg'),row.get('latitude_deg')) for row in receivers}),
                 'calibration_mode': options.get('field_calibration_mode', 'strict')}
    from .field_height_results import receiver_position_preview, height_readiness
    receivers = receiver_position_preview(receivers, prepared, origin)
    common = {'origin_lon_lat_alt': origin, 'readiness': readiness, 'excluded': excluded,
              'height_readiness': height_readiness(receivers, accepted, options),
              'vertical_definition': options.get('vertical_definition'),
              'raw_received_measurement_count': len(receivers),
              'raw_received_measurements': receivers[:settings_page_limit()]}
    if not accepted:
        return {**common, 'slices': [], 'field_workflow': describe_field_workflow(receivers, accepted, [], options), 'quality': int(Quality.UNSUPPORTED),
                'limitations': ['缺少合格场强输入，请查看逐测点排除原因']}
    save_records(store, run['id'], [
        {**row, 'record_kind': 'CalibratedFieldObservation', 'record_id': config_hash([row['observation_id'], 'field']),
         'evidence_ids': [row['observation_id']]} for row in accepted])
    if 'bounds_m' not in run['config']['options']:
        options.pop('bounds_m', None)
    plans = slice_plans(accepted, options)
    slices = []
    model_failures = []
    from .field_estimation import FieldModelFitError
    for records, time_ns, frequency_hz, configuration in plans:
        check_run_control(store, run['id'])
        try:
            metadata = recover_or_compute_slice(store, run, records, time_ns, frequency_hz, configuration)
        except FieldModelFitError as error:
            model_failures.append({'time_ns': str(time_ns), 'frequency_hz': frequency_hz,
                                   'height_m': configuration['height_m'], 'reason': str(error)})
            continue
        slices.append(metadata)
        save_records(store, run['id'], [{**metadata, 'record_id': metadata['slice_id']}])
    readiness['slice_count'] = len(slices)
    readiness['supported_slice_count'] = sum(item['supported_fraction'] > 0 for item in slices)
    readiness['measurement_supported_slice_count'] = sum(item.get('measurement_supported_fraction', 0) > 0 for item in slices)
    readiness['model_extrapolated_slice_count'] = sum(item.get('model_extrapolated_fraction', 0) > 0 for item in slices)
    engineering = any(row.get('calibration_basis') == 'engineering_assumed' for row in accepted)
    return {**common, 'height_readiness': height_readiness(receivers, accepted, options, slices), 'slices': slices, 'field_model_failures': model_failures, 'field_workflow': describe_field_workflow(receivers, accepted, slices, options), 'engineering_estimate': engineering,
            'quality': (int(np.bitwise_or.reduce([item['quality'] for item in slices])) if slices else int(Quality.UNSUPPORTED)) | (int(Quality.UNSUPPORTED) if model_failures else 0),
            'limitations': ['工程估计采用理想天线及名义时钟假设，待实测校准验证'] if engineering else ['基于提供的校准与测量定义']}


def settings_page_limit()->int:
    """返回质量复核预览行数，不将全部接收量发送给前端。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    from ..workbench.contracts import settings
    return settings()['algorithm']['resource']['result_page_size']


def compute_trajectory_result(store, run: dict) -> dict:
    """已有定位/规范测向到分段航迹全链路，不把RTK或模板编号当源身份。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    observations = task_observations(store,run)
    options = {**parameters()['trajectory'], 'bounds_m':parameters()['field']['bounds_m'], **run['config']['options']}
    origin = origin_for(observations,options)
    fixes,issues = prepare_fixes(observations,origin,options)
    for fix in fixes:
        if fix['observation_id'] in run['config'].get('identity_overrides', {}):
            fix['external_source_id'] = run['config']['identity_overrides'][fix['observation_id']]
            fix['identity_basis'] = 'explicit_user_mapping'
            fix['quality'] = int(fix.get('quality', 0)) & ~int(Quality.IDENTITY_UNCERTAIN)
    check_run_control(store,run['id'])
    result = track_fixes(fixes, options, check_control=lambda: check_run_control(store, run['id']))
    save_trajectory_entities(store, run, result)
    return {**result,'issues':issues,'origin_lon_lat_alt':origin,'quality':int(Quality.ESTIMATED if fixes else Quality.UNSUPPORTED),
            'limitations':['源身份需要独立依据；同频不证明同源','设备名义时间点仅相对历史，不作为已验证UTC轨迹评分','二维位置不宣称可靠三维高度']}


def save_trajectory_entities(store, run: dict, result: dict) -> None:
    """保存源/航迹/分段/点/关联元数据；源只来自明确身份，候选不伪造物理源。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    for kind, name, identifier in (('Track', 'tracks', 'track_id'), ('TrackSegment', 'segments', 'segment_id'), ('TrackPoint', 'points', 'record_id'), ('LocationFix', 'fixes', 'observation_id')):
        save_records(store, run['id'], [{**record, 'record_kind': kind, 'record_id': config_hash([kind, record[identifier]])} for record in result[name]])
    sources = sorted({point['source_id'] for point in result['points'] if point.get('source_id')})
    save_records(store, run['id'], [{'record_kind': 'Source', 'record_id': config_hash(['Source', source]), 'source_id': source, 'identity_basis': 'explicit_input_identity'} for source in sources])
    save_records(store, run['id'], [{'record_kind': 'Association', 'record_id': config_hash(['Association', point['record_id']]),
                 'track_id': point['track_id'], 'segment_id': point['segment_id'], 'source_id': point['source_id'],
                 'evidence_ids': point['evidence_ids'], 'fix_identity_state': point['fix_identity_state'], 'quality': point['quality']} for point in result['points']])
