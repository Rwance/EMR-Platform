"""场强七步工作流的边界检查；数值例是手算断言，不生成监测资料。"""
import pytest

from emr.calculation.field_workflow import receiver_origin, describe_field_workflow
from emr.calculation.field_planning import slice_plans
from emr.calculation.field_points import select_position_observations
from emr.calculation.configuration import parameters


def test_reference_origin_uses_receiver_not_target_location():
    records = [
        {'record_kind': 'LocationFix', 'longitude_deg': 100, 'latitude_deg': 20},
        {'record_kind': 'ReceiverFieldObservation', 'station_id': '1', 'time_ns': '10',
         'longitude_deg': 113.5, 'latitude_deg': 31.8},
    ]
    assert receiver_origin(records, {})[:2] == [113.5, 31.8]
    assert receiver_origin(records, {'origin_lon_lat_alt': [114, 32, 10]}) == [114, 32, 10]


def test_same_station_conflicting_levels_are_not_silently_averaged():
    records = [dict(station_id='receiver', source_file_id='algebra', observation_id=str(index),
                    time_ns='0', field_dbv_per_m=level)
               for index, level in enumerate([-40, -20])]
    selected, value, reason = select_position_observations(records, 0)
    assert value is None and len(selected) == 2
    assert '冲突' in reason


def test_engineering_height_strata_are_not_merged_into_one_field():
    records = [dict(frequency_hz=800e6, bandwidth_hz=25000, height_m=1.5,
                    height_datum='AGL_assumed', polarization='unspecified_assumed', detector='RMS_assumed',
                    calibration_basis='engineering_assumed', engineering_height_stratum=str(height),
                    time_ns='0', position_m=[float(height), 0]) for height in [0, 10]]
    plans = slice_plans(records, {**parameters()['field'], 'field_time_mode': 'observed'})
    assert len(plans) == 2
    assert {plan[3]['engineering_height_stratum'] for plan in plans} == {'0', '10'}


def test_empty_workflow_reports_all_seven_steps_without_inventing_supported_grid():
    result = describe_field_workflow([], [], [], {})
    assert len(result['steps']) == 7
    assert result['supported_grid_cells'] == result['supported_slice_count'] == 0
    assert result['target_positions_used'] is False
    assert result['engineering_parameters'] is None
