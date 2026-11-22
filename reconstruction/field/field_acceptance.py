"""核查冻结场强版本的正式评估条件，输入结果与配置，输出逐项准入依据。

只读取已发布元数据，不重建场图、不生成参考值、不修改历史记录。规范2.2.1规定
50点计分，未规定单独的通过分数线；本模块区分具备评估条件、满分与官方验收。
"""
from copy import deepcopy
from math import isfinite

from ..common import Quality, config_hash
from .competition import validate_competition_field
from .configuration import parameters, rules
from .scoring import complete_field_reference


def _task_definition_check(options: dict) -> tuple[bool, str]:
    if options.get('analysis_profile') != 'competition':
        return False, '当前是分析/工程版本，没有锁定正式600秒任务与5个评分格'
    try:
        validate_competition_field(deepcopy(options))
    except (ValueError, KeyError, TypeError) as error:
        return False, str(error)
    definition = options.get('vertical_definition', {})
    if definition.get('definition_basis') != 'official':
        return False, '评分格高度、竖向基准和取值方式缺少正式任务依据'
    return True, '正式任务的区域、600秒窗口、5格及高度定义完整'


def _calibration_check(slices: list[dict], options: dict, engineering: bool) -> bool:
    if not slices or engineering or options.get('field_calibration_mode') != 'strict':
        return False
    for field_slice in slices:
        if field_slice.get('calibration_basis') != 'provided_calibration':
            return False
        if int(field_slice.get('quality', 0)) & int(Quality.UNCALIBRATED):
            return False
        profiles = field_slice.get('calibration_profiles', [])
        if not profiles or any(profile.get('status') != 'valid' or not profile.get('evidence_description') for profile in profiles):
            return False
    return True


def _time_check(slices: list[dict]) -> bool:
    if not slices:
        return False
    for field_slice in slices:
        if field_slice.get('temporal_basis', '').startswith('engineering_'):
            return False
        if int(field_slice.get('quality', 0)) & int(Quality.TIME_UNCERTAIN):
            return False
        profiles = field_slice.get('calibration_profiles', [])
        if not profiles:
            return False
        for profile in profiles:
            definition = profile.get('measurement_definition', {})
            uncertainty_s = definition.get('time_uncertainty_s')
            if not definition.get('time_sync_evidence') or definition.get('clock_offset_ns') is None:
                return False
            if not isinstance(uncertainty_s, (int, float)) or not 0 <= uncertainty_s <= parameters()['field']['time_tolerance_s']:
                return False
    return True


def _scored_reference_check(scoring: dict, configuration: dict, submission: dict) -> tuple[bool, str]:
    if not configuration.get('reference_file_ids') or not scoring.get('reference_source_description'):
        return False, '没有已登记且声明独立来源的真实参考场强文件'
    if scoring.get('score_status') != 'fixed_reference_evaluated':
        return False, '尚未完成符合固定网格定义的50点独立对照'
    try:
        rows = scoring.get('rows', [])
        if not complete_field_reference(rows):
            return False, '参考不是5格×10个连续分钟起点的完整50点'
        if any(not isfinite(row['reference_value_dbv_per_m']) for row in rows):
            return False, '参考场强存在非有限值'
        from .competition_reference import validate_field_reference
        validate_field_reference(submission, {
            'reference_source_description': scoring['reference_source_description'],
            'grid_definition': scoring.get('reference_grid_definition'), 'records': rows,
        })
        if not _score_arithmetic_consistent(scoring):
            return False, '评分分子、缺失数、误差或逐点信用与冻结预测不一致'
    except (ValueError, KeyError, TypeError) as error:
        return False, '参考与冻结提交不一致：' + str(error)
    return True, '50个独立参考与预先冻结的时刻、频率、格子及高度一致；来源声明不等于第三方认证'


def _score_arithmetic_consistent(scoring: dict) -> bool:
    credits = []
    missing_count = 0
    for row in scoring['rows']:
        prediction = row.get('predicted_dbv_per_m')
        if prediction is not None and not isfinite(prediction):
            return False
        error = abs(prediction - row['reference_value_dbv_per_m']) if prediction is not None else None
        credit = 0
        for limit_db, points in zip(rules()['field']['scoring_error_limits_db'], rules()['field']['scoring_credits']):
            if error is not None and error <= limit_db:
                credit = points
                break
        if row.get('absolute_error_db') != error or row.get('credit') != credit:
            return False
        credits.append(credit)
        missing_count += prediction is None
    return (scoring.get('official_score') == sum(credits)
            and scoring.get('reference_count') == len(credits)
            and scoring.get('missing_count') == missing_count)


