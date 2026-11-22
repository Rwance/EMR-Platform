"""历史基线算法导入兼容，各基线实际归属重建子任务。"""
from pathlib import Path
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
__path__.extend([str(_PROJECT_ROOT/'reconstruction'/name/'baseline') for name in ('occupancy','field','trajectory')])
