"""接收观测的显式工程时轴和共同平面假设；保留原值，不产生真实同步/高度认证。

输入原始接收记录和锁定任务选项，输出带依据的副本。严格校准/比赛任务禁止启用。
说明书4.1、4.4；仅DP的完整日期时间文件名可校正名义纪元，Loc不猜时钟。
"""
from datetime import datetime
from pathlib import Path
import re
import struct
from zoneinfo import ZoneInfo

from ..common import Quality, to_ns
from ..workbench.contracts import settings
from ..workbench.reader import read_window
from ..workbench.harogic_wav import format_configuration


def align_receiver_time(observation: dict, options: dict) -> dict:
    """返回UTC ns工程时轴和原时标；DP保留条目相对文件头的时间偏移。

    原始文件名解释为声明时区，不是跨设备同步证据；无法适配时显式失败。
    """
    if options.get('field_time_alignment', 'native') == 'native':
        return observation
    if options.get('field_calibration_mode') != 'engineering' or options.get('analysis_profile') == 'competition':
        raise ValueError('文件名工程时轴只适用工程诊断任务')
    result = dict(observation)
    result['original_raw_time_ns'] = observation['raw_time_ns']
    if str(observation.get('time_basis', '')).startswith('filename_Asia_Shanghai'):
        result['time_alignment'] = {'method': 'filename_already_interpreted', 'offset_ns': '0', 'verified': False}
        return result
    evidence = observation.get('header_evidence', {})
    path = Path(evidence.get('source_path', ''))
    configuration = format_configuration()
    match = re.fullmatch(configuration['dp_filename_pattern'], path.name)
    if not match or path.suffix.lower() != '.dp':
        raise ValueError('该格式没有可核对的完整文件名时刻，不能套用DP工程时轴')
    native = settings()['algorithm']['native']
    header = read_window(path, 0, native['dp_header_bytes'])
    raw_header_ms = struct.unpack_from(native['dp_position_struct'], header, struct.calcsize(native['dp_header_struct']))[3]
    wall_clock = datetime.strptime(match['clock'], '%Y%m%d%H%M%S').replace(tzinfo=ZoneInfo(configuration['filename_timezone']))
    file_ns = to_ns(wall_clock.isoformat())
    offset_ns = file_ns - raw_header_ms * native['milliseconds_to_nanoseconds']
    result['raw_time_ns'] = str(int(observation['raw_time_ns']) + offset_ns)
    result['time_ns'] = result['raw_time_ns']
    result['quality'] = int(observation.get('quality', 0)) | int(Quality.TIME_UNCERTAIN | Quality.ESTIMATED)
    result['time_alignment'] = {'method': 'DP_filename_anchor_preserve_record_offset', 'offset_ns': str(offset_ns),
        'filename_timezone': configuration['filename_timezone'], 'header_evidence': evidence, 'verified': False}
    return result


def apply_height_assumption(observation: dict, options: dict) -> dict:
    """仅显式工程选择可将不同未知高程投影至共同假设AGL层；实际z仍为null。"""
    if options.get('field_height_policy', 'preserve_raw_strata') == 'preserve_raw_strata':
        return observation
    if options.get('field_calibration_mode') != 'engineering' or options.get('analysis_profile') == 'competition':
        raise ValueError('共同假定高度只适用工程诊断任务')
    if observation.get('calibration_basis') != 'engineering_assumed':
        raise ValueError('真实校准观测不套用共同假定高度，请保留实际高度定义')
    return {**observation, 'engineering_height_stratum': 'explicit_common_agl_projection_not_common_spatial_altitude',
        'height_fusion_assumption': '未知地面高程及设备高度差忽略，仅作共同假定AGL层的二维工程估计',
        'quality': int(observation.get('quality', 0)) | int(Quality.ESTIMATED | Quality.UNCALIBRATED)}