def _submission_check(submission: dict, options: dict, task_ready: bool) -> bool:
    if not task_ready:
        return False
    from .configuration import nanoseconds_per_second
    from .field_vertical import cell_query_position, spatial_grid_definition
    definition = spatial_grid_definition(options, options['origin_lon_lat_alt'])
    if submission.get('grid_definition') != definition:
        return False
    step_ns = rules()['field']['scoring_minute_step_s'] * nanoseconds_per_second()
    expected = set()
    for minute in range(rules()['field']['scoring_minute_count']):
        for cell in options['evaluation_cells']:
            expected.add((cell['cell_id'], int(options['start_ns']) + minute * step_ns,
                          options['field_frequency_hz'], cell['grid_i'], cell['grid_j'],
                          *cell_query_position(cell, definition), 'ENU_UP', cell['value_method']))
    try:
        rows = submission.get('records', [])
        actual = [(row['cell_id'], int(row['time_ns']), row['frequency_hz'], row['grid_i'], row['grid_j'],
                   row['x_m'], row['y_m'], row['z_m'], row['height_reference'], row['value_method']) for row in rows]
    except (ValueError, KeyError, TypeError):
        return False
    return len(actual) == len(expected) and set(actual) == expected


def audit_field_acceptance(result: dict, configuration: dict | None = None) -> dict:
    """返回只读正式适用性检查，单位沿用dBV/m、UTC ns及ENU m，不将质量位解释成概率。

    参数：result为冻结场强结果；configuration可覆盖尚未发布结果的配置来源。
    返回：checks及阻断原因、评估资格、满分条件；official_acceptance_passed始终保留null，
    因规则未定义通过线且程序不能代替组委会结论。规范2.2.1（2）、方案第9章。
    """
    configuration = configuration if configuration is not None else result.get('metadata', {}).get('configuration', {})
    options = configuration.get('options', {})
    slices = result.get('slices', [])
    submission = result.get('competition_submission', {})
    scoring = result.get('scoring', {})
    task_ready, task_reason = _task_definition_check(options)
    reference_ready, reference_reason = _scored_reference_check(scoring, configuration, submission)
    checks = []

    def record(identifier: str, ready: bool, reason: str) -> None:
        checks.append({'check_id': identifier, 'satisfied': bool(ready), 'reason': reason})

    record('frozen_task_definition', task_ready, task_reason)
    record('field_grid_available', bool(slices), '已生成冻结网格' if slices else '没有合格场强网格')
    calibrated = _calibration_check(slices, options, bool(result.get('engineering_estimate')))
    record('measured_receiver_calibration', calibrated,
           '已提供有效校准来源及严格模式结果' if calibrated else '未具备真实接收链校准；理想天线/零线损属于工程假设')
    timed = _time_check(slices)
    record('measurement_time_basis', timed,
           '切片使用明确同步依据与时间误差' if timed else '同步/时间误差依据不足，工程窗口平均不能作为分钟起点瞬时值')
    height_ready = bool(slices) and all(field_slice.get('spatial_height_verified') is True and field_slice.get('height_reference') == 'ENU_UP' for field_slice in slices)
    record('receiver_spatial_height', height_ready,
           '接收测点具备可追溯空间高度' if height_ready else '接收天线空间高度未核实；暂定12m显示高度不能代替测量依据')
    expected_count = rules()['field']['scoring_cell_count'] * rules()['field']['scoring_minute_count']
    submission_ready = _submission_check(submission, options, task_ready)
    record('frozen_fifty_point_submission', submission_ready,
           '已保存预先规定的全部50项提交' if submission_ready else '没有正式任务对应的冻结50项提交，不能自行挑选五格')
    record('independent_fifty_point_reference', reference_ready, reference_reason)
    ready = all(check['satisfied'] for check in checks)
    rows = scoring.get('rows', [])
    full_credit = ready and all(row.get('absolute_error_db') is not None and row['absolute_error_db'] <= rules()['field']['scoring_error_limits_db'][0] for row in rows)
    return {
        'assessment_status': 'evaluated_full_credit' if full_credit else 'evaluated' if ready else 'blocked_required_evidence',
        'ready_for_formal_evaluation': ready, 'full_credit_achieved': full_credit if ready else None,
        'official_acceptance_passed': None,
        'official_acceptance_reason': '规范只给出逐点评分规则，未规定独立通过分数线；不能代替组委会验收结论',
        'score_out_of_ten': scoring.get('official_score') if ready else None,
        'required_reference_count': expected_count, 'provided_reference_count': len(rows),
        'checks': checks, 'blocking_check_ids': [check['check_id'] for check in checks if not check['satisfied']],
        'rules_basis': 'current_verified_competition_rules',
        'rules_version': rules()['version'], 'rules_sha256': config_hash(rules()),
        'scope': '冻结元数据准入检查；不代替原件校验、校准真实性审核或独立现场精度验证',
    }
