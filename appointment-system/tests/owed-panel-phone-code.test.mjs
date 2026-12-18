// Owed by the format 3 panel session (tests-owed.md B3): the phone code's operation-id lifecycle in
// browser/booking/format-3-phone-code.mjs — kept only across outcomes that may hide work, ended by any definite answer —
// and code_expired without a request while no challenge exists (docs/format-3-browser.md, "The phone code").
// Run from the release folder: node --test tests/owed-panel-phone-code.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createPhoneCode,Format3Error} from '../browser/booking/format-3-phone-code.mjs';
import {createEngine,json,refusal,failure,SERVER_NOW} from './owed-panel-fixture.mjs';

const NUMBER='+919800000456',OTHER='+919800000789';
const START={phone:NUMBER,language:'en',turnstile_token:null};
const CHALLENGE_2='7f2e3d4c-5b6a-4079-9887-766554433221';
const sentAnswer=(challenge='6f1e2d3c-4b5a-4968-8776-655443322110')=>json(200,{code:'code_sent',challenge,
 expires_at:'2030-03-04T03:10:00+00:00',resend_at:'2030-03-04T03:01:00+00:00',sends_left:1,tries_left:5});
// Outcomes that may hide work the engine did: the next press of the same step repeats the same operation.
const UNKNOWN={
 'no answer':()=>'network',
 temporarily_unavailable:()=>refusal(503,'temporarily_unavailable'),
 request_pending:()=>refusal(503,'request_pending'),
 page_unavailable:()=>refusal(404,'page_unavailable'),
 invalid_response:()=>json(200,{code:'code_sent'}),
};
// Definite answers (docs/format-3-browser.md, "Every refusal …"): the next press is a new operation.
const DEFINITE={
 code_wait:()=>refusal(429,'code_wait',{headers:{'retry-after':'20'}}),code_sends_used:()=>refusal(429,'code_sends_used'),
 code_tries_used:()=>refusal(429,'code_tries_used'),code_limit_reached:()=>refusal(429,'code_limit_reached'),
 code_expired:()=>refusal(410,'code_expired'),context_expired:()=>refusal(403,'context_expired'),
 request_conflict:()=>refusal(409,'request_conflict'),invalid_request:()=>refusal(422,'invalid_request'),
 code_unavailable:()=>refusal(503,'code_unavailable'),turnstile_required:()=>refusal(409,'turnstile_required'),
 turnstile_unavailable:()=>refusal(503,'turnstile_unavailable'),please_wait:()=>refusal(429,'please_wait'),
 access_unavailable:()=>refusal(403,'access_unavailable'),booking_disabled:()=>refusal(404,'booking_disabled'),
};
const operations=(engine,step)=>engine.sent('/api/phone-code/'+step).map(request=>request.body.operation_id);
const uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;

test('B3 the requests: start, resend and check bodies, the token key only when given, and fresh operation ids',async()=>{
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 const sent=await code.start(START);
 const start=engine.sent('/api/phone-code/start')[0];
 assert.equal(start.method,'POST');
 assert.deepEqual(Object.keys(start.body).sort(),['language','operation_id','phone']);
 assert.match(start.body.operation_id,uuid);
 await code.start({...START,turnstile_token:'synthetic.turnstile-token'});
 assert.equal(engine.sent('/api/phone-code/start')[1].body.turnstile_token,'synthetic.turnstile-token');
 engine.next('/api/phone-code/resend',sentAnswer(CHALLENGE_2));
 await code.resend();
 const resend=engine.sent('/api/phone-code/resend')[0];
 assert.deepEqual(Object.keys(resend.body).sort(),['challenge','operation_id']);assert.equal(resend.body.challenge,sent.challenge);
 const verified=await code.check('123456');
 const check=engine.sent('/api/phone-code/check')[0];
 assert.deepEqual(check.body,{operation_id:check.body.operation_id,challenge:CHALLENGE_2,code:'123456'},'the resend\'s challenge is kept');
 assert.equal(verified.grant,'5'.repeat(64));
 const ids=[...operations(engine,'start'),...operations(engine,'resend'),...operations(engine,'check')];
 assert.equal(new Set(ids).size,ids.length,'each step and each answered press has its own operation');
});

test('B3 a start whose outcome is unknown is repeated with the same operation id, until a definite answer ends it',async()=>{
 for(const [name,give] of Object.entries(UNKNOWN)){
  const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
  engine.next('/api/phone-code/start',give());
  await failure(code.start(START));
  // The token is not part of the step: a retry carries its new token with the same operation.
  await code.start({...START,turnstile_token:'synthetic.turnstile-token'});
  await code.start(START);
  const ids=operations(engine,'start');
  assert.equal(ids[1],ids[0],name+': the retry repeats the operation');
  assert.notEqual(ids[2],ids[0],name+': the answered start ended it');
 }
 for(const [name,give] of Object.entries(DEFINITE)){
  const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
  engine.next('/api/phone-code/start',give());
  const error=await failure(code.start(START));
  assert.ok(error instanceof Format3Error && error.code===name,name);
  await code.start(START);
  const ids=operations(engine,'start');
  assert.notEqual(ids[1],ids[0],name+': a definite answer ends the operation');
 }
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 engine.next('/api/phone-code/start',refusal(429,'code_wait',{headers:{'retry-after':'20'}}));
 const wait=await failure(code.start(START));
 assert.equal(wait.retryAfter,20);assert.equal(wait.status,429);
});

