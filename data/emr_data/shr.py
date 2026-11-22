"""Bounded Signal Hound SHR v2 reader.

Layout reference: Signal Hound SDK / WiseLabCMU py-shr-parser (BSD-3-Clause).
No device control or inference of PSD from a trace/RBW value is performed here.
"""
from pathlib import Path
import struct
import numpy as np

FILE = struct.Struct('<HHLQLLdd256sddddfLfLlllldlllllldd64s')
SWEEP = struct.Struct('<QdddB15s')

def header(path):
    path=Path(path)
    with path.open('rb') as f: data=f.read(FILE.size)
    if len(data)!=FILE.size: raise ValueError('SHR文件头不足472字节')
    v=FILE.unpack(data)
    if v[0]!=0xaa10: raise ValueError('SHR签名无效（期望AA10），不能解析')
    if v[1]!=2: raise ValueError(f'SHR版本{v[1]}尚无经过核对的布局；当前支持版本2')
    keys={3:'data_offset',4:'sweep_count',5:'bins',6:'first_hz',7:'step_hz',9:'center_hz',10:'span_hz',11:'rbw_hz',12:'vbw_hz',13:'reference_level',14:'scale_code',16:'window_code',17:'attenuation_code',18:'gain_code',19:'detector_code',20:'processing_units_code',21:'window_bandwidth_bins',22:'decimation_type',23:'decimation_detector',24:'decimation_count',25:'decimation_time_ms',26:'channelized',27:'channel_output_units',28:'channel_center_hz',29:'channel_width_hz'}
    h={name:v[i] for i,name in keys.items()};h['version']=v[1]
    if not FILE.size<=h['data_offset']<=path.stat().st_size or not 0<h['bins']<=4_194_305 or not 0<h['sweep_count']<=10_000_000: raise ValueError('SHR偏移/扫描数/频点数非法或超过流式解析容量上限')
    if not np.isfinite([h['first_hz'],h['step_hz'],h['rbw_hz']]).all() or h['step_hz']<=0 or h['rbw_hz']<=0: raise ValueError('SHR频率参数无效')
    h['sweep_bytes']=SWEEP.size+4*h['bins']
    if h['data_offset']+h['sweep_count']*h['sweep_bytes']!=path.stat().st_size: raise ValueError('SHR声明扫描长度与文件实际大小不一致')
    h['last_hz']=h['first_hz']+(h['bins']-1)*h['step_hz']
    h['unit']='SHR_native_dBm_candidate' if h['scale_code']==0 else 'SHR_native_scale_'+str(h['scale_code'])
    return h

def sweep(path,h,index):
    if not 0<=index<h['sweep_count']: raise ValueError('SHR扫描索引越界')
    at=h['data_offset']+index*h['sweep_bytes']
    with Path(path).open('rb') as f:
        f.seek(at);raw=f.read(SWEEP.size); values=np.frombuffer(f.read(h['bins']*4),dtype='<f4')
    if len(raw)!=SWEEP.size or len(values)!=h['bins']: raise ValueError('SHR扫描数据截断')
    t,lat,lon,alt,overflow,_=SWEEP.unpack(raw)
    if not 946684800000<=t<=4102444800000: raise ValueError('SHR时间戳超出支持的2000—2100年范围')
    return {'time_ns':str(t*1_000_000),'latitude_deg':lat,'longitude_deg':lon,'height_m':alt,'adc_overflow':bool(overflow),'byte_offset':at,'value_offset':at+SWEEP.size},values

def parse(raw,run,asset,folder,start,progress,stamp):
    h=header(asset['path']); pending=[]; total=h['sweep_count']
    for i in range(start,total):
        raw.check(run['id']);s,v=sweep(asset['path'],h,i)
        bad=s['adc_overflow'] or not np.isfinite(v).all()
        pending.append(stamp(asset,i,'sweep',**s,frequency_hz=h['center_hz'],unit=h['unit'],settings=h,quality=2 if bad else 0,time_basis='unix_epoch_ms_format_profile',support='sweep_instant_per_bin_dwell_unknown'))
        if len(pending)>=25:
            raw.checkpoint(run['id'],asset['id'],'parsing',i+1,records=pending);pending=[]
            progress(int(90*(i+1)/total),f'SHR扫描{i+1}/{total}')
    raw.checkpoint(run['id'],asset['id'],'parsed',total,records=pending)
