// Finding F11-2 (chunk 07; VB's experience script with the email code on failed once in ten runs, waiting for the
// "Email verification code" field): an action she had already started (send the email code, verify it, book, choose a
// new time) asks the engine for its context first; when the page's periodic display check started during that read
// (every check closes admission until it answers), the action ended without a word, and the page showed the same button
// again with nothing sent. The action now waits for the check and goes on once it admits again; it stops quietly, as
// before, only when the check does not admit (browser/booking/controller.mjs, `admitted`). No timer decides the order:
// each first answer is held until the check has started. Run from the release folder:
//   node --test tests/booking-controller-checks-during-actions.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingController} from '../browser/booking/controller.mjs';
import {createReceiptStore} from '../browser/booking/credentials.mjs';
import {format3Policy} from '../browser/booking/protocol.mjs';
import {installation_id,epoch,now,answer,read,day,receipt,launch} from './booking-browser-format-3-fixture.mjs';
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const settle=async()=>{for(let i=0;i<8;i++)await tick();};
const deferred=()=>{let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};
const challenge='e8e4b70f-d390-41c9-9b47-b3c50aac25b1';

async function fixture({saved=false,overrides={}}={}){
 const values=new Map(),storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
 const receipts=createReceiptStore({installation_id,environment:'test'}),policyAnswer=answer(),body=read();
 policyAnswer.booking_verification.email=true;policyAnswer.required_contacts=['email','phone'];
 const policy=()=>format3Policy(policyAnswer,structuredClone(body));
 if(saved)receipts.prepareReceipt(storage,policy());
 let product={enabled:true,verified:true,checking:false,retained_on_epoch:epoch,foreground_revision:0,activation_epoch:epoch},notifyProduct,opened=0;
 const calls=[],held=new Map();
 const api=async(path,options={})=>{
  calls.push({path,body:structuredClone(options.body)});
  const gate=held.get(path);if(gate){held.delete(path);await gate.promise;}
  if(overrides[path])return overrides[path](options);
  if(path==='/api/booking-policy')return policy();
  if(path.startsWith('/api/availability')){const url=new URL(path,'https://fixture.invalid');
   return day({service_id:url.searchParams.get('service_id'),day:url.searchParams.get('day'),questions:Number(url.searchParams.get('questions'))},
    {amount:body.providers[0].services[0].pricing.amount_paise});}
  if(path==='/api/checkout-context')return {ready:true};
  if(path==='/api/checkout/status')return receipt(options.body.request_id);
  if(path==='/api/checkout')return launch(options.body.request_id);
  if(path==='/api/booking-verification/start')return {code:'ok',booking_verification_policy_hash:'b'.repeat(64),state:'awaiting_verification',
   challenge_id:challenge,generation:1,expires_at:new Date(now+300000).toISOString()};
  if(path==='/api/booking-verification/verify')return {code:'ok',booking_verification_policy_hash:'b'.repeat(64),state:'verified',
   verification_grant:'bv1.current.'+'a'.repeat(43),expires_at:new Date(now+300000).toISOString()};
  throw Error('Unimplemented fixture path '+path);
 };
 const controller=createBookingController({api,receipts,storage:()=>storage,clock:()=>now,environment:'test',
  payment:{load:async()=>{},open:()=>{opened++;return()=>{};},rememberAndSubmit:async()=>({})},
  product:{getSnapshot:()=>product,subscribe:fn=>{notifyProduct=fn;return()=>{};}},interval:()=>1,clearInterval:()=>{},
  documentObject:{visibilityState:'visible'}});
 controller.start();await settle();
 const set=changes=>{product={...product,...changes};notifyProduct();};
 return {controller,receipts,storage,opened:()=>opened,
  sent:path=>calls.filter(call=>call.path===path),
  // The next call to `path` answers only when the returned gate opens.
  hold:path=>{const gate=deferred();held.set(path,gate);return gate;},
  // A periodic display check: it closes admission, announcing no foreground return; then it admits, or fails.
  checking:()=>set({checking:true,verified:false}),
  admits:()=>set({checking:false,verified:true}),
  fails:()=>set({enabled:false,verified:false,checking:false}),
  restored:()=>set({enabled:true,verified:true,checking:false}),
  switchedOff:()=>set({enabled:false,verified:true,checking:false}),
  draft:()=>{controller.details('full_name','Synthetic Customer');controller.details('email','Customer@example.net');
   controller.details('phone','9876543210');controller.edit('slot',controller.getSnapshot().slots[0]);controller.acknowledge(true);}};
}
/** Starts `action`, lets its context read begin, starts a periodic check, then lets the context answer. The action's
 * promise comes back wrapped, so that the caller decides when to wait for it. */
