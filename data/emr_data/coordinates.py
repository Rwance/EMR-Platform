import numpy as np
from pyproj import Transformer

def rotation(lon,lat):
    lo,la=np.radians([lon,lat]);return np.array([[-np.sin(lo),np.cos(lo),0],[-np.sin(la)*np.cos(lo),-np.sin(la)*np.sin(lo),np.cos(la)],[np.cos(la)*np.cos(lo),np.cos(la)*np.sin(lo),np.sin(la)]])
def lla_to_enu(lon,lat,alt,origin=(116.,40.,0.)):
    t=Transformer.from_crs(4979,4978,always_xy=True)
    p=np.array(t.transform(lon,lat,alt));ref=np.array(t.transform(*origin))
    return rotation(*origin[:2])@(p-ref)
def enu_to_lla(x,y,z,origin=(116.,40.,0.)):
    t=Transformer.from_crs(4979,4978,always_xy=True);ref=np.array(t.transform(*origin));v=rotation(*origin[:2]).T@np.array([x,y,z])+ref
    return np.array(Transformer.from_crs(4978,4979,always_xy=True).transform(*v))

def lla_to_horizontal_2d(lon,lat,definition):
    """Explicit reviewed ellipsoid-surface projection; never claims a measured altitude."""
    if not definition.get('verified') or not definition.get('evidence_ids'):
        raise ValueError('二维坐标转换需要已核验的基准/原点及依据')
    if definition.get('datum')!='WGS84' or definition.get('method')!='wgs84_ellipsoid_surface_horizontal':
        raise ValueError('二维转换方法/基准未明确，不使用默认原点')
    origin=definition.get('origin_lon_lat')
    if not origin or len(origin)!=2 or not np.isfinite([lon,lat,*origin]).all():raise ValueError('经纬度及二维原点必须有效')
    if not (-180<=lon<=180 and -90<=lat<=90 and -180<=origin[0]<=180 and -90<=origin[1]<=90):raise ValueError('经纬度范围无效')
    # h=0 defines a computational reference surface; z is intentionally not returned.
    xy=lla_to_enu(lon,lat,0.,(origin[0],origin[1],0.))[:2]
    return {'x_m':float(xy[0]),'y_m':float(xy[1]),'height_m':None,'z_m':None,'coordinate_frame':'ENU','horizontal_method':definition['method'],'projection_surface_height_m':0.,'source_height_measured':False,'definition_evidence_ids':definition['evidence_ids']}
def wrap(a):return (np.asarray(a)+np.pi)%(2*np.pi)-np.pi
def field_db(value,unit,calibration=None):
    if unit=='dBV/m':return float(value)
    if unit=='V/m':
        if value<=0:raise ValueError('V/m场强必须为正')
        return float(20*np.log10(value))
    c=calibration or {}
    if not all(k in c for k in ('af_dbpm','loss_db','gain_db','impedance_ohm')):raise ValueError('接收电平缺少完整AF/L/G/阻抗校准链')
    if c['impedance_ohm']<=0:raise ValueError('阻抗必须为正')
    if unit=='dBm':vuv=value+10*np.log10(c['impedance_ohm'])+90
    elif unit=='dBuV':vuv=value
    else:raise ValueError('不支持的场强输入物理量')
    return float(vuv+c['af_dbpm']+c['loss_db']-c['gain_db']-120)
