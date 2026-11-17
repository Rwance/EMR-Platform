"""场图显示范围不变量；仅代数统计量，不创建监测样本或修改模型。"""
from emr.calculation.field_display import locked_color_limits, display_settings


def test_color_scale_includes_all_replay_slices_and_does_not_follow_current_frame():
    records=[{'finite_count':1,'minimum_dbv_per_m':-53.3,'maximum_dbv_per_m':-48.6},
             {'finite_count':2,'minimum_dbv_per_m':-71.2,'maximum_dbv_per_m':-60.7}]
    assert locked_color_limits(records,display_settings()['field'])==[-72.,-48.]


def test_empty_slice_is_not_zero_field_and_does_not_bias_color_range():
    records=[{'finite_count':0,'minimum_dbv_per_m':None,'maximum_dbv_per_m':None},
             {'finite_count':1,'minimum_dbv_per_m':-50.5,'maximum_dbv_per_m':-50.5}]
    assert locked_color_limits(records,display_settings()['field'])==[-51.,-50.]


def test_constant_integer_field_has_nonzero_color_scale_without_changing_value():
    records=[{'finite_count':10000,'minimum_dbv_per_m':-50.,'maximum_dbv_per_m':-50.}]
    assert locked_color_limits(records,display_settings()['field'])==[-50.5,-49.5]
    assert records[0]['minimum_dbv_per_m']==records[0]['maximum_dbv_per_m']==-50.


def test_all_missing_field_uses_explicit_fallback_color_scale():
    assert locked_color_limits([],display_settings()['field'])==[-100.,-20.]
