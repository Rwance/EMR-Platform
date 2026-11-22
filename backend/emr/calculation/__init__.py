"""重建历史模块名兼容；各子任务在reconstruction独立目录，接入在data/processing。"""
from pathlib import Path
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
__path__.extend([str(_PROJECT_ROOT/'reconstruction'/name) for name in ('shared','occupancy','field','trajectory')])
__path__.append(str(_PROJECT_ROOT/'data'/'processing'))
