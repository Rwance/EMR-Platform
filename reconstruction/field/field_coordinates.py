"""场强观测三维位置及高度语义。输入测点原始坐标和有来源的高度定义，输出ENU三维位置。

边界：不估计地形或大地水准面，不将原设备海拔、天线离地高或RTK目标高度互换；缺项z为null。
依据：比赛规范3.1.2、方案第6和8章。所有长度为m，经纬度为度。
"""
import numpy as np

from ..common import Quality
from ..coordinates import lla_to_enu

POSITION_DEFINITION_FIELDS = (
    'antenna_altitude_m', 'ground_altitude_m', 'altitude_datum', 'ground_altitude_datum',
    'altitude_reference_point', 'antenna_height_agl_m', 'antenna_offset_up_m',
    'geoid_undulation_m', 'geoid_model', 'vertical_datum_name', 'height_evidence',
    'coordinate_origin_lon_lat_alt', 'coordinate_evidence', 'coordinate_frame',
)


def attach_height_definition(observation: dict, calibration: dict) -> dict:
    """附加同设备有效期内的实测高度定义，保留原始altitude_m；不从工程天线高度补空间高。"""
    definition = calibration.get('position_definition', {})
    unknown = set(definition) - set(POSITION_DEFINITION_FIELDS)
    if unknown:
        raise ValueError('位置定义包含不支持字段：' + ','.join(sorted(unknown)))
    result = {**observation, **definition}
    legacy = calibration.get('measurement_definition', {})
    if result.get('antenna_height_agl_m') is None and legacy.get('height_datum') in ('AGL', 'AGL_assumed'):
        result['antenna_height_agl_m'] = legacy.get('height_m')
    return result


def ellipsoidal_height(value_m: float, datum: str, observation: dict) -> float:
    """按h=H+N将明确正高转为WGS84椭球高；N与模型必须显式提供，不联网下载或默设0。"""
    if not np.isfinite(value_m):
        raise ValueError('高度不是有限m值')
    if datum == 'WGS84_ELLIPSOIDAL':
        return float(value_m)
    if datum == 'ORTHOMETRIC':
        undulation = observation.get('geoid_undulation_m')
        if undulation is None or not np.isfinite(undulation) or not observation.get('geoid_model') or not observation.get('vertical_datum_name'):
            raise ValueError('正高转换缺少垂直基准名称、大地水准面模型或N值')
        return float(value_m + undulation)
    raise ValueError('高度基准未明确或未适配：' + str(datum))


def antenna_ellipsoidal_height(observation: dict) -> float:
    """区分相位中心、地面和设备参考点；返回接收天线相位中心椭球高m，缺依据抛ValueError。"""
    if not observation.get('height_evidence'):
        raise ValueError('缺少实测高度及参考点依据')
    if observation.get('antenna_altitude_m') is not None:
        return ellipsoidal_height(observation['antenna_altitude_m'], observation.get('altitude_datum'), observation)
    if observation.get('ground_altitude_m') is not None:
        ground_m = ellipsoidal_height(observation['ground_altitude_m'], observation.get('ground_altitude_datum'), observation)
        height_m = observation.get('antenna_height_agl_m')
        if height_m is None or not np.isfinite(height_m) or height_m < 0:
            raise ValueError('地面高程需要独立的非负天线离地高')
        return ground_m + height_m
    altitude_m = observation.get('altitude_m')
    if altitude_m is None:
        raise ValueError('缺少天线或参考点空间高度')
    base_m = ellipsoidal_height(altitude_m, observation.get('altitude_datum'), observation)
    reference = observation.get('altitude_reference_point')
    if reference == 'antenna_phase_center':
        return base_m
    offset_key = {'ground': 'antenna_height_agl_m', 'device_reference': 'antenna_offset_up_m'}.get(reference)
    if not offset_key or observation.get(offset_key) is None or not np.isfinite(observation[offset_key]):
        raise ValueError('设备参考点高度不能自动当作天线高度，需明确参考点及偏移')
    if reference == 'ground' and observation[offset_key] < 0:
        raise ValueError('天线离地高不可为负')
    return base_m + observation[offset_key]


def resolve_field_position(observation: dict, origin: list[float]) -> dict:
    """保留真实XYZ或返回[x,y,null]及原因，绝不把缺失z补0。原点高度须为WGS84椭球高。

    显式ENU输入须与任务原点一致并有坐标依据；经纬度输入仅在高度链完整时输出三维ENU。
    返回position_quality为位集合，不是位置精度或概率。
    """
    result = {'raw_altitude_m': observation.get('raw_altitude_m', observation.get('altitude_m')),
              'raw_altitude_datum': observation.get('raw_altitude_datum', observation.get('altitude_datum', 'UNSPECIFIED')),
              'antenna_height_agl_m': observation.get('antenna_height_agl_m'), 'antenna_altitude_ellipsoid_m': None,
              'antenna_height_agl_basis': 'engineering_assumed' if observation.get('calibration_basis') == 'engineering_assumed' else 'provided_definition',
              'height_evidence': observation.get('height_evidence', observation.get('coordinate_evidence'))}
    if observation.get('x_m') is not None and observation.get('y_m') is not None:
        declared_origin = observation.get('coordinate_origin_lon_lat_alt')
        if declared_origin is not None and list(declared_origin) != list(origin):
            raise ValueError('水平ENU原点与任务原点冲突，必须显式转换后接入')
        horizontal = [float(observation['x_m']), float(observation['y_m'])]
        if not np.isfinite(horizontal).all() or observation.get('coordinate_frame', 'ENU') != 'ENU':
            raise ValueError('显式平面坐标必须为有限ENU米')
    else:
        longitude, latitude = float(observation['longitude_deg']), float(observation['latitude_deg'])
        if not np.isfinite([longitude, latitude]).all() or not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
            raise ValueError('测点经纬度非法')
        if observation.get('geodetic_datum', 'WGS84') != 'WGS84':
            raise ValueError('场强经纬度基准未适配')
        horizontal = lla_to_enu(longitude, latitude, origin[2], tuple(origin))[:2].tolist()
    try:
        if observation.get('x_m') is not None:
            if observation.get('z_m') is None or not np.isfinite(observation['z_m']):
                raise ValueError('显式ENU缺少有效z_m')
            if observation.get('coordinate_origin_lon_lat_alt') != origin or not observation.get('coordinate_evidence'):
                raise ValueError('三维ENU缺少匹配原点或坐标来源')
            position = [*horizontal, float(observation['z_m'])]
        else:
            height_m = antenna_ellipsoidal_height(observation)
            result['antenna_altitude_ellipsoid_m'] = height_m
            position = lla_to_enu(longitude, latitude, height_m, tuple(origin)).tolist()
        if not np.isfinite(position).all():
            raise ValueError('坐标转换产生非有限值，未作为可用三维位置')
        result.update(position_enu_m=position, position_quality=0, height_resolution_state='resolved',
                      height_resolution_reason=None, vertical_reference='ENU_UP', horizontal_position_method='enu_3d')
    except ValueError as error:
        result.update(position_enu_m=[*horizontal, None], position_quality=int(Quality.MISSING | Quality.UNSUPPORTED),
            height_resolution_state='unresolved', height_resolution_reason=str(error), vertical_reference='UNRESOLVED',
            horizontal_position_method='reference_surface_approximation' if observation.get('x_m') is None else 'declared_enu_xy')
    return result
