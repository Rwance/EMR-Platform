import os
"""场强高度契约回归。使用真实Loc及手算坐标/网格断言，不生成仿真监测数据或伪造实测校准。"""
import copy
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from emr.api import create_app
from emr.pipeline import execute
from emr.calculation.field_coordinates import resolve_field_position
from emr.calculation.field_vertical import validate_vertical_definition, validate_spatial_cells, spatial_grid_definition
from emr.calculation.field_planning import slice_plans
from emr.calculation.field_points import prepare_measurement_points
from emr.calculation.field_spatial_submission import spatial_field_submission, calculate_evaluation_samples
from emr.calculation.storage import store_array
from emr.calculation.scoring import field_score
from emr.calculation.competition_reference import validate_field_reference

SECOND = 10**9
RAW_ROOT = (Path(os.environ.get('EMR_TEST_RAW_ROOT', str(Path(__file__).parent / 'real_data'))))


def vertical_definition(basis='engineering_declared'):
    return {'origin_height_datum':'WGS84_ELLIPSOIDAL','origin_height_evidence':'unit contract, not a receiver survey',
        'region_z_min_m':0.,'region_height_m':200.,'layer_policy':'explicit_layers','layer_heights_m':[0.,20.],
        'definition_basis':basis,'definition_evidence':'unit contract, not a competition announcement'}


def spatial_options(basis='engineering_declared'):
    return {'analysis_profile':'competition','start_ns':'0','end_ns':str(600*SECOND),
        'origin_lon_lat_alt':[113.5,31.8,100.],'bounds_m':[0.,0.,1000.,1000.],
        'polarization':'vertical','detector':'RMS','bandwidth_hz':25000.,'field_frequency_hz':800e6,
        'vertical_definition':vertical_definition(basis),
        'evaluation_cells':[{'cell_id':'cell-'+str(index),'grid_i':index,'grid_j':0,
            'z_m':0. if index<3 else 20.,'value_method':'cell_center'} for index in range(5)]}


def measured_geographic_position():
    return {'longitude_deg':113.5,'latitude_deg':31.8,'geodetic_datum':'WGS84',
        'ground_altitude_m':100.,'ground_altitude_datum':'WGS84_ELLIPSOIDAL',
        'antenna_height_agl_m':1.5,'height_evidence':'coordinate algebra only'}


def test_ground_plus_antenna_height_is_not_device_reference_plus_antenna_height():
    row=measured_geographic_position()
    resolved=resolve_field_position(row,[113.5,31.8,100.])
    assert resolved['antenna_altitude_ellipsoid_m']==101.5
    assert resolved['position_enu_m']==pytest.approx([0.,0.,1.5],abs=1e-8)
    device={key:value for key,value in row.items() if not key.startswith('ground_')}
    device.update(altitude_m=100.,altitude_datum='WGS84_ELLIPSOIDAL',altitude_reference_point='device_reference')
    assert resolve_field_position(device,[113.5,31.8,100.])['position_enu_m'][2] is None
    device['antenna_offset_up_m']=.2
    assert resolve_field_position(device,[113.5,31.8,100.])['position_enu_m'][2]==pytest.approx(.2,abs=1e-8)


def test_orthometric_conversion_requires_geoid_and_uses_h_equals_H_plus_N():
    row={**measured_geographic_position(),'ground_altitude_datum':'ORTHOMETRIC'}
    assert resolve_field_position(row,[113.5,31.8,130.])['position_enu_m'][2] is None
    row.update(geoid_undulation_m=30.,geoid_model='algebraic N, not local model',vertical_datum_name='unit datum')
    resolved=resolve_field_position(row,[113.5,31.8,130.])
    assert resolved['antenna_altitude_ellipsoid_m']==131.5
    assert resolved['position_enu_m'][2]==pytest.approx(1.5,abs=1e-8)


def test_equal_antenna_agl_on_different_ground_does_not_mean_equal_spatial_layer():
    first=resolve_field_position(measured_geographic_position(),[113.5,31.8,100.])
    second=resolve_field_position({**measured_geographic_position(),'ground_altitude_m':110.},[113.5,31.8,100.])
    assert second['position_enu_m'][2]-first['position_enu_m'][2]==pytest.approx(10.,abs=1e-8)
    assert first['antenna_height_agl_m']==second['antenna_height_agl_m']==1.5


def test_unidentified_zero_altitude_stays_null_and_explicit_zero_height_remains_valid():
    unknown={'longitude_deg':113.5,'latitude_deg':31.8,'altitude_m':0.,'altitude_datum':'UNSPECIFIED_SEA_LEVEL'}
    result=resolve_field_position(unknown,[113.5,31.8,0.])
    assert result['raw_altitude_m']==0 and result['position_enu_m'][2] is None
    verified={**unknown,'altitude_datum':'WGS84_ELLIPSOIDAL',
        'altitude_reference_point':'antenna_phase_center','height_evidence':'zero height algebra'}
    assert resolve_field_position(verified,[113.5,31.8,0.])['position_enu_m']==pytest.approx([0.,0.,0.])


