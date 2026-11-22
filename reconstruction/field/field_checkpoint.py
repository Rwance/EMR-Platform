"""场强切片恢复：输入已锁定观测及配置，输出校验后的切片元数据。

不读评分参考；完整切片复用，未提交切片重算，损坏检查点显式失败。依据方案第8章。
"""
from ..common import config_hash, read_json
from ..workbench.runner import atomic_json
from .configuration import parameters
from .field import reconstruct_slice
from .storage import load_array, store_array


def recover_or_compute_slice(store, run: dict, observations: list[dict], time_ns: int, frequency_hz: float, options: dict) -> dict:
    """UTC ns/Hz观测到二维dBV/m格；同配置检查点才复用，SHA不符抛异常。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    slice_id = config_hash([time_ns, frequency_hz, options])[:parameters()['artifact_key_characters']]
    folder = store.data / 'derived' / run['id'] / ('field_' + slice_id)
    checkpoint = folder / 'slice.json'
    if checkpoint.exists():
        saved = read_json(checkpoint)
        if saved['configuration_hash'] != run['config_hash']:
            raise ValueError('场强切片检查点配置不一致')
        for reference in saved['slice']['array_references'].values():
            load_array(reference, store.data)
        return saved['slice']
    metadata, arrays = reconstruct_slice(observations, time_ns, frequency_hz, options)
    from .field_planning import support_diagnostics
    from ..common import Quality
    used_ids = {identifier for identifiers in metadata['support_observation_ids'] for identifier in identifiers}
    profiles = {row['calibration_id']: row['calibration_evidence'] for row in observations
                if row['observation_id'] in used_ids and row.get('calibration_evidence')}
    metadata['calibration_profiles'] = list(profiles.values())
    metadata.update(support_diagnostics(metadata['measurement_positions_m'], metadata.get('measurement_supported_fraction', metadata['supported_fraction'])))
    metadata.update({name: options.get(name) for name in ('bandwidth_hz', 'polarization', 'detector', 'height_datum', 'calibration_basis')})
    if options.get('calibration_basis') == 'engineering_assumed':
        metadata['quality'] |= int(Quality.UNCALIBRATED | Quality.TIME_UNCERTAIN | Quality.ESTIMATED)
    metadata.update(record_kind='FieldSlice', slice_id=slice_id, run_id=run['id'])
    metadata['array_references'] = {name: store_array(folder, name, values) for name, values in arrays.items()}
    atomic_json(checkpoint, {'configuration_hash': run['config_hash'], 'slice': metadata})
    return metadata