test('B3 a changed number or language is a new operation, and a cancelled start is kept like a lost one',async()=>{
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 engine.next('/api/phone-code/start','network','network');
 await failure(code.start(START));
 await failure(code.start({...START,phone:OTHER}));
 await code.start(START);
 const ids=operations(engine,'start');
 assert.notEqual(ids[1],ids[0],'another number');
 assert.notEqual(ids[2],ids[0],'the kept operation went with the last press of the step');
 const second=createEngine();const again=createPhoneCode({fetcher:second.fetcher});
 second.next('/api/phone-code/start','network');
 await failure(again.start(START));
 await again.start({...START,language:'hi'});
 assert.notEqual(operations(second,'start')[1],operations(second,'start')[0],'another language');
 const third=createEngine();const cancelled=createPhoneCode({fetcher:third.fetcher});
 const controller=new AbortController();
 third.next('/api/phone-code/start',()=>{queueMicrotask(()=>controller.abort());return 'hang';});
 assert.equal((await failure(cancelled.start(START,controller.signal))).code,'request_cancelled');
 await cancelled.start(START);
 assert.equal(operations(third,'start')[1],operations(third,'start')[0],'request_cancelled may hide work: repeated');
});

test('B3 resend and check keep their own operations across a lost answer; other digits and code_wrong end them',async()=>{
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 await code.start(START);
 engine.next('/api/phone-code/resend','network');
 await failure(code.resend());
 await code.resend();
 const resends=operations(engine,'resend');
 assert.equal(resends[1],resends[0],'a lost resend of the same challenge repeats');
 engine.next('/api/phone-code/check',refusal(503,'temporarily_unavailable'));
 await failure(code.check('111111'));
 engine.next('/api/phone-code/check',refusal(503,'request_pending'));
 await failure(code.check('111111'));
 engine.next('/api/phone-code/check',refusal(422,'code_wrong',{tries_left:3}));
 const wrong=await failure(code.check('111111'));
 assert.equal(wrong.code,'code_wrong');assert.equal(wrong.triesLeft,3);
 engine.next('/api/phone-code/check','network');
 await failure(code.check('111111'));
 assert.equal((await code.check('222222')).code,'verified');
 const checks=operations(engine,'check');
 assert.equal(checks[1],checks[0],'the same digits after a lost answer repeat');
 assert.equal(checks[2],checks[0],'and again, until an answer');
 assert.notEqual(checks[3],checks[0],'code_wrong ended it: the same digits again are a new press');
 assert.notEqual(checks[4],checks[3],'other digits are always a new operation');
 engine.next('/api/phone-code/check',refusal(422,'code_wrong',{tries_left:9}));
 assert.equal((await failure(code.check('333333'))).triesLeft,null,'tries_left out of range is not attached');
 engine.next('/api/phone-code/check',json(422,{code:'code_wrong',tries_left:2,pad:'x'.repeat(9000)}));
 assert.equal((await failure(code.check('444444'))).triesLeft,null,'facts are read only from a body of at most 8 KB');
});

test('B3 code_expired without a request while no challenge exists, and reset() forgets the challenge and every kept operation',async()=>{
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 for(const call of [()=>code.resend(),()=>code.check('123456')]){
  const error=await failure(call());
  assert.ok(error instanceof Format3Error && error.code==='code_expired' && error.status===0);
 }
 engine.next('/api/phone-code/start',refusal(429,'code_limit_reached'));
 await failure(code.start(START));
 assert.equal((await failure(code.resend())).code,'code_expired','a refused start leaves no challenge');
 assert.equal(engine.requests.length,1);
 engine.next('/api/phone-code/start','network');
 await failure(code.start(START));
 assert.equal((await failure(code.check('123456'))).code,'code_expired','a lost start leaves no challenge');
 code.reset();
 await code.start(START);
 const ids=operations(engine,'start');
 assert.notEqual(ids[2],ids[1],'reset() forgot the kept operation');
 code.reset();
 const before=engine.requests.length;
 assert.equal((await failure(code.resend())).code,'code_expired');
 assert.equal((await failure(code.check('123456'))).code,'code_expired');
 assert.equal(engine.requests.length,before,'nothing was sent after reset()');
});

test('B3 a reset() while a start is in flight keeps the step forgotten when its answer arrives',async()=>{
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 let release;const held=new Promise(resolve=>{release=resolve;});
 engine.next('/api/phone-code/start',async()=>{await held;return sentAnswer();});
 const pending=code.start(START);
 await new Promise(resolve=>setImmediate(resolve));
 code.reset();release();
 assert.equal((await pending).code,'code_sent');
 assert.equal((await failure(code.resend())).code,'code_expired','the challenge that arrived after reset() is not kept');
 let drop;const dropped=new Promise(resolve=>{drop=resolve;});
 engine.next('/api/phone-code/start',async()=>{await dropped;return 'network';});
 const lost=failure(code.start(START));
 await new Promise(resolve=>setImmediate(resolve));
 code.reset();drop();
 assert.equal((await lost).code,'temporarily_unavailable');
 await code.start(START);
 const ids=operations(engine,'start');
 assert.notEqual(ids[2],ids[1],'a lost start answered after reset() is not repeated');
});

// Chunk 04 (B1, RD-95, request W-1): a Hinglish page asks its code in `hi-Latn`; any other spelling is refused before a request.
test('a Hinglish page starts its code in hi-Latn',async()=>{
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 engine.next('/api/phone-code/start',sentAnswer());
 await code.start({...START,language:'hi-Latn'});
 assert.equal(engine.sent('/api/phone-code/start')[0].body.language,'hi-Latn');
 const error=await failure(code.start({...START,language:'hi-latn'}));
 assert.deepEqual([error.code,error.fields],['invalid_request',['language']]);
 assert.equal(engine.sent('/api/phone-code/start').length,1);
});