def test_explicit_enu_requires_matching_origin_and_does_not_replace_missing_z():
    row={'x_m':1.,'y_m':2.,'z_m':3.,'coordinate_frame':'ENU','coordinate_evidence':'unit transform',
         'coordinate_origin_lon_lat_alt':[113.5,31.8,100.]}
    assert resolve_field_position(row,[113.5,31.8,100.])['position_enu_m']==[1.,2.,3.]
    assert resolve_field_position(row,[113.5,31.8,0.])['position_enu_m']==[1.,2.,None]
    assert resolve_field_position({**row,'z_m':None},[113.5,31.8,100.])['position_enu_m'][2] is None


@pytest.mark.parametrize('change',[
    {'layer_heights_m':[]},{'layer_heights_m':[20.,0.]},{'layer_heights_m':[True]},
    {'layer_heights_m':['0']},{'origin_height_datum':'MSL'}, {'origin_height_evidence':''},
    {'layer_heights_m':[201.]},{'layer_policy':'implicit_10m'}, {'region_height_m':10.},
])
def test_vertical_definition_rejects_implicit_or_inconsistent_height_contract(change):
    with pytest.raises(ValueError):validate_vertical_definition({**vertical_definition(),**change})


def test_spatial_cells_can_share_horizontal_index_at_different_heights_but_not_borrow_layers():
    options=spatial_options()
    options['evaluation_cells'][3].update(grid_i=0)
    validate_vertical_definition(options['vertical_definition'])
    validate_spatial_cells(options,np.array([100,100]))
    wrong=copy.deepcopy(options);wrong['evaluation_cells'][3]['z_m']=10.
    with pytest.raises(ValueError,match='高度'):
        validate_spatial_cells(wrong,np.array([100,100]))
    wrong=copy.deepcopy(options);wrong['evaluation_cells'][3]['z_m']=0.
    with pytest.raises(ValueError,match='重复'):
        validate_spatial_cells(wrong,np.array([100,100]))
    point=copy.deepcopy(options);point['evaluation_cells'][0].update(value_method='specified_point',x_m=10.,y_m=5.)
    with pytest.raises(ValueError,match='网格内'):
        validate_spatial_cells(point,np.array([100,100]))


def test_layer_plan_and_observation_selection_use_actual_up_coordinate_not_agl():
    records=[{'observation_id':str(index),'source_file_id':'algebra','station_id':str(index),
        'time_ns':'0','frequency_hz':800e6,'bandwidth_hz':25000.,'height_m':1.5,'height_datum':'AGL',
        'polarization':'vertical','detector':'RMS','calibration_basis':'provided_calibration',
        'position_m':[float(index),0.],'position_enu_m':[float(index),0.,height],'field_dbv_per_m':-40.}
        for index,height in enumerate((0.,20.))]
    options={**spatial_options(),'field_time_mode':'observed','time_tolerance_s':.5,'height_tolerance_m':.1}
    plans=slice_plans(records,options)
    assert len(plans)==2 and {row[3]['layer_z_m'] for row in plans}=={0.,20.}
    for _,time_ns,frequency,configuration in plans:
        prepared,_,_=prepare_measurement_points(records,time_ns,frequency,configuration)
        used=[row for group in prepared.values() for row in group]
        assert len(used)==1 and used[0]['position_enu_m'][2]==configuration['layer_z_m']


