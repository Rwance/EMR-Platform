"""历史emr导入兼容入口；实际源码按data/runtime/业务域归属，不复制业务实现。"""
from pathlib import Path
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
__path__.extend([str(_PROJECT_ROOT/'runtime'/'emr_runtime'), str(_PROJECT_ROOT/'data'/'emr_data')])
__version__ = '3.0.0'
