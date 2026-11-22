from __future__ import annotations
import hashlib,json,os,uuid,csv
from datetime import datetime,timezone
from pathlib import Path
from enum import IntFlag
import numpy as np

ROOT=Path(__file__).resolve().parents[2]
VERSION='emr-2.0.0'
IMPLEMENTATION_HASHES={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(path for folder in ('backend/emr','runtime','data/emr_data','data/processing','reconstruction','recognition','prediction') for path in (ROOT/folder).rglob('*.py'))}
BUILD_ID=hashlib.sha256(json.dumps(IMPLEMENTATION_HASHES,sort_keys=True).encode()).hexdigest()[:16]
class Quality(IntFlag):
    VALID=0;MISSING=1;INVALID=2;UNCALIBRATED=4;TIME_UNCERTAIN=8;NOISE_UNVERIFIED=16;UNSUPPORTED=32;ESTIMATED=64;IDENTITY_UNCERTAIN=128
def quality_names(q):return [x.name for x in Quality if int(q)&x.value] or ['VALID']
def uid(prefix=''):return prefix+uuid.uuid4().hex
def digest(p:Path):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def config_hash(obj):return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
def clean(obj):
    if isinstance(obj,dict):return {str(k):clean(v) for k,v in obj.items()}
    if isinstance(obj,(list,tuple)):return [clean(x) for x in obj]
    if isinstance(obj,np.ndarray):return clean(obj.tolist())
    if isinstance(obj,np.generic):return clean(obj.item())
    if isinstance(obj,float) and not np.isfinite(obj):return None
    return obj
def write_json(p:Path,obj):
    p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(clean(obj),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
def read_json(p:Path):
    def reject_constant(x):raise ValueError('JSON不允许NaN/Infinity：'+x)
    return json.loads(p.read_text(encoding='utf-8-sig'),parse_constant=reject_constant)
def utcnow():return datetime.now(timezone.utc).isoformat().replace('+00:00','Z')
def to_ns(s):
    if isinstance(s,int):return s
    if isinstance(s,str) and s.lstrip('-').isdigit():return int(s)
    s=s.replace('Z','+00:00');dt=datetime.fromisoformat(s)
    if dt.tzinfo is None:raise ValueError('时间必须包含时区')
    base=int(dt.timestamp())*1_000_000_000
    frac=s.split('T')[-1].split('+')[0].split('-')[0]
    return base+int((frac.split('.')[1] if '.' in frac else '').ljust(9,'0')[:9] or 0)
def iso(ns):
    seconds,rem=divmod(int(ns),1_000_000_000)
    return datetime.fromtimestamp(seconds,timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')+f'.{rem:09d}Z'
def api_time(row):
    if isinstance(row,list):return [api_time(x) for x in row]
    if not isinstance(row,dict):return clean(row)
    return {k:(str(v) if (k.endswith('_ns') or k=='mtime') and v is not None else api_time(v)) for k,v in row.items()}
def csv_write(p:Path,rows:list[dict],fields=None):
    p.parent.mkdir(parents=True,exist_ok=True)
    fields=fields or (list(rows[0]) if rows else ['id'])
    with p.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def csv_read(p):
    with Path(p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def inside(root,path):
    p=(root/path).resolve()
    if not p.is_relative_to(root.resolve()):raise ValueError('路径超出批次目录')
    return p

DEFAULT_ALGORITHM={
 'algorithm_version':VERSION,'threshold_db':3.0,'idw_radius_m':450.0,'idw_max_neighbors':8,'idw_power':2,
 'field_tolerance_s':0.5,'height_tolerance_m':0.1,'bearing_time_tolerance_s':0.5,
 'bearing_residual_deg':5.0,'condition_limit':1e5,'max_combinations':128,'speed_limit_mps':12.0,
 'position_margin_m':65.0,'max_gap_s':35.0,'confirm_hits':3,'ambiguity_margin':0.2,'acceleration_std_mps2':0.5,
 'parameter_provenance':'engineering_initialization_not_real_calibration','scoring_max_interpolation_gap_s':20.0,
 'dwell_radius_m':25.,'dwell_min_s':20.,
 'extensions':{'gpr':False,'propagation_prior':False,'position_3d':False,'rts':False}}
