import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {identityResults,presentationDetails,identityCSV} from '../identityResults.ts';
import {algorithmDescriptions,algorithmFor} from '../algorithmDescriptions.ts';
const event={measured_center_frequency_hz:3300e6,event_key:'backend-key',source_event_key:'e2e::one',event_id:'one',iq_file:'F:\\actual.iq',experiment_version:'e2e',identity_state:'candidate_unverified'};
test('frozen Top-1 retains its source cohort, never current IQ accuracy',()=>{
 const value=JSON.parse(readFileSync(new URL('../frozenIdentityEvaluation.json',import.meta.url),'utf8'));
 assert.equal(value.method,'evidence_v3__beta');assert.equal(value.data_category,'synthetic_controlled');
 assert.equal(value.top1.display,'91.11%');assert.equal(value.top1.correct,328);assert.equal(value.top1.total,360);
 assert.equal(value.accepted.display,'70.06%');assert.equal(value.accepted.correct,117);assert.equal(value.accepted.total,167);
 assert.equal(value.real_identity_accuracy,'not_evaluable');assert.match(value.source_sha256,/^[a-f\d]{64}$/);
});
test('candidate order/IDs/files/sources survive without auxiliary metrics',()=>{
 const input=[3,1,2].map(rank=>({event_id:'one',iq_file:'F:/actual.iq',rank,station_key:'date:'+rank,match_score:.3,evidence_score:12.5,source_file:'ranking.csv'}));
 const row=identityResults([event],input)[0];assert.deepEqual(row.candidates.map(c=>c.station_id),['date:1','date:2','date:3']);
 assert.equal(row.iq_file,event.iq_file);assert.equal(row.candidates[0].candidate_source,'ranking.csv');
 assert.doesNotMatch(JSON.stringify(row),/match_score|confidence_probability|evidence_score|candidate_margin/);
});
test('legacy candidate fallback requires event AND IQ file; synthetic data never overlays real',()=>{
 const pack={data_domain:'real_iq',algorithm_version:'previous',source_file:'old.json',predictions:[{...event,top1_station_id:'293',top2_station_id:'356',top3_station_ids:['293','356','46']}]};
 assert.equal(identityResults([event],[],[pack])[0].top3_station_id,'46');
 assert.equal(identityResults([{...event,iq_file:'F:/other.iq'}],[],[pack])[0].top1_station_id,null);
 assert.equal(identityResults([event],[],[{...pack,data_domain:'synthetic_controlled'}])[0].top1_station_id,null);
});
test('recursive detail projection hides old metrics even in serialized nested JSON',()=>{
 const raw={event_id:'one',modulation:'unknown',raw:JSON.stringify({iq_file:'actual.iq',match_confidence_probability:.8,Brier:.2,ECE:.1,evidence_score:12}),candidate_margin:0,modulation_confidence:.4};
 const clean=presentationDetails(raw);assert.equal(clean.modulation,'unknown');assert.equal(clean.raw.iq_file,'actual.iq');
 assert.doesNotMatch(JSON.stringify(clean),/confidence|Brier|ECE|evidence_score|candidate_margin/);assert.equal(raw.candidate_margin,0);
});
test('candidate CSV retains top3 and traceability, escapes fields, omits metric fields',()=>{
 const row=identityResults([{...event,event_id:'a,"b'}],[{event_id:'a,"b',rank:1,station_key:'293',source_file:'source.csv'}])[0];
 const csv=identityCSV([row]);assert.ok(csv.includes('"top3_station_id"'));assert.ok(csv.includes('"a,""b"'));assert.ok(csv.includes('source.csv'));
 assert.doesNotMatch(csv,/confidence_probability|evidence_score|candidate_margin/);
});
test('three algorithm routes distinguish actual RF measurement and real SQL route',()=>{
 assert.match(algorithmDescriptions.signal.name,/XCiT.*随机森林/);assert.match(algorithmDescriptions.parameters.role,/相位差.*谱质心/);
 assert.match(algorithmDescriptions.parameters.note,/不等于dBm/);assert.match(algorithmDescriptions.accuracy.name,/BPSK.*SQL/);
 const active=readFileSync(new URL('../components/IdentityAccuracy.vue',import.meta.url),'utf8');assert.doesNotMatch(active,/IdentityConfidence|ControlledExperiments|Brier|ECE|匹配置信度|证据充分度|候选区分度/);
 const workspace=readFileSync(new URL('../components/RecognitionWorkspace.vue',import.meta.url),'utf8');assert.ok(workspace.includes('<AlgorithmRoute :task="active"'));assert.doesNotMatch(workspace,/import (ConfidenceDetails|IdentityConfidence|FeatureLibrary)/);
 assert.match(algorithmFor('signal','survey').role,/未执行XCiT/);assert.match(algorithmFor('signal','station_stage6').role,/脉冲种子/);
 assert.match(algorithmFor('parameters','survey').role,/没有完整3dB/);
});
