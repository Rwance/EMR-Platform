"""场强三维计算准入及结果说明，不生成平台观测或向正式库写入任务。"""
import pytest
from emr.calculation.api import validate_options
from emr.calculation.field_height_results import height_readiness


def test_3d_request_requires_explicit_vertical_definition():
 with pytest.raises(ValueError,match='声明ENU'):
  validate_options({'field_spatial_dimension':3})


def test_idw_baseline_cannot_be_called_three_dimensional():
 with pytest.raises(ValueError,match='二维基线'):
  validate_options({'field_spatial_dimension':3,'estimator':'idw'})


def test_assumed_agl_does_not_supply_spatial_height_for_3d_gp():
 with pytest.raises(ValueError,match='不提供三维空间高度'):
  validate_options({'field_spatial_dimension':3,'vertical_definition':{'declared':True},'field_height_policy':'engineering_common_agl','field_calibration_mode':'engineering'})


def test_3d_request_merges_complete_gp_configuration_without_changing_thresholds():
 options=validate_options({'field_spatial_dimension':3,'vertical_definition':{'declared':True}})
 assert options['gp']['distance_dimensions']==3
 assert options['gp']['minimum_3d_points']==6
 assert options['gp']['minimum_vertical_span_m']==5


def test_requested_3d_with_no_computed_slices_is_not_reported_as_completed_volume():
 result=height_readiness([],[],{'gp':{'distance_dimensions':3}})
 assert result['requested_dimension']==3
 assert result['volume_reconstruction_status']=='not_computed'


def test_computed_3d_layers_are_not_claimed_as_complete_continuous_volume():
 result=height_readiness([],[],{},[{'reconstruction_dimension':'three_dimensional'}])
 assert result['reconstruction_dimension']=='three_dimensional'
 assert result['volume_reconstruction_status']=='three_dimensional_model_queried_at_declared_layers'


def test_configuration_advertises_3d_option_only_from_updated_backend(tmp_path):
 from fastapi.testclient import TestClient
 from emr.api import create_app
 with TestClient(create_app(tmp_path)) as client:
  response=client.get('/api/compute/config')
  assert response.status_code==200
  assert response.json()['capabilities']['field_spatial_dimension'] is True


def test_3d_gp_constant_field_and_outside_volume_have_distinct_support_states():
 """解析常场六个轴向支撑点；仅数学不变量，不生成平台仿真资料。"""
 import copy,numpy as np
 from emr.calculation.configuration import parameters
 from emr.calculation.field_estimation import fit_slice_model
 configuration=copy.deepcopy(parameters()['field'])
 configuration['gp']['distance_dimensions']=3
 points=[(-10,0,0),(10,0,0),(0,-10,0),(0,10,0),(0,0,-10),(0,0,10)]
 compatible={point:[{'measurement_standard_uncertainty_db':1}] for point in points}
 model,metadata=fit_slice_model(compatible,np.full(6,-50.),0,800e6,configuration)
 predictions=model.predict(np.array([[0,0,0],[0,0,40]],float))
 assert metadata['dimension']==3
 np.testing.assert_allclose(predictions['values'],[-50.,-50.],atol=1e-10)
 assert bool(predictions['measurement_supported_mask'][0])
 assert not bool(predictions['measurement_supported_mask'][1])
