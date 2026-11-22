"""Versioned source parsers. All output is diagnostic/candidate until reviewed."""
from pathlib import Path
import csv,struct,wave,json,math,os
from xml.etree import ElementTree as ET
import numpy as np
from scipy.signal import welch
from .common import write_json,read_json,config_hash,clean,digest

PARSER_VERSION='raw-parsers-2.0.1'

def stamp(asset,ordinal,kind,**values):
    return {'id':config_hash([asset['id'],ordinal,kind,PARSER_VERSION])[:28],'ordinal':ordinal,'kind':kind,'asset_id':asset['id'],'relative_path':asset['relative_path'],'source_sha256':asset['sha256'],'parser_version':PARSER_VERSION,'time_ns':None,'quality':40,**values}

def parse_loc_record(data,asset,ordinal):
    if len(data)!=272 or struct.unpack_from('<i',data,8)[0]!=202602:raise ValueError('Loc272/v202602同步头不符；不猜结构')
    ms=struct.unpack_from('<q',data,0)[0];template,freq,bw,count=struct.unpack_from('<qqiI',data,12);lon,lat,height,speed=struct.unpack_from('<iiiI',data,47)
    valid=count>0 and -180e6<=lon<=180e6 and -90e6<=lat<=90e6 and lon!=0 and lat!=0
    h1=ms*10**6
    rows=[stamp(asset,ordinal,'location',time_candidate_h1_ns=str(h1),time_candidate_h2_ns=str(h1-28800*10**9),frequency_hz=freq,bandwidth_hz=bw,longitude_deg=lon/1e6,latitude_deg=lat/1e6,height_raw=height,device_speed_mps=speed/100,template_id=str(template),association_scope=asset['relative_path'].rsplit('/',1)[0]+':'+str(template),location_count=count,position_valid=valid,quality=168 if valid else 170,source_record=ordinal,byte_offset=ordinal*272)]
    for slot in range(5):
        at=72+40*slot;device,lo,la,alt,fr,band,angle,level,offset,take=struct.unpack_from('<iiiiqiHhHB',data,at)
        if device==0:continue
        observed_h1=h1+offset*10**6
        rows.append(stamp(asset,ordinal,'receiver:'+str(slot),station_id='source4:device:'+str(device),time_candidate_h1_ns=str(observed_h1),time_candidate_h2_ns=str(observed_h1-28800*10**9),frequency_hz=fr,device_reported_bandwidth_hz=band,value=level/100,unit='dBuV',longitude_deg=lo/1e6,latitude_deg=la/1e6,height_raw=alt,device_direct_deg=angle/100,offset_raw_ms=offset,take_cross=take,parent_location_id=rows[0]['id'],device_slot=slot,byte_offset=ordinal*272+at,source_record=ordinal,position_valid=(-180e6<=lo<=180e6 and -90e6<=la<=90e6 and lo!=0 and la!=0),quality=44))
    return rows

