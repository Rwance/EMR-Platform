"""HAROGIC IQS录制只读元数据：RIFF块、50项配置、逐包电压比例及接收GNSS。

依据官方IQSMode_PlayBack.cpp与当前真实文件。仅接受明确布局，不把普通双声道声音当IQ；
AbsoluteTimeStamp保留原值，不猜其纪元。采集文件名按声明时区生成未核验的工程时轴。
"""
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import re
import struct
from zoneinfo import ZoneInfo

import numpy as np
import yaml

from ..common import ROOT, to_ns
from .reader import read_window, window_evidence


@lru_cache
def format_configuration() -> dict:
    """返回厂商格式与有来源的单位/布局参数，不读取原始测量。"""
    with (ROOT/'config/harogic_wav.yaml').open(encoding='utf-8') as stream:
        return yaml.safe_load(stream)


def decode_scalar_profile(payload: bytes) -> dict:
    """仅解码官方顺序的标量MessagePack子集；未知标签/数量/截断显式失败，不实现通用容器。"""
    configuration=format_configuration()
    values=[]
    cursor=0
    while cursor<len(payload):
        marker=payload[cursor]
        cursor+=1
        if marker<configuration['positive_fixint_exclusive_maximum']:
            value=marker
        elif marker>=configuration['negative_fixint_minimum']:
            value=marker-configuration['negative_fixint_offset']
        elif marker in configuration['scalar_types']:
            layout=configuration['scalar_types'][marker]
            size=struct.calcsize(layout)
            if cursor+size>len(payload):
                raise ValueError('HAROGIC配置标量被截断')
            value=struct.unpack_from(layout,payload,cursor)[0]
            cursor+=size
        else:
            raise ValueError('HAROGIC配置包含未核对的MessagePack标签：'+hex(marker))
        if not np.isfinite(value):
            raise ValueError('HAROGIC配置含非有限数')
        values.append(value)
    if len(values)!=len(configuration['profile_fields']):
        raise ValueError('HAROGIC配置字段数不匹配已核对50项布局')
    return dict(zip(configuration['profile_fields'],values))


def riff_chunks(path: Path) -> dict:
    """有界读取RIFF目录，不读取整份IQ；返回各块字节偏移/长度，拒绝截断与重复块。"""
    configuration=format_configuration()['riff']
    header=read_window(path,0,struct.calcsize('<4sI4s'))
    identifier,declared_bytes,form=struct.unpack('<4sI4s',header)
    if identifier.decode('ascii',errors='replace')!=configuration['identifier'] or form.decode('ascii',errors='replace')!=configuration['form']:
        raise ValueError('不是已核对的HAROGIC RIFF/WAVE容器')
    if declared_bytes+struct.calcsize('<4sI')!=path.stat().st_size:
        raise ValueError('WAV RIFF声明长度与文件大小不一致')
    chunks={}
    offset=len(header)
    for _ in range(configuration['maximum_chunks']):
        if offset+struct.calcsize('<4sI')>path.stat().st_size:
            break
        raw_name,size=struct.unpack('<4sI',read_window(path,offset,struct.calcsize('<4sI')))
        name=raw_name.decode('ascii',errors='strict')
        start=offset+struct.calcsize('<4sI')
        if name in chunks or start+size>path.stat().st_size:
            raise ValueError('WAV块重复或长度超出文件：'+name)
        chunks[name]={'offset_bytes':start,'size_bytes':size}
        offset=start+size+size%2
    if offset!=path.stat().st_size:
        raise ValueError('WAV块未覆盖完整文件或超过目录块上限')
    if not {'fmt ',configuration['profile_chunk'],configuration['trigger_chunk'],configuration['sample_chunk']}<=set(chunks):
        raise ValueError('缺少HAROGIC prof/trig/data；普通双声道WAV不能默认当IQ')
    return chunks


