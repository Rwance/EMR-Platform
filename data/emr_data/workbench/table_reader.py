"""有界表格与参考资料读取：输入CSV/XLSX/SQL，输出原始字段、行号及参考性质。

不执行SQL，不执行公式，不把参考轨迹变为算法观测。对应规范3.2.2与实施依据任务边界。

依据：docs/workbench_stage1.md 第3节。"""
import csv
import hashlib
import re
from pathlib import Path
from typing import Iterator
from xml.etree import ElementTree
from zipfile import ZipFile

from ..common import Quality, config_hash
from .contracts import settings
from .reader import read_window, window_evidence

SHEET_NAMESPACE = {'sheet': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def csv_rows(path: Path, start_record: int, record_limit: int) -> Iterator[dict]:
    """流式CSV窗口；RTK仅作ReferencePosition，原始无时区时间不静默转UTC。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为原始CSV；start_record为0起始数据行号，不含表头；record_limit为最多数据行数。
    返回：原始字段与参考角色记录迭代器，经纬度为度，未确认的源时间保持原字符串。
    质量：TIME_UNCERTAIN和IDENTITY_UNCERTAIN表示尚未确认时区与参考设备身份。"""
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.DictReader(stream)
        for record_index, fields in enumerate(rows):
            if record_index < start_record:
                continue
            if record_index >= start_record + record_limit:
                break
            reference = 'device_code' in fields and 'report_time' in fields
            yield {'record_index': record_index, 'record_kind': 'ReferencePosition' if reference else 'TabularMeasurementCandidate',
                   'raw_fields': fields, 'time_ns': None, 'raw_time_text': fields.get('report_time'),
                   'longitude_deg': float(fields['longitude']) if fields.get('longitude') else None,
                   'latitude_deg': float(fields['latitude']) if fields.get('latitude') else None,
                   'quality': int(Quality.TIME_UNCERTAIN | Quality.IDENTITY_UNCERTAIN),
                   'reference_only': reference, 'total_records': None,
                   'evidence': {'source_path': str(path), 'source_row': record_index + 2, 'checksum_scope': 'catalog_header_plus_parsed_row', 'parsed_row_sha256': hashlib.sha256(repr(sorted(fields.items())).encode()).hexdigest()},
                   'limitations': ['参考设备身份与目标映射未确认，不作为定位器输入'] if reference else ['字段已读取，单位与标定尚待任务适配']}


def shared_strings(package: ZipFile) -> list[str]:
    """有界读取Excel共享字符串；无公式执行，超资源限额显式拒绝。
    
    依据：docs/workbench_stage1.md 第3节。"""
    if 'xl/sharedStrings.xml' not in package.namelist():
        return []
    maximum = settings()['algorithm']['resource']['xlsx_shared_string_limit']
    result = []
    with package.open('xl/sharedStrings.xml') as stream:
        for event, element in ElementTree.iterparse(stream, events=('end',)):
            if element.tag.endswith('}si'):
                result.append(''.join(element.itertext()))
                element.clear()
                if len(result) > maximum:
                    raise ValueError('XLSX共享字符串超过配置上限')
    return result


def xlsx_rows(path: Path, start_record: int, record_limit: int) -> Iterator[dict]:
    """流式第一工作表并保留列标；源4台站表幅度为dBμV，不转为dBV/m。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为原始XLSX；start_record为0起始数据行号，不含表头；record_limit为最多行数。
    返回：首表原始字段迭代器、行号和字段校验和，不计算公式或物理场强。
    质量：UNCALIBRATED、TIME_UNCERTAIN、IDENTITY_UNCERTAIN分别保留标定、时间与身份缺口。"""
    limits = settings()['algorithm']['resource']
    with ZipFile(path) as package:
        if sum(item.file_size for item in package.infolist()) > limits['xlsx_uncompressed_max_bytes']:
            raise ValueError('XLSX解压体积超过配置限额：' + str(path))
        strings = shared_strings(package)
        worksheet = 'xl/worksheets/sheet1.xml'
        if worksheet not in package.namelist():
            raise ValueError('XLSX缺少第一工作表，不猜工作表映射')
        headings = {}
        record_index = 0
        with package.open(worksheet) as stream:
            for event, element in ElementTree.iterparse(stream, events=('end',)):
                if not element.tag.endswith('}row'):
                    continue
                cells = {}
                for cell in element.findall('sheet:c', SHEET_NAMESPACE):
                    column = re.sub(r'\d', '', cell.get('r', ''))
                    value = cell.findtext('sheet:v', default='', namespaces=SHEET_NAMESPACE)
                    if cell.get('t') == 's' and value:
                        value = strings[int(value)]
                    if cell.get('t') == 'inlineStr':
                        value = ''.join(cell.itertext())
                    cells[column] = value
                if not headings:
                    headings = cells
                    element.clear()
                    continue
                if start_record <= record_index < start_record + record_limit:
                    raw_fields = {headings.get(column, column): value for column, value in cells.items()}
                    yield {'record_index': record_index, 'record_kind': 'StationTableCandidate',
                           'raw_fields': raw_fields,
                           'quality': int(Quality.UNCALIBRATED | Quality.IDENTITY_UNCERTAIN | Quality.TIME_UNCERTAIN),
                           'evidence': {'source_path': str(path), 'worksheet': worksheet, 'source_row': element.get('r'),
                                        'parsed_row_sha256': config_hash(raw_fields), 'checksum_scope': 'parsed_row_and_catalog_header_not_entire_xlsx'},
                           'limitations': ['表格可能是设备目标报告，并非固定监测点位表', 'Excel时间序列保留原值；未确认时区/日期系统不生成UTC', '幅度(dBμV)不等于电场强度'], 'total_records': None}
                record_index += 1
                element.clear()
                if record_index >= start_record + record_limit:
                    break


def sql_schema_preview(path: Path) -> dict:
    """仅探测SQL建表声明，不执行任何SQL，不自动信任源身份。
    
    依据：docs/workbench_stage1.md 第3节。
    
    参数：path为原始SQL文本路径，读取量受text_probe_bytes限制。
    返回：有界头中的表名及字节SHA；UNSUPPORTED表示未接入业务表映射，不执行SQL。"""
    length = min(path.stat().st_size, settings()['algorithm']['resource']['text_probe_bytes'])
    payload = read_window(path, 0, length)
    text = payload.decode('utf-8', errors='replace')
    return {'record_index': 0, 'record_kind': 'DatabaseSchemaReference',
            'tables_in_header': re.findall(r'CREATE TABLE\s+`([^`]+)`', text),
            'quality': int(Quality.UNSUPPORTED), 'total_records': 1,
            'evidence': window_evidence(path, 0, payload),
            'limitations': ['只探测有界SQL头，未执行脚本；业务表映射尚未接入']}
