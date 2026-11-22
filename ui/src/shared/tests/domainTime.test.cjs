const test=require('node:test');
const assert=require('node:assert/strict');
const {preciseTime,filterNanoseconds,relativeSeconds}=require('../../../../.cache/ui_shared_contracts/lib/domainTime.js');

test('UTC formatting preserves all nine source fractional digits',()=>{
 assert.equal(preciseTime('1787899993422993664','UTC'),'2026-08-28 06:53:13.422993664 UTC');
});
test('Beijing display changes only calendar offset, not nanoseconds',()=>{
 assert.equal(preciseTime('1787899993422993664','Beijing'),'2026-08-28 14:53:13.422993664 北京时间');
});
test('microsecond source is not rounded down to milliseconds',()=>{
 assert.equal(preciseTime('2026-08-28T06:53:13.422993Z','UTC'),'2026-08-28 06:53:13.422993 UTC');
});
test('negative epochs retain correct fractional second',()=>{
 assert.equal(preciseTime('-1','UTC'),'1969-12-31 23:59:59.999999999 UTC');
});
test('UTC filter and decimal nanosecond filter round trip exactly',()=>{
 const expected=1787899993422993664n;
 assert.equal(filterNanoseconds('2026-08-28T06:53:13.422993664Z'),expected);
 assert.equal(filterNanoseconds(expected.toString()),expected);
 assert.equal(filterNanoseconds('2026-08-28 14:53:13'),null);
});
test('relative plot coordinates use differences before floating conversion',()=>{
 assert.equal(relativeSeconds('1787899993422993665','1787899993422993664'),1e-9);
 assert.equal(preciseTime(null),'—');
});
