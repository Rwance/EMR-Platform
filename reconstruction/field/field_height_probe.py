"""导入会话高度预览。仅读取所选文件的有界首记录和校准元数据，不计算Welch或执行任务。

输出原设备高度与可用三维位置；原始0海拔不自动填成ENU原点高度。方案第6、8章。
"""
from pathlib import PurePosixPath
from ..workbench.contracts import settings
from .inputs import source_observations, is_reference, calibration_records
from .field_receiver import expand_loc_receivers, bind_receiver
from .field_coordinates import antenna_ellipsoidal_height


def height_preview(sources: list[dict], configuration: dict) -> dict:
    """返回首记录高度与可选经纬度原点候选；高度链不完整时候选椭球高为null。"""
    calibrations = calibration_records(sources, configuration)
    maximum = settings()['algorithm']['resource']['maximum_selected_files']
    selected = [row for row in sources if not is_reference(row, configuration)
                and PurePosixPath(row['relative_path']).suffix.lower() in ('.locdetaildata', '.json', '.csv')
                and 'calibration' not in row['relative_path'].lower()
                and PurePosixPath(row['relative_path']).name.lower() != 'task_definition.json'][:maximum]
    records, issues = [], []
    for source in selected:
        try:
            first = next(source_observations(source, sources, configuration, 0, 1), None)
            if first is None:
                continue
            candidates = list(expand_loc_receivers(first)) if first['record_kind'] == 'LocationFixCandidate' else [first]
            for row in candidates:
                if row.get('longitude_deg') is None or row.get('latitude_deg') is None:
                    continue
                height_m, reason = None, None
                try:
                    measured = bind_receiver(row, calibrations, 'strict')[0] if row['record_kind'] == 'ReceiverFieldObservation' else row
                    height_m = antenna_ellipsoidal_height(measured)
                except (ValueError, KeyError, TypeError) as error:
                    reason = str(error)
                records.append({'station_id': row.get('station_id'), 'source_path': source['relative_path'],
                    'longitude_deg': row['longitude_deg'], 'latitude_deg': row['latitude_deg'],
                    'raw_altitude_m': row.get('altitude_m'), 'antenna_altitude_ellipsoid_m': height_m,
                    'height_resolution_reason': reason})
        except (ValueError, KeyError, TypeError, OSError) as error:
            issues.append({'source_path': source['relative_path'], 'reason': str(error)})
    first = records[0] if records else None
    return {'records': records, 'issues': issues, 'checked_file_count': len(selected), 'total_file_count': len(sources),
        'scope': 'bounded_first_record_preview_not_full_dataset',
        'origin_candidate': [first['longitude_deg'], first['latitude_deg'], first['antenna_altitude_ellipsoid_m']] if first else None}
