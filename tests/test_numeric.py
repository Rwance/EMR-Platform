import numpy as np
import pytest
from emr.algorithms.occupancy import interval_stats,integrate,channel_width,channel_bounds,welch_iq
from emr.algorithms.field import restricted_idw
from emr.algorithms.trajectory import solve_aoa,transition,track_fixes
from emr.coordinates import wrap,field_db,lla_to_enu,enu_to_lla
from emr.common import to_ns,iso,DEFAULT_ALGORITHM,write_json
from emr.evaluation import trajectory_point_score,interpolate_segment

def test_hand_time_example():
    segments=[{'a':a*10**9,'b':b*10**9,'state':s} for a,b,s in [(0,60,'OCCUPIED'),(60,120,'IDLE'),(180,300,'OCCUPIED'),(360,480,'IDLE')]]
    r=interval_stats(segments,0,600*10**9);assert r['valid_s']==360;assert r['occupied_s']==180;assert r['occ_ratio']==.5;assert r['coverage_ratio']==.6
def test_hand_four_bins():
    mask=np.array([[1,1,0,0],[1,0,0,0],[1,1,1,0],[0,0,0,0]])
    assert np.allclose(mask.mean(1),[.5,.25,.75,0])
@pytest.mark.parametrize('level,state',[(3,'IDLE'),(3.001,'OCCUPIED'),(2.999,'IDLE')])
def test_strict_threshold(level,state):assert integrate([level],[0],[0,1],0,1)['state']==state
def test_linear_overlap_integration():
    r=integrate([0,10],[0,0],[0,10,30],5,20)
    assert np.isclose(r['signal_db'],10*np.log10(5+100));assert r['covered_hz']==15
def test_incomplete_frequency():assert integrate([10],[0],[0,10],0,20)['state']=='INVALID'
def test_empty_denominator():assert interval_stats([],0,60*10**9)['occ_ratio'] is None

def test_explicit_unobserved_is_not_invalid():
    r=interval_stats([{'a':0,'b':10**9,'state':'UNOBSERVED'}],0,10**9)
    assert r['invalid_s']==0 and r['valid_s']==0 and r['cells'][0]['state']=='UNOBSERVED'

def test_asynchronous_stations_union():
    ss=[{'a':0,'b':10*10**9,'state':'OCCUPIED','station_id':'A'},{'a':5*10**9,'b':15*10**9,'state':'IDLE','station_id':'B'}]
    r=interval_stats(ss,0,20*10**9);assert r['occupied_s']==10 and r['valid_s']==15
    assert r['cells'][1]['stations']==['A','B']
def test_duplicate_overlap_and_missing():
    ss=[{'a':0,'b':10*10**9,'state':'OCCUPIED'}]*2+[{'a':5*10**9,'b':15*10**9,'state':'IDLE'}]
    r=interval_stats(ss,0,20*10**9);assert r['valid_s']==15;assert r['occupied_s']==10;assert any(x['conflict'] for x in r['cells']);assert r['cells'][-1]['state']=='UNOBSERVED'
@pytest.mark.parametrize('f,w',[(3e6,3000),(29.999e6,3000),(30e6,25000),(2.999e9,25000),(3e9,1e6)])
def test_channel_mapping(f,w):assert channel_width(f)==w
def test_undefined_band():
    with pytest.raises(ValueError):channel_width(2e6)
@pytest.mark.parametrize('field,expected',[(1,0),(.001,-60)])
def test_field_conversion(field,expected):assert np.isclose(field_db(field,'V/m'),expected)
def test_calibration_chain():
    with pytest.raises(ValueError):field_db(-50,'dBm')
    c={'impedance_ohm':50,'af_dbpm':20,'loss_db':2,'gain_db':10};assert np.isclose(field_db(-50,'dBm',c),-51.0102999566)
def test_enu_roundtrip():
    xyz=np.array([123.456,654.321,10.]);lla=enu_to_lla(*xyz);assert np.linalg.norm(lla_to_enu(*lla)-xyz)<1e-5
def test_nanosecond_roundtrip():
    s='2026-10-27T00:00:00.123456789Z';assert iso(to_ns(s))==s;assert to_ns(str(to_ns(s)))==to_ns(s)
def test_grid_idw_analytic_and_hull():
    pts=[[0,0],[10,0],[0,10],[10,10]];values=[0,2,4,6]
    v,c,d,u,r=restricted_idw(pts,values,[[5,5],[20,20]],100)
    assert np.isclose(v[0],3);assert np.isnan(v[1]);assert r[1]==3
def test_idw_collinear_and_exact_branch():
    v,_,_,_,reason=restricted_idw([[0,0],[1,0]],[5,6],[[0,0],[.5,0]],10)
    assert v[0]==5 and reason[0]==0;assert np.isnan(v[1])
def test_idw_radius():
    v,*_=restricted_idw([[0,0],[10,0],[0,10]],[1,2,3],[[2,2]],1);assert np.isnan(v[0])
def test_bearing_analytic():
    r=solve_aoa([[0,0],[1000,0]],[45,315],[1,1]);assert r['valid'];assert np.allclose(r['position'],[500,500],atol=1e-6);assert r['covariance'] is not None
def test_single_station():assert solve_aoa([[0,0]],[45])['reason']=='single_station_direction_only'
def test_parallel_station():assert not solve_aoa([[0,0],[1,0]],[45,45])['valid']

def test_noise_can_make_parallel_angles_appear_crossing():
    r=solve_aoa([[20,20],[21,20]],[44.8,45.7],[.7,.7])
    assert not r['valid']
def test_outside_not_clipped():
    p=np.array([1500,1500]);stations=np.array([[0,0],[1000,0],[0,1000]]);angles=np.degrees(np.arctan2(p[0]-stations[:,0],p[1]-stations[:,1]));r=solve_aoa(stations,angles)
    assert not r['valid'];assert r['reason']=='unconstrained_intersection_outside'
def test_no_covariance_without_calibration():assert solve_aoa([[0,0],[1000,0]],[45,315])['covariance'] is None
def test_wrap():assert np.isclose(wrap(np.radians(359)-np.radians(1)),np.radians(-2))
def test_variable_dt():
    F1,Q1=transition(1);F2,Q2=transition(2);assert F2[0,2]==2;assert Q2[0,0]==16*Q1[0,0]

def test_unvalidated_R_does_not_invent_filtered_covariance():
    fixes=[{'id':str(t),'time_ns':t*10**9,'position':[100+t,100],'band_id':'B1','covariance':None} for t in [0,10]]
    r=track_fixes(fixes,DEFAULT_ALGORITHM);assert all(p['point_kind']=='observed_fix' and p.get('covariance') is None for p in r['points'])
def test_long_gap_keeps_segments():
    f=[{'id':str(t),'time_ns':int(t*1e9),'position':[100+t,100],'band_id':'B1','covariance':None,'ambiguous':False} for t in [0,10,100]]
    r=track_fixes(f,DEFAULT_ALGORITHM);assert len(r['segments'])==2;assert r['segments'][0]['end_reason']=='long_gap';assert all(p['source_id'] is None for p in r['points'])
@pytest.mark.parametrize('d,score',[(0,1),(100,1),(150,.5),(200,0),(None,0)])
def test_scoring_boundaries(d,score):assert trajectory_point_score(d)==score
def test_no_cross_gap_interpolation():
    pp=[{'point_kind':'filtered','time_ns':0,'position':[0,0]},{'point_kind':'filtered','time_ns':100*10**9,'position':[100,0]}]
    assert interpolate_segment(pp,50*10**9,20) is None
