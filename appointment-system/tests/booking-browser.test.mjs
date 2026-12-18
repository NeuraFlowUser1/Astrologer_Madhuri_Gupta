// The booking interface's own journeys (one provider, paid online, Google Meet). Since 073 the engine serves only settings
// format 3 (plan chunk 03 section 8.1), so the policy, the times and the checkout are scripted in its format 3 answers
// (lane VB; the version 1 journeys they replace are listed in the evidence's removed-tests.md). The receipts of bookings
// made under versions 1 and 2 before a website's move stay readable (RD-69): `oldReceipt` and `oldCheckout`.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingController} from '../browser/booking/controller.mjs';
import {createReceiptStore} from '../browser/booking/credentials.mjs';
import {RequestError} from '../browser/transport.mjs';
import {createBookingAPI,format3Policy,checkedPolicy,checkedAvailability,checkedReceipt,checkedCheckout,rejectedWithoutBooking3} from '../browser/booking/protocol.mjs';
import {installation_id,epoch,now,answer,read,day,receipt,launch,paid,engine} from './booking-browser-format-3-fixture.mjs';
import {policy as oldPolicy,receipt as oldReceipt,checkout as oldCheckout} from './booking-browser-fixture.mjs';
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};

const asked=(path,date='2026-10-03')=>{const url=new URL(path,'https://fixture.invalid');
 return {service_id:url.searchParams.get('service_id')||'consultation',day:url.searchParams.get('day')||date,questions:Number(url.searchParams.get('questions')||1)};};

async function fixture({otp=false,initialReceipt=null,overrides={},initialEnabled=true}={}){
 const values=new Map(),storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
 const receipts=createReceiptStore({installation_id,environment:'test'}),policyAnswer=answer(),body=read();
 policyAnswer.booking_verification.email=otp;policyAnswer.required_contacts=otp?['email','phone']:['phone'];
 // The policy as createBookingAPI hands it to the controller: the answer and the read it carries, folded.
 const p=()=>format3Policy(policyAnswer,structuredClone(body));
 if(initialReceipt)receipts.prepareReceipt(storage,p());
 let product={enabled:initialEnabled,verified:true,checking:false,retained_on_epoch:initialEnabled?epoch:null,foreground_revision:0,activation_epoch:epoch},notifyProduct,poll,callbacks,opened=0,closed=0,clock=now;
 const calls=[];
 const api=async(path,options={})=>{
  calls.push({path,...structuredClone({...options,signal:undefined})});
  if(overrides[path])return overrides[path](options);
  if(path==='/api/booking-policy')return p();
  if(path.startsWith('/api/availability'))return day(asked(path),{amount:body.providers[0].services[0].pricing.amount_paise});
  if(path==='/api/checkout-context')return {ready:true};
  if(path==='/api/checkout/status')return receipt(options.body.request_id);
  if(path==='/api/checkout' || path==='/api/checkout/resume')return launch(options.body.request_id);
  if(path==='/api/booking-verification/start' || path==='/api/booking-verification/resend')return {code:'ok',booking_verification_policy_hash:'b'.repeat(64),state:'awaiting_verification',
   challenge_id:'e8e4b70f-d390-41c9-9b47-b3c50aac25b1',generation:path.endsWith('resend')?2:1,expires_at:new Date(now+300000).toISOString()};
  if(path==='/api/booking-verification/verify')return {code:'ok',booking_verification_policy_hash:'b'.repeat(64),state:'verified',verification_grant:'bv1.current.'+'a'.repeat(43),expires_at:new Date(now+300000).toISOString()};
  throw Error('Unimplemented fixture path '+path);
 };
 const payment={load:async()=>{},open:(_checkout,c)=>{opened++;callbacks=c;return()=>{closed++;};},
  rememberAndSubmit:async(c,signed,order)=>{calls.push({path:'payment-reference',c,signed,order});return {receipt:paid(c.request_id)};}};
 const controller=createBookingController({api,receipts,storage:()=>storage,payment,clock:()=>clock,environment:'test',
  product:{getSnapshot:()=>product,subscribe:fn=>{notifyProduct=fn;return()=>{};}},interval:fn=>{poll=fn;return 1;},clearInterval:()=>{},documentObject:{visibilityState:'visible'}});
 controller.start();await tick();
 return {controller,calls,body,values,receipts,storage,payment,overrides,poll:()=>poll(),setClock:value=>{clock=value;},
  times:(changes={})=>day(asked(''),changes),
  opened:()=>opened,closed:()=>closed,callback:()=>callbacks,
  checking:()=>{product={...product,checking:true,verified:false,foreground_revision:product.foreground_revision+1};notifyProduct();},
  settled:()=>{product={...product,checking:false,verified:true};notifyProduct();},
  mode:(enabled,activation_epoch=epoch)=>{product={...product,enabled,verified:true,checking:false,retained_on_epoch:enabled?activation_epoch:null,activation_epoch};notifyProduct();},
  draft:()=>{controller.details('full_name','Test Customer');controller.details('email','Customer@example.net');
   controller.details('phone','9876543210');controller.edit('slot',controller.getSnapshot().slots[0]);controller.acknowledge(true);},
 };
}

