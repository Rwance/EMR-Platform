import {test} from 'node:test';
import assert from 'node:assert/strict';
import {closedSetDecision,top1Evaluation} from '../identityResults.ts';
import {identityResults,identityJSON,identityCSV} from '../identityResults.ts';
import frozen from '../frozenIdentityEvaluation.json' with {type:'json'};
const event={dataset_id:'real',experiment_version:'e2e',event_id:'one',event_key:'one',iq_file:'actual.iq',measured_center_frequency_hz:3300e6};
test('valid known and unknown-outside-library events always take saved top1 even at tiny score',()=>{
 const c=[{rank:1,station_id:'A02',score:1e-12},{rank:2,station_id:'A01'}];
 for(const truth of ['A02','B09']){const r=closedSetDecision({...event,truth,identity_status:'rejected_unknown',accepted:false},c);assert.equal(r.predicted_top1_identity,'A02');assert.equal(r.prediction_status,'predicted_unverified');assert.equal(r.predicted_top1_identity===truth,truth==='A02');}
});
test('data failures remain unavailable; classification unknown does not invalidate detection',()=>{
 assert.equal(closedSetDecision(event,[]).prediction_status,'unavailable');
 assert.equal(closedSetDecision({...event,event_is_valid:false},[{rank:1,station_id:'A'}]).prediction_status,'unavailable');
 assert.equal(closedSetDecision({...event,iq_file:''},[{rank:1,station_id:'A'}]).prediction_status,'unavailable');
 assert.equal(closedSetDecision(event,[{rank:1,station_id:'unknown'}]).prediction_status,'unavailable');
 assert.equal(closedSetDecision({...event,modulation:'unknown'},[{rank:1,station_id:'A'}]).predicted_top1_identity,'A');
});
test('tied ranks deterministic; tied scores preserve preexisting rank and are recorded',()=>{
 const c=[{event_id:'one',rank:2,station_key:'20260828:356',ranking_score:.32},{event_id:'one',rank:1,station_key:'20260828:293',ranking_score:.32}];
 const r=identityResults([event],c)[0];assert.equal(r.predicted_top1_identity,'20260828:293');assert.equal(r.tied_top1,true);assert.equal(r.top2_candidate,'20260828:356');
 assert.equal(closedSetDecision(event,[{rank:1,station_id:'B'},{rank:1,station_id:'A'}]).predicted_top1_identity,'A');
});
test('evaluation is bound to exact explicit version, not every IQ event',()=>{
 assert.equal(top1Evaluation(frozen,'e2e'),null);assert.equal(top1Evaluation(frozen,''),null);assert.equal(top1Evaluation(frozen,frozen.experiment_version).correct,328);
 assert.equal(top1Evaluation({...frozen,top1:{...frozen.top1,value:1}},frozen.experiment_version),null);
});
test('internal JSON and CSV export actual closed decision and traceability, never event accuracy',()=>{
 const rows=identityResults([event],[{event_id:'one',rank:1,station_key:'293',match_score:.001,source_file:'ref.csv'}]);
 const json=JSON.parse(identityJSON(rows));assert.equal(json.purpose,'内部闭集识别结果');assert.equal(json.events[0].predicted_top1_identity,'293');assert.ok(identityCSV(rows).includes('"recognition_mode"'));assert.ok(!identityCSV(rows).includes('91.11'));
});
