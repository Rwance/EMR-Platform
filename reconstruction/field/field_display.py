"""场图显示范围与配色：读取冻结数组的统计量，给出整版固定色标。

输出仅用于视觉编码，不修改估值、模型、质量或评分；显示配置独立于算法快照。
"""
from functools import lru_cache
from pathlib import Path

import numpy as np
import yaml

from ..common import ROOT
from .storage import load_array


@lru_cache
def display_settings() -> dict:
    """返回独立显示配置；色标单位dBV/m，像素参数只影响图形分辨率。"""
    with (ROOT/'config/display.yaml').open(encoding='utf-8') as stream:
        configuration = yaml.safe_load(stream)
    return configuration


def locked_color_limits(statistics: list[dict], configuration: dict) -> list[float]:
    """以全部切片有限值极值固定本运行色标；常数图仅扩展色标，不制造数据差异。"""
    valid = [row for row in statistics if row['finite_count']]
    if not valid:
        return list(configuration['absolute_limits_dbv_per_m'])
    step_db = configuration['color_limit_step_db']
    lower = np.floor(min(row['minimum_dbv_per_m'] for row in valid)/step_db)*step_db
    upper = np.ceil(max(row['maximum_dbv_per_m'] for row in valid)/step_db)*step_db
    if upper-lower < configuration['minimum_color_span_db']:
        center = (lower+upper)/2
        lower, upper = center-configuration['minimum_color_span_db']/2, center+configuration['minimum_color_span_db']/2
    return [float(lower), float(upper)]


@lru_cache(maxsize=display_settings()['field']['cached_profiles'])
def _profile_for_arrays(data_root: str, references: tuple) -> dict:
    """逐数组映射和SHA校验，统计dBV/m极值；不全量合并网格到内存。"""
    statistics = []
    for slice_id, uri, checksum in references:
        values = load_array({'uri':uri,'sha256':checksum}, Path(data_root))
        finite = values[np.isfinite(values)]
        statistics.append({'slice_id':slice_id,'finite_count':int(finite.size),
            'minimum_dbv_per_m':float(finite.min()) if finite.size else None,
            'maximum_dbv_per_m':float(finite.max()) if finite.size else None})
    configuration = display_settings()['field']
    return {'display_version':display_settings()['version'], 'configuration':configuration,
        'run_limits_dbv_per_m':locked_color_limits(statistics,configuration), 'slice_statistics':statistics,
        'scope':'all_finite_grid_values_in_this_run_fixed_across_replay', 'changes_physical_values':False}


def field_display_profile(store, run_id: str) -> dict:
    """发布版本到固定色标；空值不进入极值统计，模型外推仍通过独立状态表达。"""
    run = store.run(run_id)
    if run['config'].get('task_kind') != 'field' or run['status'] not in ('partial','succeeded'):
        raise ValueError('只能读取已发布场图的显示配置')
    result = store.result(run_id)
    references = tuple((row['slice_id'],row['array_references']['values']['uri'],row['array_references']['values']['sha256'])
                       for row in result.get('slices',[]))
    return _profile_for_arrays(str(store.data),references)