test('both configured verification modes use the same request and receipt coordinator',async()=>{
 for(const otp of [false,true]){
  const f=await fixture({otp});f.draft();
  if(otp){await f.controller.checkout();assert.equal(f.opened(),0);assert.match(f.controller.getSnapshot().error,/verify your email/);
   await f.controller.startVerification();await f.controller.verifyCode('123456');f.controller.acknowledge(true);}
  await f.controller.checkout();assert.equal(f.opened(),1);
  const submitted=f.calls.find(c=>c.path==='/api/checkout');assert.equal(submitted.body.email,'Customer@example.net');assert.equal(submitted.body.phone,'+919876543210');
  assert.equal(!!submitted.body.verification_grant,otp);assert.equal(submitted.body.normalization_version,3);
  assert.equal([...f.values.values()].some(value=>value.includes('Customer') || value.includes('9876543210')),false);
  await f.callback().onSuccess({razorpay_order_id:'order_fixture',razorpay_payment_id:'pay_fixture',razorpay_signature:'a'.repeat(64)});
  assert.equal(f.controller.getSnapshot().receipt.appointment_state,'confirmed');f.controller.stop();
 }
});

test('lost checkout reply preserves its exact operation and freezes edits; explicit retry never starts a second attempt',async()=>{
 let count=0;const f=await fixture({overrides:{'/api/checkout':async({body})=>{if(count++===0)throw new RequestError();return launch(body.request_id);}}});
 f.draft();await f.controller.checkout();const first=f.calls.find(c=>c.path==='/api/checkout');
 assert.equal(f.controller.canRetryOriginal(),true);assert.ok(f.receipts.readReceipt(f.storage));
 f.controller.details('email','changed@example.net');f.controller.edit('day','2026-10-05');
 await f.controller.checkout();assert.equal(count,1);await f.controller.retryOriginal();assert.equal(count,2);
 const retried=f.calls.filter(c=>c.path==='/api/checkout')[1];assert.deepEqual(retried.body,first.body);assert.deepEqual(retried.credential,first.credential);
 assert.equal(f.controller.getSnapshot().details.email,'Customer@example.net');f.controller.stop();
});

// Converted for 073 from the version 1 list (`rejectedWithoutBooking`, removed with it): under format 3 a refusal given
// before the engine's repeat check (a conflict, an expired context, a malformed request) proves nothing was booked only
// while the request id never had an unknown outcome, so conflicts now retain the saved access exactly when it is uncertain.
test('known pre-commit rejection releases only the matching saved access; uncertainty and conflicts retain it',async()=>{
 for(const [code,status,clear] of [['time_unavailable',409,true],['payment_not_configured',503,true],['quote_changed',409,true],['promise_changed',409,true],
  ['upgrade_required',409,true],['request_conflict',409,true],['context_expired',403,true],['invalid_request',503,true],['request_pending',503,false],
  ['payment_unavailable',503,false]]){
  const f=await fixture({overrides:{'/api/checkout':async()=>{throw new RequestError(code,{status});}}});f.draft();await f.controller.checkout();
  assert.equal(f.receipts.readReceipt(f.storage)===null,clear,code);assert.equal(f.controller.getSnapshot().credential===null,clear,code);f.controller.stop();
 }
 for(const [code,status,clear] of [['request_conflict',409,false],['context_expired',403,false],['invalid_request',503,false],['time_unavailable',409,true]]){
  let round=0;const f=await fixture({overrides:{'/api/checkout':async()=>{if(round++===0)throw new RequestError();throw new RequestError(code,{status});}}});
  f.draft();await f.controller.checkout();await f.controller.retryOriginal();
  assert.equal(f.receipts.readReceipt(f.storage)===null,clear,code);assert.equal(f.controller.getSnapshot().credential===null,clear,code);f.controller.stop();
 }
 // A refused email proof is dropped with the attempt, so the next try asks for a fresh code.
 const f=await fixture({otp:true,overrides:{'/api/checkout':async()=>{throw new RequestError('verification_required',{status:409});}}});
 f.draft();await f.controller.startVerification();await f.controller.verifyCode('123456');f.controller.acknowledge(true);await f.controller.checkout();
 const s=f.controller.getSnapshot();assert.deepEqual([s.credential,s.verification,s.challenge],[null,null,null]);assert.match(s.error,/verify your email/);f.controller.stop();
});