async function duringCheck(f,action){
 const context=f.hold('/api/checkout-context'),done=action();await settle();
 f.checking();context.resolve();await settle();return {done};
}

test('an email code asked for as a display check starts is sent once the check admits, not dropped',async()=>{
 const f=await fixture();f.draft();
 const {done}=await duringCheck(f,()=>f.controller.startVerification());
 assert.equal(f.sent('/api/booking-verification/start').length,0,'nothing is sent while admission is closed');
 assert.equal(f.controller.getSnapshot().busy,true,'the page still shows the action as under way');
 f.admits();await done;
 assert.equal(f.sent('/api/booking-verification/start').length,1);assert.equal(f.controller.getSnapshot().challenge?.challenge_id,challenge);
 assert.equal(f.controller.getSnapshot().busy,false);assert.equal(f.controller.getSnapshot().error,'');
 f.controller.stop();
});

test('a code verified as a display check starts is checked once the check admits',async()=>{
 const f=await fixture();f.draft();await f.controller.startVerification();assert.ok(f.controller.getSnapshot().challenge);
 const {done}=await duringCheck(f,()=>f.controller.verifyCode('123456'));
 assert.equal(f.sent('/api/booking-verification/verify').length,0);
 f.admits();await done;
 assert.deepEqual(f.sent('/api/booking-verification/verify').map(call=>call.body.code),['123456']);
 assert.equal(f.controller.getSnapshot().verification?.email,'Customer@example.net');assert.equal(f.controller.getSnapshot().busy,false);
 f.controller.stop();
});

test('booking pressed as a display check starts goes on to the payment window once the check admits',async()=>{
 const f=await fixture();f.draft();await f.controller.startVerification();await f.controller.verifyCode('123456');f.controller.acknowledge(true);
 const {done}=await duringCheck(f,()=>f.controller.checkout());
 assert.equal(f.sent('/api/checkout').length,0);assert.equal(f.opened(),0);
 f.admits();await done;await settle();
 assert.equal(f.sent('/api/checkout').length,1);assert.equal(f.opened(),1);assert.ok(f.receipts.readReceipt(f.storage));
 f.controller.stop();
});

test('choosing a new time as a display check starts goes on once the check admits',async()=>{
 const f=await fixture({saved:true,overrides:{'/api/checkout/status':async({body})=>({...receipt(body.request_id),next_actions:['choose_new_time']})}});
 assert.ok(f.controller.getSnapshot().receipt?.next_actions.includes('choose_new_time'));
 const status=f.hold('/api/checkout/status'),done=f.controller.restart();await settle();
 f.checking();status.resolve();await settle();
 assert.ok(f.controller.getSnapshot().credential,'nothing is discarded while admission is closed');
 f.admits();await done;
 assert.equal(f.controller.getSnapshot().credential,null);assert.equal(f.receipts.readReceipt(f.storage),null);assert.equal(f.controller.getSnapshot().phase,'draft');
 f.controller.stop();
});

test('a check that does not admit ends the action quietly, and the same button works again',async()=>{
 const f=await fixture();f.draft();
 let {done}=await duringCheck(f,()=>f.controller.startVerification());
 f.fails();await done;
 assert.equal(f.sent('/api/booking-verification/start').length,0);
 assert.equal(f.controller.getSnapshot().busy,false);assert.equal(f.controller.getSnapshot().challenge,null);
 f.restored();await settle();await f.controller.startVerification();
 assert.equal(f.sent('/api/booking-verification/start').length,1);assert.ok(f.controller.getSnapshot().challenge);
 // Booking switched off during the check: a new life; nothing is sent.
 const g=await fixture();g.draft();({done}=await duringCheck(g,()=>g.controller.startVerification()));
 g.switchedOff();await done;
 assert.equal(g.sent('/api/booking-verification/start').length,0);assert.equal(g.controller.getSnapshot().busy,false);
 // The page closes during the check: nothing waits on after it.
 const h=await fixture();h.draft();({done}=await duringCheck(h,()=>h.controller.startVerification()));
 h.controller.stop();await done;h.admits();await settle();
 assert.equal(h.sent('/api/booking-verification/start').length,0);
 f.controller.stop();g.controller.stop();
});
