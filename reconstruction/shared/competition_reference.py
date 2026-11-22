"""比赛基准范围校验。输入锁定任务与独立参考，只核对对象和时空范围，不向重建器提供答案。

依据：比测规范2.2.1。绝对占用率误差保留原始值，官方缩放歧义另列。
"""
from ..common import to_ns


def validate_occupancy_reference(options: dict, reference: dict) -> None:
    """比赛基准须明确同一600秒UTC窗口、可信源对象和唯一频点；不接受站级结果冒充源级。

    参数：options为冻结任务；reference含十进制ns或带时区ISO时间、源占用率和频点比例。
    返回：无；范围、对象或来源缺失时抛ValueError，评分任务保留invalid_reference原因。
    """
    if options.get('analysis_profile') != 'competition':
        return
    if reference.get('template_only'):
        raise ValueError('评分参考仍是空模板')
    if not reference.get('reference_source_description'):
        raise ValueError('比赛基准须声明独立来源reference_source_description')
    for name in ('start_ns', 'end_ns'):
        if reference.get(name) is None or to_ns(reference[name]) != int(options[name]):
            raise ValueError('占用基准须明确与本次600秒任务相同的' + name)
    records = reference.get('records', [])
    source_ids = [row.get('source_id') for row in records]
    if not records or not all(source_ids) or len(source_ids) != len(set(source_ids)):
        raise ValueError('比赛信道基准需按唯一source_id列出，不能用站级信道代替源')
    if reference.get('metric_basis', 'full_window') != 'full_window':
        raise ValueError('比赛源级基准必须采用full_window口径')
    points = reference.get('frequency_points', [])
    if not points:
        raise ValueError('比赛频段基准缺少预定frequency_points')
    point_keys = [(str(row['station_id']), row['frequency_hz'], row.get('grid_id')) for row in points]
    if len(set(point_keys)) != len(point_keys):
        raise ValueError('频点基准重复，不允许重复加权改变M/N分母')


def validate_field_reference(submission: dict, reference: dict) -> None:
    """核对固定区域和全部50个时频格键，禁止评分时改格、改分钟或缩小分母。规范2.2.1。"""
    if reference.get('template_only') or not reference.get('reference_source_description'):
        raise ValueError('场强基准须填写真实独立来源，不能使用空模板')
    if reference.get('grid_definition') != submission['grid_definition']:
        raise ValueError('评分基准与运行前固定的网格定义不一致')
    def point_key(row: dict) -> tuple:
        """将同一网格时刻规范为UTC纳秒/Hz/i/j键。"""
        spatial = tuple(row.get(name) for name in ('cell_id', 'x_m', 'y_m', 'z_m', 'height_reference', 'value_method'))
        return to_ns(row['time_ns']), row['frequency_hz'], row['grid_i'], row['grid_j'], spatial
    expected = {point_key(row) for row in submission['records']}
    supplied = [point_key(row) for row in reference['records']]
    if len(supplied) != len(expected) or set(supplied) != expected:
        raise ValueError('场强基准必须恰好覆盖预定5格和10个分钟起点，共50项')