test('reloaded saved access checks status without creating a context or a new booking',async()=>{
 const f=await fixture({initialReceipt:true});assert.equal(f.controller.getSnapshot().phase,'receipt');
 assert.equal(f.calls.filter(c=>c.path==='/api/checkout/status').length,1);
 assert.equal(f.calls.some(c=>['/api/checkout-context','/api/checkout'].includes(c.path)),false);f.controller.stop();
});

test('booking OFF prevents start, closes checkout and rejects a stale response after reactivation',async()=>{
 const pending=deferred(),f=await fixture({overrides:{'/api/checkout':()=>pending.promise}});f.draft();
 const attempt=f.controller.checkout();await tick();const saved=f.controller.getSnapshot().credential;
 f.mode(false);pending.resolve(launch(saved.request_id));await attempt;assert.equal(f.opened(),0);
 assert.ok(f.receipts.readReceipt(f.storage));await f.controller.resume();assert.equal(f.opened(),0);
 f.mode(true,'fc66d158-203d-4eb7-83b6-1ab8faf2a8a8');await tick();await f.controller.resume();assert.equal(f.opened(),1);
 f.mode(false);assert.equal(f.closed(),1);await f.controller.checkout();assert.equal(f.opened(),1);f.controller.stop();
});

test('changing email invalidates verification; lost code replies retry one operation; unrelated fields preserve proof',async()=>{
 let attempts=0;const f=await fixture({otp:true,overrides:{'/api/booking-verification/start':async()=>{
  if(attempts++===0)throw new RequestError();return {code:'ok',booking_verification_policy_hash:'b'.repeat(64),state:'awaiting_verification',challenge_id:'e8e4b70f-d390-41c9-9b47-b3c50aac25b1',generation:1,expires_at:new Date(now+300000).toISOString()};}}});
 f.draft();await f.controller.startVerification();await f.controller.startVerification();
 const calls=f.calls.filter(c=>c.path==='/api/booking-verification/start');assert.deepEqual(calls[0].body,calls[1].body);
 await f.controller.verifyCode('123456');assert.ok(f.controller.getSnapshot().verification);
 f.controller.details('notes','Additional details');assert.ok(f.controller.getSnapshot().verification);
 f.controller.details('email','different@example.net');assert.equal(f.controller.getSnapshot().verification,null);
 assert.equal(f.controller.getSnapshot().challenge,null);f.controller.stop();
});

test('server-time expiry prevents starting with an expired grant and policy quotations come from availability',async()=>{
 const f=await fixture({otp:true});f.body.providers[0].services[0].pricing={kind:'per_question',amount_paise:210000,maximum_questions:10};
 await f.controller.loadPolicy();f.controller.edit('questions',3);await tick();f.draft();
 assert.equal(f.controller.getSnapshot().quote.amount_paise,630000);await f.controller.startVerification();await f.controller.verifyCode('123456');
 f.controller.acknowledge(true);f.setClock(now+300001);await f.controller.checkout();assert.equal(f.opened(),0);
 assert.equal(f.calls.some(c=>c.path==='/api/checkout'),false);f.controller.stop();
});

test('a second click is ignored while the first operation is pending and browser polling is bounded',async()=>{
 const pending=deferred(),f=await fixture({overrides:{'/api/checkout':()=>pending.promise}});f.draft();
 const first=f.controller.checkout();await tick();await f.controller.checkout();assert.equal(f.calls.filter(c=>c.path==='/api/checkout').length,1);
 const id=f.controller.getSnapshot().credential.request_id;pending.resolve({receipt:receipt(id),checkout:null});await first;
 for(let n=0;n<40;n++){f.poll();await tick();}assert.equal(f.calls.filter(c=>c.path==='/api/checkout/status').length,24);f.controller.stop();
});

test('start-over rereads the saved booking and refuses a stale permission to discard it',async()=>{
 let checks=0;const f=await fixture({initialReceipt:true,overrides:{'/api/checkout/status':async({body})=>{
  checks++;return {...receipt(body.request_id),next_actions:checks===1?['choose_new_time']:['check_status']};}}});
 await f.controller.restart();assert.ok(f.controller.getSnapshot().credential);assert.ok(f.receipts.readReceipt(f.storage));f.controller.stop();
});

