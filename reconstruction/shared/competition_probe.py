"""从所选原始记录读取比赛窗口候选起点。只读首条时间元数据，不执行Welch或读取参考答案。"""
from pathlib import Path
from ..common import iso
from .inputs import is_reference, named_records, validate_file, calibration_records
from ..workbench.iq_reader import iq_metadata
from ..workbench.binary_readers import location_records
from .configuration import nanoseconds_per_second, rules

def suggested_start(sources: list[dict], task_kind: str, configuration: dict) -> dict:
    """返回原始首条UTC ns及显示值，Loc仍标名义时间，实际校正由测量定义声明。"""
    times = []
    issues = []
    bases = []
    corrected_times = []
    calibrations = calibration_records(sources, configuration)
    for source in sources:
        if is_reference(source, configuration):
            continue
        path = Path(source['path'])
        relative = Path(source['relative_path'])
        try:
            if relative.suffix.lower() == '.iq':
                companions = [item for item in sources if Path(item['relative_path']).with_suffix('').as_posix() == relative.with_suffix('').as_posix() and item['relative_path'].lower().endswith('.xml')]
                if len(companions) != 1:
                    continue
                metadata, _ = iq_metadata(validate_file(source), validate_file(companions[0]))
                times.append(int(metadata['EpochNanos']))
                bases.append('IQ_XML_epoch')
            elif relative.suffix.lower() == '.locdetaildata':
                record = next(location_records(validate_file(source), 0, 1), None)
                if record:
                    from .field_receiver import expand_loc_receivers, bind_receiver
                    for receiver in expand_loc_receivers({
                        **record,
                        'source_file_id': source['id'],
                        'observation_id': source['id']
                    }):
                        times.append(int(receiver['time_ns']))
                        try:
                            calibrated, _ = bind_receiver(receiver, calibrations, 'strict')
                            corrected_times.append(int(calibrated['time_ns']))
                        except (ValueError, KeyError, TypeError) as error:
                            issues.append({'file': source['relative_path'], 'reason': str(error)})
                    bases.append('Loc_nominal_device_epoch')
            elif relative.suffix.lower() in ('.csv', '.json') and 'calibration' not in relative.name.lower() and (relative.name.lower() != 'task_definition.json'):
                record = next(named_records(source), None)
                if record and record.get('record_kind') in ('SpectrumFrame', 'FieldObservation'):
                    times.append(int(record['time_ns']))
                    bases.append('declared_measurement_time')
        except (ValueError, KeyError, OSError, TypeError) as error:
            issues.append({'file': source['relative_path'], 'reason': str(error)})
    if not times:
        raise ValueError('所选文件没有可读取的观测起点，请填写比赛窗口时间')
    if task_kind == 'field' and corrected_times:
        times = corrected_times
        bases = ['calibration_corrected_device_epoch']
    start_ns = min(times)
    if task_kind == 'field':
        minute_ns = rules()['field']['scoring_minute_step_s'] * nanoseconds_per_second()
        start_ns = start_ns // minute_ns * minute_ns
    return {'start_ns': str(start_ns), 'start': iso(start_ns), 'time_bases': sorted(set(bases)), 'issues': issues}