def wav_metadata(path: Path) -> dict:
    """验证IQ编码、采样率Hz、包/样本数与设备UID；长度不一致不静默截断。"""
    configuration=format_configuration()
    chunks=riff_chunks(path)
    profile_chunk=chunks[configuration['riff']['profile_chunk']]
    if profile_chunk['size_bytes']!=configuration['riff']['profile_payload_bytes']:
        raise ValueError('HAROGIC prof大小不匹配已核对布局')
    payload=read_window(path,profile_chunk['offset_bytes'],profile_chunk['size_bytes'])
    profile_size=struct.unpack_from('>H',payload,configuration['riff']['profile_size_offset_bytes'])[0]
    if not 0<profile_size<=configuration['riff']['maximum_profile_values_bytes']:
        raise ValueError('HAROGIC配置区长度非法')
    start=configuration['riff']['profile_values_offset_bytes']
    profile=decode_scalar_profile(payload[start:start+profile_size])
    device_offset=start+profile_size
    device_size=struct.unpack_from('>H',payload,device_offset)[0]
    device_layout='>QHHII'
    if device_size!=struct.calcsize(device_layout):
        raise ValueError('HAROGIC DeviceInfo大小未核对')
    device=struct.unpack_from(device_layout,payload,device_offset+struct.calcsize('>H'))
    fmt=struct.unpack('<HHIIHH',read_window(path,chunks['fmt ']['offset_bytes'],struct.calcsize('<HHIIHH')))
    encoding=configuration['data_formats'].get(profile['DataFormat'])
    if encoding is None:
        raise ValueError('未核对的HAROGIC IQ编码：'+str(profile['DataFormat']))
    if fmt[0]!=1 or fmt[1]!=configuration['component_count'] or fmt[2]!=profile['IQSampleRate'] or fmt[5]!=encoding['bits_per_component']:
        raise ValueError('HAROGIC WAV fmt与IQ配置矛盾')
    encoded_bytes=np.dtype(encoding['component_dtype']).itemsize*configuration['component_count']
    if profile['PacketDataSize']!=profile['PacketSamples']*encoded_bytes or profile['StreamDataSize']!=profile['StreamSamples']*encoded_bytes:
        raise ValueError('HAROGIC包/流样本数与编码字节数矛盾')
    sample_size=chunks[configuration['riff']['sample_chunk']]['size_bytes']
    packet_count,remaining=divmod(sample_size,profile['PacketDataSize'])
    if remaining or packet_count!=profile['PacketCount'] or not (packet_count-1)*profile['PacketSamples']<profile['StreamSamples']<=packet_count*profile['PacketSamples']:
        raise ValueError(f'HAROGIC实际IQ包数、配置包数或末包有效长度不一致：实际包{packet_count}，声明包{profile["PacketCount"]}，流样本{profile["StreamSamples"]}，余字节{remaining}')
    if profile['IQSampleRate'] <= 0 or profile['CenterFreq_Hz'] <= 0 or not 0 < profile['Bandwidth'] <= profile['IQSampleRate']:
        raise ValueError('HAROGIC采样率、中心频率或有效带宽无效')
    return {'vendor_profile':profile,'chunks':chunks,'device_uid_hex':f'{device[0]:016x}',
        'device_model_code':device[1],'component_dtype':encoding['component_dtype'],'encoded_sample_bytes':encoded_bytes,
        'packet_count':packet_count,'profile_evidence':window_evidence(path,profile_chunk['offset_bytes'],payload)}


def packet_metadata(path: Path, information: dict, packet_index: int) -> dict:
    """读取单包405字节元数据，返回V/code、GNSS度和原始时标；GNSS不包含天线高度。"""
    configuration=format_configuration()
    if not 0<=packet_index<information['packet_count']:
        raise ValueError('HAROGIC包索引越界')
    start=information['chunks'][configuration['riff']['trigger_chunk']]['offset_bytes']+packet_index*configuration['riff']['packet_metadata_bytes']
    chunk = information['chunks'][configuration['riff']['trigger_chunk']]
    if start + configuration['riff']['packet_metadata_bytes'] > chunk['offset_bytes'] + chunk['size_bytes']:
        raise ValueError('HAROGIC逐包元数据超出trig块，不读取后续IQ作为元数据')
    payload=read_window(path,start,configuration['riff']['packet_metadata_bytes'])
    trigger_size=struct.unpack_from('>H',payload)[0]
    if trigger_size!=configuration['riff']['trigger_structure_payload_bytes']:
        raise ValueError('HAROGIC TriggerInfo布局未核对')
    state_offset=trigger_size+struct.calcsize('>H')
    state_size=struct.unpack_from('>H',payload,state_offset)[0]
    if state_size!=configuration['riff']['device_state_structure_payload_bytes']:
        raise ValueError('HAROGIC DeviceState布局未核对')
    state={name:struct.unpack_from(item['format'],payload,state_offset+item['offset_bytes'])[0]
           for name,item in configuration['state_fields'].items()}
    scale_offset=state_offset+struct.calcsize('>H')+state_size
    scale,maximum,index=struct.unpack_from('>ffI',payload,scale_offset)
    if not np.isfinite(scale) or scale<=0:
        raise ValueError('HAROGIC逐包电压缩放无效')
    return {**state,'scale_to_volt_per_code':scale,'recorded_maximum_power_dbm':maximum,'recorded_maximum_index':index,
        'system_timer_count':struct.unpack_from('>Q',payload,struct.calcsize('>H'))[0],
        'packet_index':packet_index,'metadata_evidence':window_evidence(path,start,payload)}


def filename_start_ns(path: Path, device_uid_hex: str) -> int:
    """按声明Asia/Shanghai解释文件名秒级时刻；不是GNSS同步认证，必须保留TIME_UNCERTAIN。"""
    configuration=format_configuration()
    match=re.fullmatch(configuration['filename_pattern'],path.name)
    if not match or not device_uid_hex.lower().endswith(match['suffix'].lower()):
        raise ValueError('HAROGIC文件名、设备UID或时间格式不匹配')
    if int(match['part']) != configuration['supported_file_part']:
        raise ValueError('分卷WAV起点尚无核对依据，目前仅支持part1，不将各卷重叠到同一起点')
    wall_clock=datetime.strptime(match['date']+match['clock'],'%Y%m%d%H%M%S').replace(tzinfo=ZoneInfo(configuration['filename_timezone']))
    return to_ns(wall_clock.isoformat())