test('late signed payment evidence survives navigation, while the old controller cannot reopen or update the page',async()=>{
 const f=await fixture();f.draft();await f.controller.checkout();const callbacks=f.callback();f.controller.stop();
 const before=f.controller.getSnapshot();await callbacks.onSuccess({razorpay_order_id:'order_fixture',razorpay_payment_id:'pay_fixture',razorpay_signature:'a'.repeat(64)});
 assert.equal(f.calls.filter(c=>c.path==='payment-reference').length,1);assert.equal(f.controller.getSnapshot(),before);assert.equal(f.closed(),1);
});

test('stopping a pending operation and restarting the page does not leave its controls permanently busy',async()=>{
 const pending=deferred(),f=await fixture({otp:true,overrides:{'/api/booking-verification/start':()=>pending.promise}});f.draft();
 const old=f.controller.startVerification();await tick();assert.equal(f.controller.getSnapshot().busy,true);f.controller.stop();f.controller.start();await tick();
 assert.equal(f.controller.getSnapshot().busy,false);pending.reject(new RequestError());await old;assert.equal(f.controller.getSnapshot().busy,false);f.controller.stop();
});

test('unavailable payment script keeps the saved booking for recovery and does not clear access',async()=>{
 const f=await fixture();f.payment.load=async()=>{throw Error('script unavailable');};f.draft();await f.controller.checkout();
 assert.equal(f.opened(),0);assert.ok(f.receipts.readReceipt(f.storage));assert.equal(f.controller.getSnapshot().phase,'receipt');
 assert.match(f.controller.getSnapshot().error,/payment window could not load/);f.controller.stop();
});

test('protocol rejects wrong quote, time, receipt and payment-launch identities',()=>{
 const p=format3Policy(answer(),read()),id='b2ca6d62-5e1e-4e18-ae5e-9a7447acb3bb',selection={service:'consultation',day:'2026-10-03',questions:1,policy:p};
 const ask={service_id:'consultation',day:'2026-10-03',questions:1};
 assert.equal(checkedPolicy(p),p);assert.ok(checkedAvailability(day(ask),selection));
 assert.throws(()=>checkedAvailability(day(ask),{...selection,questions:2}));
 assert.throws(()=>checkedAvailability(day(ask,{slots:[{starts_at:'2026-10-04T01:00:00Z',ends_at:'2026-10-04T01:30:00Z'}]}),selection));
 assert.throws(()=>checkedReceipt(receipt(id),'another-booking'));
 for(const change of [{key_id:'rzp_live_synth'},{amount_paise:1},{currency:'USD'},{order_id:'foreign'}])
  assert.throws(()=>checkedCheckout(launch(id,change),id,{environment:'test'}),{code:'invalid_response'},JSON.stringify(change));
 // A booking made before the move keeps its own receipt and launch checks (RD-69).
 assert.throws(()=>checkedReceipt(oldReceipt(id),'another-booking'));
 for(const change of [{key_id:'rzp_test_synth'},{amount_paise:1},{currency:'USD'},{order_id:'foreign'}]){
  const value=oldCheckout(id);Object.assign(value.checkout,change);assert.throws(()=>checkedCheckout(value,id));
 }
 assert.equal(rejectedWithoutBooking3(new RequestError('time_unavailable',{status:409}),false),true);
 assert.equal(rejectedWithoutBooking3(new Error('time_unavailable'),false),false);
});

