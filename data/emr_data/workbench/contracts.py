"""定义任务、读取窗口与四态；输入来自API，输出校验模型，不执行物理算法。

对应workbench_stage1第架构/规则配置节，比赛规范第2.2.1节。

依据：docs/workbench_stage1.md 第5节。"""
from enum import StrEnum
from functools import lru_cache
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from ..common import ROOT


class TaskKind(StrEnum):
    OCCUPANCY = 'occupancy'
    FIELD = 'field'
    TRAJECTORY = 'trajectory'


class OccupancyState(StrEnum):
    OCCUPIED = 'OCCUPIED'
    IDLE = 'IDLE'
    UNOBSERVED = 'UNOBSERVED'
    INVALID = 'INVALID'


class CatalogFileStatus(StrEnum):
    DISCOVERED = 'discovered'
    CHANGED = 'changed'
    MISSING = 'missing'
    UNREADABLE = 'unreadable'


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class CatalogScanRequest(StrictRequest):
    root_id: str = '0'
    relative_path: str = ''


class ParseRequest(StrictRequest):
    task_kind: TaskKind
    catalog_file_ids: list[str] = Field(min_length=1)
    start_record: int = Field(default=0, ge=0)
    record_limit: int | None = Field(default=None, gt=0)
    name: str = Field(default='真实资料解析', min_length=1, max_length=150)


@lru_cache
def settings() -> dict[str, Any]:
    """加载已登记YAML；无物理单位转换、无质量判断；对应规则配置节。
    
    依据：docs/workbench_stage1.md 第5节。"""
    documents = {}
    for name in ('rules', 'algorithm'):
        with (ROOT / 'config' / f'{name}.yaml').open(encoding='utf-8') as stream:
            document = yaml.safe_load(stream)
        if not isinstance(document, dict) or 'version' not in document:
            raise ValueError(f'配置{name}缺少映射或版本')
        documents[name] = document
    return documents