def parse_asset(raw,run,asset,assets,start,progress):
    path=Path(asset['path']);ext=Path(asset['relative_path']).suffix.lower();rid=run['id'];cfg=run['config'];folder=raw.root/'processed'/rid/asset['id'];folder.mkdir(parents=True,exist_ok=True)
    if ext=='.shr':
        from .shr import parse
        return parse(raw,run,asset,folder,start,progress,stamp)
    if ext=='.json':
        from .common import read_json
        obj=read_json(path)
        raw.checkpoint(rid,asset['id'],'parsed',1,records=[stamp(asset,0,'metadata',format='json',fields=obj,quality=0)])
        return
    if ext=='.locdetaildata':
        if asset['size']%272:raise ValueError('Loc长度不满足272布局，须协议复核')
        total=asset['size']//272;pending=[]
        with path.open('rb') as f:
            f.seek(start*272)
            for i in range(start,total):
                raw.check(rid);pending.extend(parse_loc_record(f.read(272),asset,i))
                if len(pending)>=2000:raw.checkpoint(rid,asset['id'],'parsing',i+1,records=pending);pending=[]
            raw.checkpoint(rid,asset['id'],'parsed',total,records=pending)
        return
    if ext=='.dp':
        if asset['size']>44+65535*24:raise ValueError('DP文件超过声明布局单帧上限')
        data=path.read_bytes()
        if len(data)<40:raise ValueError('DP不足40字节')
        sync,length,fun,device,task=struct.unpack_from('<iiiii',data,0);lon,lat,alt,ms,n=struct.unpack_from('<iihQH',data,20)
        trailer=0
        if len(data)==44+n*24:
            if data[-4:]!=bytes.fromhex('ab ac 00 00'):raise ValueError('DP四字节尾标识不符；不猜校验方式')
            trailer=4
        if sync!=0xabac or length!=len(data) or len(data)!=40+n*24+trailer:raise ValueError('DP同步/帧长度/40+24N[+4尾标识]布局不符')
        records=[]
        for i in range(start,n):
            raw.check(rid);freq,bw,level,angle,offset,stay,occupy,flag,stype,res=struct.unpack_from('<QIhHHHBBBB',data,40+i*24)
            h1=(ms+offset)*10**6;records.append(stamp(asset,i,'bearing',station_id='source4:device:'+str(device),frequency_hz=freq,device_reported_bandwidth_hz=bw,value=level/100,unit='dBuV',device_direct_deg=angle/100,time_candidate_h1_ns=str(h1),time_candidate_h2_ns=str(h1-28800*10**9),longitude_deg=lon/1e6,latitude_deg=lat/1e6,height_raw=alt/10,stay_time_ms=stay,device_reported_occupancy=occupy if occupy<=100 else None,device_occupancy_raw=occupy,offset_raw_ms=offset,byte_offset=40+i*24,wire_layout='40+24N'+('+tail_abac0000' if trailer else ''),position_valid=(-180e6<=lon<=180e6 and -90e6<=lat<=90e6 and lon!=0 and lat!=0)))
        raw.checkpoint(rid,asset['id'],'parsed',n,records=records);return
    if ext=='.xml':
        tree=ET.parse(path).getroot();values={e.tag:e.text for e in tree if e.tag!='PreviewTrace'}
        raw.checkpoint(rid,asset['id'],'parsed',1,records=[stamp(asset,0,'metadata',format='xml',fields=values)]);return
    if ext in ('.iq','.wav'):
        settings=None;data_offset=0;profile=cfg.get('profiles',{}).get(asset['id'],{})
        if ext=='.iq':
            rel=Path(asset['relative_path']);matches=[a for a in assets if Path(a['relative_path']).with_suffix('')==rel.with_suffix('') and a['relative_path'].lower().endswith('.xml')]
            if len(matches)!=1:raise ValueError('IQ需要同目录同名唯一XML；缺配套/冲突，不能猜采样率')
            companion=matches[0];xml=Path(companion['path']);st=xml.stat()
            if st.st_size!=companion['size'] or st.st_mtime_ns!=companion['mtime']:raise ValueError('配套XML已变化，需重新导入')
            xml_sha=digest(xml)
            if companion['sha256'] and companion['sha256']!=xml_sha:raise ValueError('配套XML校验失败')
            with raw.store.connect() as c:c.execute('UPDATE raw_asset SET sha256=? WHERE id=?',(xml_sha,companion['id']))
            tree=ET.parse(xml).getroot();settings={e.tag:e.text for e in tree if e.tag!='PreviewTrace'}
            settings['companion_asset_id']=companion['id'];settings['companion_sha256']=xml_sha
            if settings.get('DataType')!='Complex Short':raise ValueError('当前原生IQ解析器只支持经布局检查的Complex Short')
            fs=float(settings['SampleRate']);fc=float(settings['CenterFrequency']);count=asset['size']//4
            if asset['size']%4 or count!=int(settings['SampleCount']):raise ValueError('IQ字节数/复样本数与XML不一致')
            epoch=int(settings['EpochNanos']);dtype='<i2';scale=32768.;source_encoding='cs16_le_IQ';quality=84
            if not 946684800000000000<=epoch<=4102444800000000000:raise ValueError('XML EpochNanos超出支持时间范围')
        else:
            with wave.open(str(path),'rb') as w:
                meta={'channels':w.getnchannels(),'header_rate_hz':w.getframerate(),'sample_width':w.getsampwidth(),'frames':w.getnframes()}
            if meta['channels']!=2 or meta['sample_width']!=2:
                raw.checkpoint(rid,asset['id'],'unsupported',1,'普通音频或未支持容器',records=[stamp(asset,0,'metadata',format='WAV',fields=meta)]);return
            if not profile.get('evidence_asset_ids') or profile.get('encoding')!='cs16_le' or profile.get('iq_order')!='IQ':
                raw.checkpoint(rid,asset['id'],'needs_profile',0,'WAV真实复采样率/IQ顺序/缩放/时间需档案确认',records=[stamp(asset,0,'metadata',format='candidate_IQ_WAV',fields=meta)]);return
            raw.verify_profile(asset['session_id'],profile)
            fs=float(profile['sample_rate_hz']);fc=float(profile['center_frequency_hz']);epoch=int(profile['epoch_candidate_ns']);count=meta['frames'];dtype='<i2';scale=float(profile['sample_divisor']);settings=meta;quality=60;source_encoding='cs16_le_profile'
            with path.open('rb') as f:
                f.seek(12)
                while True:
                    header=f.read(8)
                    if len(header)!=8:raise ValueError('WAV没有data块')
                    tag,size=struct.unpack('<4sI',header)
                    if tag==b'data':data_offset=f.tell();break
                    f.seek(size+(size%2),1)
        if not (0<fs<=200e6 and 0<fc<=30e9 and scale>0):raise ValueError('IQ参数超出支持范围')
        first=int(cfg.get('start_sample',0));requested=cfg.get('max_samples');last=min(count,first+int(requested)) if requested is not None else count
        if not 0<=first<last<=count:raise ValueError('选定样本范围为空或越界')
        frame=max(2,int(fs*float(cfg.get('frame_ms',10))/1000));frame=min(frame,1048576);requested=int(cfg.get('nperseg',8192))
        if 3e6<=fc<30e6:
            required=2**int(np.ceil(np.log2(max(2,1.5*fs/3000))))
            if required>65536:raise ValueError('当前采样率与Welch段长上限无法支撑3kHz信道，需设备降采样或明确滤波重采样适配')
            requested=max(requested,required);frame=max(frame,requested)
        nper=min(requested,frame)
        if nper<2:raise ValueError('Welch段长不足')
        iq=np.memmap(path,dtype=dtype,mode='r',offset=data_offset,shape=(count,2));next_i=start;total=(last-first+frame-1)//frame
        for i in range(start,total):
            raw.check(rid);a=first+i*frame;b=min(last,a+frame)
            if b-a<nper:
                raw.checkpoint(rid,asset['id'],'parsed',i,records=[stamp(asset,i,'tail',samples=b-a,reason='不足Welch段长，不扩写观测')]);return
            z=(iq[a:b,0].astype('float64')+1j*iq[a:b,1].astype('float64'))/scale
            freq,p=welch(z,fs=fs,window='hann',nperseg=nper,noverlap=nper//2,return_onesided=False,detrend=False,scaling='density');freq=np.fft.fftshift(freq)+fc;p=np.fft.fftshift(p);df=fs/nper;edges=np.r_[freq-df/2,freq[-1]+df/2]
            values=10*np.log10(np.maximum(p,np.finfo(float).tiny));valid=np.isfinite(values)
            if ext=='.iq' and float(settings.get('IFBandwidth') or 0)>0:valid&=abs(freq-fc)<float(settings['IFBandwidth'])/2
            dest=folder/(str(i)+'.npz');tmp=folder/(str(i)+'.tmp.npz');np.savez(tmp,psd_db=values,freq_edges_hz=edges,valid=valid);os.replace(tmp,dest)
            t=epoch+round(a/fs*1e9);end=epoch+round(b/fs*1e9)
            row=stamp(asset,i,'spectrum',time_ns=str(t),end_ns=str(end),time_basis='unix_epoch_ns_format_profile',station_id='iq:'+str(settings.get('SerialNumber',profile.get('station_id','unknown'))),time_candidate_h1_ns=str(t),candidate_end_h1_ns=str(end),frequency_hz=fc,unit='dB(digital_amplitude_squared/Hz)',array_path=str(dest),array_sha256=digest(dest),sample_start=a,sample_count=b-a,sample_rate_hz=fs,nperseg=nper,noverlap=nper//2,source_encoding=source_encoding,normalization_divisor=scale,xml_scale_applied=False,settings=settings,quality=quality)
            raw.checkpoint(rid,asset['id'],'parsing',i+1,records=[row]);progress(min(94,int(90*(i+1)/total)),f'IQ帧{i+1}/{total}（实际支持{b-a}样本）')
        raw.checkpoint(rid,asset['id'],'parsed',total);return
    if ext=='.csv':
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f)
            if not {'longitude','latitude','report_time','device_code'}<=set(reader.fieldnames or []):
                # A standard calibrated measurement CSV is supported as a separate parser.
                if not {'station_id','time_ns','value','unit','frequency_hz','longitude_deg','latitude_deg'}<=set(reader.fieldnames or []):raise ValueError('CSV表头不匹配RTK或标准原测量格式')
                kind='measurement'
            else:kind='reference'
            pending=[];count=0
            for i,r in enumerate(reader):
                count=i+1
                if i<start:continue
                raw.check(rid)
                if kind=='reference':row=stamp(asset,i,kind,reference_device_id=r['device_code'],longitude_deg=float(r['longitude']),latitude_deg=float(r['latitude']),height_raw=r.get('altitude'),raw_time_text=r['report_time'],source_row=i+2)
                else:row=stamp(asset,i,kind,**{k:v for k,v in r.items() if k not in ('id','kind','ordinal','quality','time_ns')},raw_time_text=r['time_ns'],source_row=i+2)
                pending.append(row)
                if len(pending)>=1000:raw.checkpoint(rid,asset['id'],'parsing',i+1,records=pending);pending=[]
            raw.checkpoint(rid,asset['id'],'parsed',count,records=pending)
        return
    if ext in ('.txt','.docx','.pdf','.json','.xlsx','.sql'):
        message='资料/协议证据可供审核；不执行内容'
        if ext=='.txt':
            with path.open('rb') as f:head=f.read(2048).decode('utf8',errors='replace')
            if 'I_Data' in head or 'centerfreq' in head:message='文本IQ已识别，真实采样率/编码需专用档案，未当作普通观测'
        raw.checkpoint(rid,asset['id'],'needs_profile' if 'IQ' in message else 'parsed',1,message,records=[stamp(asset,0,'document',description=message)]);return
    raw.checkpoint(rid,asset['id'],'unsupported',0,'缺少已核验协议版本，保留原件；不执行程序或猜测物理字段')