test('invalid edits leave the exact selection intact and listeners can unsubscribe',async()=>{
 const f=await fixture();let observed=0;const off=f.controller.subscribe(()=>observed++);const before=f.controller.getSnapshot();
 for(const [name,value] of [['service','missing'],['day','bad'],['questions',0],['questions',2],['questions',1.5],['slot',null],['unknown','value']])f.controller.edit(name,value);
 f.controller.details('unknown','value');f.controller.details('email',null);assert.equal(f.controller.getSnapshot(),before);
 f.controller.edit('service',before.service);await tick();assert.equal(observed,0);f.controller.details('notes','Retain this note');assert.ok(observed);off();const saved=observed;f.controller.report('Example error');assert.equal(observed,saved);assert.equal(f.controller.getSnapshot().error,'Example error');f.controller.report('a'.repeat(501));f.controller.report(null);assert.equal(f.controller.getSnapshot().error,'Example error');f.controller.stop();
});
test('no enabled service offers no checkout and a failed policy or availability read cannot reuse an old quote',async()=>{
 const f=await fixture();f.body.providers[0].booking=false;await f.controller.loadPolicy();assert.equal(f.controller.getSnapshot().service,'');await f.controller.checkout();assert.equal(f.opened(),0);
 f.body.providers[0].booking=true;f.overrides['/api/booking-policy']=async()=>{throw new RequestError();};await f.controller.loadPolicy();assert.equal(f.controller.getSnapshot().loadingPolicy,false);assert.ok(f.controller.getSnapshot().error);
 delete f.overrides['/api/booking-policy'];await f.controller.loadPolicy();assert.equal(f.controller.getSnapshot().service,'');f.controller.edit('service','consultation');await tick();const path=f.calls.filter(c=>c.path.startsWith('/api/availability')).at(-1).path;f.overrides[path]=async()=>{throw new RequestError();};await f.controller.loadSlots();assert.equal(f.controller.getSnapshot().slotsStatus,'error');assert.equal(f.controller.getSnapshot().quote,null);f.controller.stop();
});
test('a newer availability request wins even when the old request ignores cancellation',async()=>{
 const f=await fixture(),pending=deferred();const oldPath=f.calls.find(c=>c.path.startsWith('/api/availability')).path;f.overrides[oldPath]=()=>pending.promise;
 const old=f.controller.loadSlots();f.controller.edit('day','2026-10-04');await tick();const current=f.controller.getSnapshot();pending.resolve(f.times());await old;assert.equal(f.controller.getSnapshot(),current);assert.equal(current.day,'2026-10-04');f.controller.stop();
});
test('email code resend changes its generation while malformed verification cannot send a code check',async()=>{
 const f=await fixture({otp:true});await f.controller.verifyCode('123456');assert.equal(f.calls.some(c=>c.path==='/api/booking-verification/verify'),false);
 f.draft();await f.controller.resendVerification();assert.equal(f.calls.some(c=>c.path==='/api/booking-verification/resend'),false);
 await f.controller.startVerification();await f.controller.resendVerification();assert.equal(f.controller.getSnapshot().challenge.generation,2);
 for(const code of [123456,'12345','abcdef'])await f.controller.verifyCode(code);assert.equal(f.calls.some(c=>c.path==='/api/booking-verification/verify'),false);
 await f.controller.verifyCode('123456');assert.equal(f.calls.find(c=>c.path==='/api/booking-verification/verify').body.generation,2);f.controller.stop();
});
test('invalid checkout context never stores access or starts payment',async()=>{
 const f=await fixture({overrides:{'/api/checkout-context':async()=>({ready:false})}});f.draft();await f.controller.checkout();assert.equal(f.receipts.readReceipt(f.storage),null);assert.equal(f.opened(),0);assert.equal(f.calls.some(c=>c.path==='/api/checkout'),false);f.controller.stop();
});
test('foreign country phones and optional missing phone retain the submitted meaning',async()=>{
 for(const phone of ['+44 1234 567890','']){const f=await fixture();f.draft();f.controller.details('country','other');f.controller.details('phone',phone);f.controller.details('birth_date','2000-01-01');f.controller.acknowledge(true);await f.controller.checkout();const body=f.calls.find(c=>c.path==='/api/checkout').body;assert.equal(body.phone,phone);assert.equal(body.birth_date,'2000-01-01');f.controller.stop();}
});
test('payment closure checks the same saved booking and signed evidence failure preserves recovery',async()=>{
 const f=await fixture();f.draft();await f.controller.checkout();f.payment.rememberAndSubmit=async()=>{throw new RequestError();};await f.callback().onSuccess({});assert.equal(f.controller.getSnapshot().phase,'receipt');assert.ok(f.controller.getSnapshot().error);assert.ok(f.receipts.readReceipt(f.storage));
 await f.controller.resume();f.callback().onClose();await tick();assert.equal(f.controller.getSnapshot().phase,'receipt');assert.ok(f.calls.some(c=>c.path==='/api/checkout/status'));f.controller.stop();
});
test('payment construction failure leaves the recoverable receipt visible',async()=>{
 const f=await fixture();f.payment.open=()=>{throw Error('Synthetic payment constructor failure');};f.draft();await f.controller.checkout();assert.equal(f.controller.getSnapshot().phase,'receipt');assert.match(f.controller.getSnapshot().error,/payment window/);assert.ok(f.receipts.readReceipt(f.storage));f.controller.stop();
});
test('resume obeys provider retry delay and only a fresh permitted status can start over',async()=>{
 const f=await fixture({initialReceipt:true,overrides:{'/api/checkout/resume':async({body})=>({receipt:receipt(body.request_id),checkout:null,retry_after:30})}});
 await f.controller.resume();assert.equal(f.controller.getSnapshot().retryAt,now+30000);const count=f.calls.length;f.poll();await f.controller.check();assert.equal(f.calls.length,count);
 f.setClock(now+30001);f.overrides['/api/checkout/status']=async({body})=>({...receipt(body.request_id),next_actions:['choose_new_time']});await f.controller.check();await f.controller.restart();assert.equal(f.controller.getSnapshot().credential,null);assert.equal(f.receipts.readReceipt(f.storage),null);assert.equal(f.controller.getSnapshot().phase,'draft');f.controller.stop();
});
test('settled receipt states stop automatic checks and OFF makes every new action inert',async()=>{
 for(const changes of [{appointment_state:'cancelled'},{appointment_state:'payment_review'},{appointment_state:'expired'},{appointment_state:'confirmed',meeting_state:'ready'}]){
  const f=await fixture({initialReceipt:true,overrides:{'/api/checkout/status':async({body})=>({...receipt(body.request_id),...changes})}});const count=f.calls.length;f.poll();await tick();assert.equal(f.calls.length,count);f.controller.stop();
 }
 const f=await fixture({initialEnabled:false});await f.controller.loadPolicy();await f.controller.checkout();await f.controller.resume();await f.controller.restart();await f.controller.startVerification();assert.equal(f.calls.length,0);f.controller.stop();
});

