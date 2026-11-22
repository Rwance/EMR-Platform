"""统一只读原语：输入登记路径和字节窗口，返回原始字节及片段证据。

不选择业务文件，不猜单位，不生成全量数组。对应架构图common+reader和实施依据第架构节。

依据：docs/workbench_stage1.md 第2节。"""
import hashlib
import os
from pathlib import Path
from typing import Any

from ..common import config_hash
from .contracts import settings


def read_window(path: Path, offset_bytes: int, length_bytes: int) -> bytes:
    """按字节读有限窗口；返回原始字节，无质量位；越界/超预算显式失败。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：path为原始只读路径；offset_bytes为起始字节偏移；length_bytes为读取字节数。
    返回：原始bytes；本层不赋质量位，越界或超过配置预算抛ValueError。"""
    maximum = settings()['algorithm']['resource']['single_read_max_bytes']
    if offset_bytes < 0 or length_bytes < 0 or length_bytes > maximum:
        raise ValueError(f'读取窗口超出限制：{path} offset={offset_bytes} bytes={length_bytes}')
    if offset_bytes + length_bytes > path.stat().st_size:
        raise ValueError(f'读取窗口超过文件末尾：{path} offset={offset_bytes}')
    with path.open('rb') as stream:
        stream.seek(offset_bytes)
        payload = stream.read(length_bytes)
    if len(payload) != length_bytes:
        raise ValueError(f'原文件在读取中截断：{path}')
    return payload


def validate_source(catalog_file: dict[str, Any]) -> Path:
    """检查大小、mtime_ns及已登记头片段；非全文件SHA，变化后须重新登记。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：catalog_file包含已登记绝对路径、size_bytes、mtime_ns和header_sha256。
    返回：校验后的Path；不返回物理质量位。缺失或变化显式失败。"""
    path = Path(catalog_file['absolute_path'])
    status = path.stat()
    if status.st_size != catalog_file['size_bytes'] or status.st_mtime_ns != catalog_file['mtime_ns']:
        raise ValueError(f'来源大小或mtime已变化，请重新扫描：{path}')
    length = min(status.st_size, settings()['algorithm']['resource']['probe_bytes'])
    checksum = hashlib.sha256(read_window(path, 0, length)).hexdigest()
    if checksum != catalog_file['header_sha256']:
        raise ValueError(f'来源头片段校验不符：{path}')
    return path


def window_evidence(path: Path, offset_bytes: int, payload: bytes) -> dict[str, Any]:
    """返回实际读取片段的SHA及偏移bytes；不宣称覆盖未读取原文件内容。
    
    依据：docs/workbench_stage1.md 第2节。
    
    参数：path为来源路径；offset_bytes为起始字节偏移；payload为本次真实读取的字节。
    返回：字节范围及SHA256字典；校验范围不包含未读取部分，无质量位。"""
    return {'source_path': str(path), 'byte_offset': offset_bytes,
            'length_bytes': len(payload), 'window_sha256': hashlib.sha256(payload).hexdigest(),
            'checksum_scope': 'exact_read_window_not_whole_file'}


def source_identifier(path: Path) -> str:
    """生成路径索引键，不编码辐射源身份；对应实施依据第架构节。
    
    依据：docs/workbench_stage1.md 第2节。"""
    return config_hash(os.path.abspath(path).casefold())