def test_fixed_fifty_points_keep_each_height_and_missing_layer_in_denominator(tmp_path):
    options=spatial_options('official')
    slices=[]
    for minute in range(10):
        for height,value in ((0.,7.),(20.,-11.)):
            reference=store_array(tmp_path,'grid-'+str(minute)+'-'+str(height),np.full((100,100),value))
            slices.append({'time_ns':str(minute*60*SECOND),'frequency_hz':800e6,'layer_z_m':height,
                'height_reference':'ENU_UP','height_m':height,'height_datum':'ENU_UP','x_min_m':0.,'y_min_m':0.,
                'grid_size_m':10,'shape':[100,100],'polarization':'vertical','detector':'RMS','bandwidth_hz':25000.,
                'calibration_basis':'provided_calibration','array_references':{'values':reference}})
    result={'slices':slices,'origin_lon_lat_alt':options['origin_lon_lat_alt']}
    submission=spatial_field_submission(result,options,tmp_path)
    assert len(submission['records'])==50 and submission['missing_count']==0
    reference={'task_kind':'field','reference_source_description':'independent layer constants, unit contract only',
        'origin_lon_lat_alt':options['origin_lon_lat_alt'],'grid_definition':submission['grid_definition'],
        'records':[{**{key:value for key,value in row.items() if key not in ('value_dbv_per_m','missing_reason')},
            'reference_value_dbv_per_m':7. if row['z_m']==0 else -11.} for row in submission['records']]}
    validate_field_reference(submission,reference)
    from emr.calculation.storage import load_array
    loader=lambda item:load_array(item['array_references']['values'],tmp_path)
    scored=field_score(slices,reference,loader)
    assert scored['official_score']==pytest.approx(10.)
    remaining=[row for row in slices if not (row['layer_z_m']==20. and int(row['time_ns'])==540*SECOND)]
    scored=field_score(remaining,reference,loader)
    assert scored['missing_count']==2 and scored['reference_count']==50
    assert scored['credit_sum']==pytest.approx(9.6)
    engineering=copy.deepcopy(reference);engineering['grid_definition']['vertical_definition']['definition_basis']='engineering_declared'
    assert field_score(slices,engineering,loader)['official_score'] is None
    shifted=copy.deepcopy(reference);shifted['records'][0]['z_m']=20.
    with pytest.raises(ValueError,match='50'):
        validate_field_reference(submission,shifted)


def test_specified_point_is_frozen_and_uses_hand_idw_instead_of_grid_center():
    options={**spatial_options(),'layer_z_m':0.,'height_m':0.,'height_datum':'ENU_UP','support_radius_m':100.}
    options['evaluation_cells'][0].update(value_method='specified_point',x_m=1.,y_m=1.)
    compatible={position:[{'observation_id':str(index)}] for index,position in enumerate(((0.,0.),(4.,0.),(0.,4.)))}
    samples=calculate_evaluation_samples(compatible,np.array([10.,20.,40.]),options)
    assert samples[0]['value_dbv_per_m']==pytest.approx(110/7)
    from emr.calculation.field_evaluation import field_prediction
    item={'evaluation_samples':samples}
    def forbid_grid_read(_):
        raise AssertionError('指定点不应改读格心数组')
    actual={**options['evaluation_cells'][0]}
    assert field_prediction(item,actual,forbid_grid_read)[0]==pytest.approx(110/7)
    assert field_prediction(item,{**actual,'x_m':2.},forbid_grid_read)[0] is None


@pytest.mark.skipif(not RAW_ROOT.exists(),reason='需要真实G盘Loc，不生成观测代替')
def test_real_loc_height_preview_and_spatial_run_do_not_promote_raw_zero_to_surveyed_height(tmp_path):
    import csv,io,zipfile
    location=next((RAW_ROOT/'数据源4').glob('**/10000000026/20260827.LocDetailData')).relative_to(RAW_ROOT).as_posix()
    app=create_app(tmp_path)
    with TestClient(app) as client:
        imported=client.post('/api/compute/imports',json={'task_kind':'field','name':'真实高度缺口核查',
            'mode':'paths','relative_paths':[location]}).json()
        preview=client.get('/api/compute/imports/'+imported['session_id']+'/height-preview')
        assert preview.status_code==200,preview.text
        assert preview.json()['origin_candidate'][2] is None
        assert all(row['raw_altitude_m']==0 and row['antenna_altitude_ellipsoid_m'] is None for row in preview.json()['records'])
        start=client.get('/api/compute/imports/'+imported['session_id']+'/suggested-start').json()['start_ns']
        options={**spatial_options(),'start_ns':start};options.pop('end_ns')
        response=client.post('/api/compute/runs',json={'session_id':imported['session_id'],'task_kind':'field','options':options})
        assert response.status_code==202,response.text
        identifier=response.json()['id'];execute(app.state.store,app.state.store.claim())
        result=app.state.store.result(identifier)
        assert result['height_readiness']['unresolved_receiver_position_count']==90
        assert result['readiness']['accepted_field_count']==0
        assert result['competition_submission']['missing_count']==50
        assert {row['z_m'] for row in result['competition_submission']['records']}=={0.,20.}
        assert all(row['position_enu_m'][2] is None for row in result['raw_received_measurements'])
        exported=client.post('/api/compute/exports',json={'run_id':identifier}).json()
        execute(app.state.store,app.state.store.claim())
        with zipfile.ZipFile(Path(app.state.store.run(exported['id'])['result_path'])/'result.zip') as archive:
            rows=list(csv.DictReader(io.StringIO(archive.read('submission/field_50_points.csv').decode('utf-8-sig'))))
            assert len(rows)==50 and {row['z_m'] for row in rows}=={'0.0','20.0'}
            assert all(row['value_dbv_per_m']=='' for row in rows)