test('foreground checks retain all fields, selections and proof while refusing new operations',async()=>{
 const f=await fixture({otp:true});f.draft();await f.controller.startVerification();await f.controller.verifyCode('123456');f.controller.acknowledge(true);
 const before=f.controller.getSnapshot(),calls=f.calls.length;f.checking();
 assert.deepEqual(f.controller.getSnapshot(),before);await f.controller.checkout();await f.controller.resendVerification();assert.equal(f.calls.length,calls);
 f.settled();await tick();const after=f.controller.getSnapshot();
 assert.deepEqual(after.details,before.details);assert.deepEqual(after.slot,before.slot);assert.deepEqual(after.verification,before.verification);assert.equal(after.ack,true);
 assert.equal(f.calls.slice(calls).filter(c=>c.path==='/api/booking-policy').length,1);
 assert.equal(f.calls.slice(calls).filter(c=>c.path.startsWith('/api/availability')).length,1);f.controller.stop();
});
test('an in-flight verification result survives a check and never leaves busy stuck',async()=>{
 const pending=deferred(),f=await fixture({otp:true,overrides:{'/api/booking-verification/start':()=>pending.promise}});f.draft();
 const action=f.controller.startVerification();await tick();f.checking();
 pending.resolve({code:'ok',booking_verification_policy_hash:'b'.repeat(64),state:'awaiting_verification',challenge_id:'e8e4b70f-d390-41c9-9b47-b3c50aac25b1',generation:1,expires_at:new Date(now+300000).toISOString()});
 await action;assert.ok(f.controller.getSnapshot().challenge);assert.equal(f.controller.getSnapshot().busy,false);
 f.settled();await tick();assert.ok(f.controller.getSnapshot().challenge);f.controller.stop();
});
test('failed foreground availability keeps the selected facts but refuses a payment',async()=>{
 const f=await fixture();f.draft();const before=f.controller.getSnapshot();
 const path=f.calls.find(c=>c.path.startsWith('/api/availability')).path;f.overrides[path]=async()=>{throw new RequestError();};
 f.checking();f.settled();await tick();const after=f.controller.getSnapshot();
 assert.deepEqual(after.slot,before.slot);assert.deepEqual(after.details,before.details);assert.equal(after.slotsFresh,false);
 await f.controller.checkout();assert.equal(f.opened(),0);f.controller.stop();
});
test('a removed slot clears only the appointment choice on a foreground return',async()=>{
 const f=await fixture();f.draft();const before=f.controller.getSnapshot(),path=f.calls.find(c=>c.path.startsWith('/api/availability')).path;
 f.overrides[path]=async()=>f.times({slots:[]});f.checking();f.settled();await tick();
 assert.equal(f.controller.getSnapshot().slot,null);assert.equal(f.controller.getSnapshot().ack,false);
 assert.deepEqual(f.controller.getSnapshot().details,before.details);f.controller.stop();
});
test('a renewed context clears the old code proof and asks for an explicit new code',async()=>{
 const f=await fixture({otp:true});f.draft();await f.controller.startVerification();await f.controller.verifyCode('123456');f.controller.acknowledge(true);
 f.overrides['/api/checkout-context']=async()=>({ready:true,renewed:true});const prior=f.calls.length;
 await f.controller.checkout();assert.equal(f.opened(),0);assert.equal(f.controller.getSnapshot().verification,null);
 assert.equal(f.controller.getSnapshot().details.email,'Customer@example.net');assert.equal(f.calls.slice(prior).some(c=>c.path.includes('booking-verification')),false);f.controller.stop();
});
test('committed checkout received during checking opens once only after verified ON',async()=>{
 const pending=deferred(),f=await fixture({overrides:{'/api/checkout':()=>pending.promise}});f.draft();
 const action=f.controller.checkout();await tick();const saved=f.controller.getSnapshot().credential;f.checking();pending.resolve(launch(saved.request_id));await action;
 assert.ok(f.controller.getSnapshot().receipt);assert.equal(f.opened(),0);assert.equal(f.controller.getSnapshot().busy,false);
 f.settled();await tick();assert.equal(f.opened(),1);f.checking();f.settled();await tick();assert.equal(f.opened(),1);assert.equal(f.closed(),0);f.controller.stop();
});

