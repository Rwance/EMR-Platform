"""本子任务输入/输出契约；不声称存在尚未接入的分类或预测模型。"""
from pydantic import BaseModel, ConfigDict, Field

class TaskInput(BaseModel):
    """输入保持来源版本；UTC为纳秒十进制字符串，不能由前端浮点往返。"""
    model_config = ConfigDict(extra='forbid')
    parent_run_id: str | None = None
    source_file_ids: list[str] = Field(default_factory=list)
    cutoff_ns: str | None = Field(default=None, pattern=r'^-?[0-9]+$')
    model_version: str | None = None

class TaskOutput(BaseModel):
    """结果必须带真实模型版本、输入引用及质量位；未知值保持null。"""
    model_config = ConfigDict(extra='forbid')
    run_id: str
    input_run_ids: list[str]
    algorithm_version: str
    quality: int
    artifact_manifest_uri: str
