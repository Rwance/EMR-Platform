"""冻结场图的任意点查询。输入已发布切片及ENU点，输出同模型均值/标准差/状态。

说明书7.1、8.2；仅读校验通过的模型数组，不重新拟合，不跨版本读取源文件。
"""
import numpy as np
from ..common import clean
from .field_gp import RadioMapEstimator
from .storage import load_array
from .applicability import field_applicability


def query_frozen_model(store, run_id: str, slice_index: int, positions_m: list[list[float]]) -> dict:
    """位置m为N×2或N×3；返回dBV/m、dB条件标准差、状态码及版本。超限/维度冲突显式报错。"""
    result = store.result(run_id)
    slices = result.get('slices', [])
    if not 0 <= slice_index < len(slices):
        raise ValueError('场图切片索引越界')
    selected = slices[slice_index]
    metadata = selected.get('model', {})
    if metadata.get('algorithm') != 'matern_5_2_residual_gp':
        raise ValueError('此历史版本没有冻结GP模型；可查看原网格或创建新版本')
    maximum = metadata['configuration']['gp']['maximum_query_points']
    if not positions_m or len(positions_m) > maximum:
        raise ValueError('点查询为空或超过该模型的配置上限')
    references = selected['array_references']
    arrays = {name.removeprefix('model_'): load_array(reference, store.data)
              for name, reference in references.items() if name.startswith('model_')}
    model = RadioMapEstimator.restore(metadata, arrays)
    prediction = model.predict(np.asarray(positions_m, float))
    return clean({'run_id': run_id, 'slice_id': selected['slice_id'], 'positions_m': positions_m,
        'values_dbv_per_m': prediction['values'], 'latent_standard_deviation_db': prediction['latent_standard_deviation_db'],
        'observation_standard_deviation_db': prediction['observation_standard_deviation_db'], 'state': prediction['state'],
        'time_ns': selected['time_ns'], 'frequency_hz': selected['frequency_hz'], 'height_m': selected['height_m'],
        'state_codes': metadata['state_codes'], 'standard_deviation_definition': metadata['standard_deviation_definition'],
        **field_applicability(result, selected)})