test('late older receipt observations cannot overwrite a newer revision or newer same-revision facts',async()=>{
 const f=await fixture({initialReceipt:true}),id=f.controller.getSnapshot().credential.request_id;
 const fresh={...receipt(id),booking_revision:2,server_now:new Date(now+1000).toISOString()};
 f.controller.updateReceipt(fresh);f.controller.updateReceipt({...fresh,booking_revision:1});
 assert.equal(f.controller.getSnapshot().receipt.booking_revision,2);
 f.controller.updateReceipt({...fresh,server_now:new Date(now).toISOString()});
 assert.equal(f.controller.getSnapshot().receipt.server_now,fresh.server_now);f.controller.stop();
});

// 073 (plan chunk 03 section 8.4): between the move's steps 5 and 6 the website's database is migrated but its settings are
// still version 1 or 2, and booking is off. A page that is sent such a policy fails closed as booking off: it shows the
// plain booking-off words, offers nothing to choose and sends nothing.
test('a version 1 or 2 policy during the move is refused as booking off: nothing can be chosen or sent and the page says so',async()=>{
 const clinicOld=()=>{const p=oldPolicy();p.policy.version=2;return p;};
 for(const old of [oldPolicy,clinicOld]){
  const f=await fixture({overrides:{'/api/booking-policy':async()=>old()}});const s=f.controller.getSnapshot();
  assert.deepEqual([s.policy,s.loadingPolicy,s.policyFresh,s.service,s.payment_method,s.slots.length],[null,false,false,'','',0]);
  assert.equal(s.error,'Online booking is unavailable. Please contact the practice.');
  f.controller.edit('service','consultation');f.controller.edit('payment_method','online');f.draft();await f.controller.checkout();
  assert.equal(f.calls.some(c=>c.path.startsWith('/api/availability') || ['/api/checkout-context','/api/checkout'].includes(c.path)),false);
  assert.equal(f.values.size,0);assert.equal(f.controller.getSnapshot().credential,null);f.controller.stop();
 }
 // A page already open when its website starts the move: the next policy read is refused, and the chosen time cannot be booked.
 const f=await fixture();f.draft();assert.equal(f.controller.getSnapshot().ack,true);
 f.overrides['/api/booking-policy']=async()=>oldPolicy();f.checking();f.settled();await tick();
 assert.equal(f.controller.getSnapshot().policyFresh,false);assert.match(f.controller.getSnapshot().error,/Online booking is unavailable/);
 await f.controller.checkout();assert.equal(f.calls.some(c=>c.path==='/api/checkout'),false);assert.equal(f.values.size,0);
 // A day answer in the old shape (no settings_version) is never offered as times.
 delete f.overrides['/api/booking-policy'];await f.controller.loadPolicy();
 const path=f.calls.filter(c=>c.path.startsWith('/api/availability')).at(-1).path;
 f.overrides[path]=async()=>{const {settings_version,promise,day:_,taken,...old}=f.times();return {...old,service:{...old.service,quote_version:'a'.repeat(64)}};};
 await f.controller.loadSlots();assert.deepEqual([f.controller.getSnapshot().slotsStatus,f.controller.getSnapshot().slots.length,f.controller.getSnapshot().slotsFresh],['error',0,false]);
 f.controller.stop();
 // The same rule where the answer arrives (createBookingAPI) and where the controller checks it (checkedPolicy).
 for(const old of [oldPolicy(),clinicOld()]){
  await assert.rejects(createBookingAPI({fetcher:engine({'/api/booking-policy':()=>old}).fetcher})('/api/booking-policy'),{code:'booking_unavailable'});
  assert.throws(()=>checkedPolicy(old),{code:'booking_unavailable'});
 }
 for(const other of [{},{settings_version:2},{policy:{version:4}},{...format3Policy(answer(),read()),settings_version:2}]){
  await assert.rejects(createBookingAPI({fetcher:engine({'/api/booking-policy':()=>other}).fetcher})('/api/booking-policy'),{code:'invalid_response'});
  assert.throws(()=>checkedPolicy(other),{code:'invalid_response'});
 }
 assert.throws(()=>checkedPolicy(null),{code:'invalid_response'});
});

// RD-69: a visitor who booked before the move keeps reading that booking on the format 3 page; its launch is checked by its
// own rules, and one paid at the clinic is never offered a payment.
test('a booking saved before the move is still read and resumed by its own rules on the format 3 page',async()=>{
 const f=await fixture({initialReceipt:true,overrides:{'/api/checkout/status':async({body})=>({...oldReceipt(body.request_id),next_actions:['check_status','resume_payment']}),
  '/api/checkout/resume':async({body})=>oldCheckout(body.request_id)}});
 const r=f.controller.getSnapshot().receipt;
 assert.deepEqual([f.controller.getSnapshot().phase,r.appointment_state,r.booking_number],['receipt','held',undefined]);
 await f.controller.resume();assert.equal(f.opened(),1);assert.equal(f.controller.getSnapshot().phase,'payment');f.controller.stop();
 const clinic=await fixture({initialReceipt:true,overrides:{'/api/checkout/status':async({body})=>({...oldReceipt(body.request_id),appointment_state:'confirmed',
  order_state:'not_required',payment_state:'due_at_clinic',booking_revision:1,meeting_mode:'in_person',facts_version:2,resource_id:'doctor-a',
  resource_name:'Doctor A',payment_method:'at_clinic',hold_expires_at:null,amount_due_paise:210000,display_duration:false,
  location:{name:'Synthetic clinic',address:'1 Test Road',maps_url:'https://maps.example.test/clinic'},next_actions:['check_status','resume_payment']})}});
 assert.equal(clinic.controller.getSnapshot().receipt,null,'a clinic receipt offering a payment is refused');
 clinic.overrides['/api/checkout/status']=async({body})=>({...oldReceipt(body.request_id),appointment_state:'confirmed',order_state:'not_required',
  payment_state:'due_at_clinic',booking_revision:1,meeting_mode:'in_person',facts_version:2,resource_id:'doctor-a',resource_name:'Doctor A',
  payment_method:'at_clinic',hold_expires_at:null,amount_due_paise:210000,display_duration:false,
  location:{name:'Synthetic clinic',address:'1 Test Road',maps_url:'https://maps.example.test/clinic'},next_actions:['check_status']});
 await clinic.controller.check();assert.equal(clinic.controller.getSnapshot().receipt.payment_method,'at_clinic');
 const n=clinic.calls.length;await clinic.controller.resume();assert.equal(clinic.calls.length,n);assert.equal(clinic.opened(),0);clinic.controller.stop();
});

// 073, rule 8.5 (build map section 15, VB-1): the version 1/2 policy helpers left experience-contract.mjs; the readiness
// check pages import from index.mjs reads the format 3 map only, and the receipt helpers stay.
test('the payment readiness pages import reads the format 3 map only; the receipt helpers stay',async()=>{
 const contract=await import('../browser/booking/experience-contract.mjs');
 const {paymentAvailable}=await import('../browser/booking/index.mjs');
 assert.equal(paymentAvailable,contract.paymentAvailable);
 assert.deepEqual(Object.keys(contract).sort(),['isV2','locationLabel','paymentAvailable','resourceId','showDuration','v2FactKeys','validLocation','validV2Facts']);
 const p=format3Policy(answer(),read());
 assert.deepEqual([paymentAvailable(p,'online'),paymentAvailable(p,'direct'),paymentAvailable(null,'online')],[true,false,false]);
 assert.equal(paymentAvailable({...p,payment_availability:{online:{available:false,reason:'temporarily_unavailable'}}},'online'),false);
 // A version 1 policy no longer counts as able to pay online: such a policy is never booked (it is refused as booking off).
 assert.equal(paymentAvailable(oldPolicy(),'online'),false);
});

// VB-2: during the move's window the engine answers a format 3 checkout `upgrade_required` (booking off); the page shows
// the booking-off words and the saved access is released (nothing was booked).
test('a checkout refused because the website is mid-move shows the booking-off words',async()=>{
 const {messageFor}=await import('../browser/booking/messages.mjs');
 assert.equal(messageFor(new RequestError('upgrade_required',{status:409})),messageFor(new RequestError('booking_unavailable')));
 const f=await fixture({overrides:{'/api/checkout':async()=>{throw new RequestError('upgrade_required',{status:409});}}});f.draft();await f.controller.checkout();
 const s=f.controller.getSnapshot();assert.equal(s.error,'Online booking is unavailable. Please contact the practice.');
 assert.equal(s.credential,null);assert.equal(f.values.size,0);f.controller.stop();
});
