// Owed by the format 3 panel session: tests-owed.md B2 (every checkout code's definite or unknown handling), K3 (review
// (a) I1: the credential kept or cleared around the engine's repeat check, for browser/booking/format-3.mjs) and K4
// (review (a) I2 at the module's level: the recovery calls, the in-flight credential before a new code, field errors).
// The rules are the module's own comments (format-3.mjs, DEFINITE / BEFORE / RETRIED) and docs/format-3-browser.md,
// "The in-flight credential and retries". Run from the release folder: node --test tests/owed-panel-checkout.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Format3Error,createFormat3Booking} from '../browser/booking/format-3.mjs';
import {createPhoneCode} from '../browser/booking/format-3-phone-code.mjs';
import {INSTALLATION,ENVIRONMENT,FORM,NEW_PROMISE,SERVICE_ID,createEngine,memoryStorage,json,refusal,failure,receipt,paidReceipt,
 directReceipt,launchAnswer,promiseChanged} from './owed-panel-fixture.mjs';

// The engine's refusals after its repeat check, and before it (format-3.mjs DEFINITE and BEFORE).
// Chunk 04: `direct_limit_reached` left with the per-number limit (RD-89); `payment_choice_required` (RD-88) and
// `guardian_required` (RD-79) are refusals after the repeat check too (422).
const DEFINITE=['intake_closed','service_unavailable','promise_changed','time_unavailable','invalid_time','invalid_details',
 'preparation_required','option_unavailable','phone_code_required','turnstile_required','turnstile_unavailable',
 'rate_limited','checkout_in_progress','request_rejected','payment_not_configured','payment_method_unavailable','upgrade_required',
 'quote_changed','verification_required','meeting_required','meeting_unavailable','payment_choice_required','guardian_required'];
const BEFORE=['booking_disabled','booking_unavailable','booking_activation_changed','please_wait','context_expired','request_conflict',
 'invalid_request','json_required','request_too_large','website_address_required'];
const STATUS={invalid_details:422,preparation_required:422,meeting_required:422,invalid_request:422,rate_limited:429,please_wait:429,
 payment_choice_required:422,guardian_required:422,
 payment_not_configured:503,turnstile_unavailable:503,booking_unavailable:503,booking_disabled:404,context_expired:403,
 json_required:415,request_too_large:413,website_address_required:421};
const answer=code=>code==='promise_changed'?promiseChanged():refusal(STATUS[code] || 409,code,
 code==='please_wait'?{headers:{'retry-after':'37'}}:{});

// Chunk 04 (RD-89): the per-number limit's word is now a code this page does not know, so it keeps the credential.
test('the per-number limit\'s word is no longer a definite refusal',async()=>{
 const view=page();
 view.engine.next('/api/checkout',refusal(409,'direct_limit_reached'));
 const error=await failure(view.booking.checkout(FORM));
 assert.equal(error.code,'direct_limit_reached');
 assert.ok(view.booking.inFlight(),'kept: the module does not know the word');
});

// Outcomes that may hide a committed booking. `resent`: the module resends once at once.
const UNKNOWN={
 'no answer':{resent:true,code:'temporarily_unavailable',status:0,give:()=>'network'},
 'temporarily_unavailable':{resent:true,code:'temporarily_unavailable',status:503,give:()=>refusal(503,'temporarily_unavailable')},
 'request_pending':{resent:true,code:'request_pending',status:503,give:()=>refusal(503,'request_pending')},
 'access_unavailable':{resent:false,code:'access_unavailable',status:403,give:()=>refusal(403,'access_unavailable')},
 'page_unavailable':{resent:false,code:'page_unavailable',status:404,give:()=>refusal(404,'page_unavailable')},
 'a malformed 200':{resent:false,code:'invalid_response',status:0,give:()=>json(200,{receipt:{},checkout:null})},
 'a code this page does not know':{resent:false,code:'something_new',status:409,give:()=>refusal(409,'something_new')},
 'request_cancelled':{resent:false,code:'request_cancelled',status:0,cancel:true},
};

function page({storage=memoryStorage(),engine=createEngine(),environment=ENVIRONMENT}={}){
 const booking=createFormat3Booking({installation_id:INSTALLATION,environment,storage,fetcher:engine.fetcher});
 return {booking,engine,storage,checkouts:()=>engine.sent('/api/checkout')};
}
/** One checkout whose first /api/checkout answer is the unknown outcome `kind` (and its resend, when resent, `then`). */
async function unknownOutcome(view,kind,then){
 const outcome=UNKNOWN[kind];
 if(outcome.cancel){
  const controller=new AbortController();
  view.engine.next('/api/checkout',()=>{queueMicrotask(()=>controller.abort());return 'hang';});
  return failure(view.booking.checkout(FORM,{},controller.signal));
 }
 view.engine.next('/api/checkout',outcome.give());
 if(outcome.resent)view.engine.next('/api/checkout',then ?? outcome.give());
 return failure(view.booking.checkout(FORM));
}
const same=(left,right)=>left.bodyText===right.bodyText && left.headers['x-booking-receipt']===right.headers['x-booking-receipt']
 && left.path===right.path;

// ---- B2: the definite refusals ----
test('B2 every refusal after the repeat check clears the credential, is never resent, and the next attempt has a new request id',async()=>{
 for(const code of DEFINITE){
  const view=page();
  view.engine.next('/api/checkout',answer(code));
  const error=await failure(view.booking.checkout(FORM));
  assert.ok(error instanceof Format3Error && error.code===code,code);
  assert.equal(view.checkouts().length,1,code+': sent once');
  assert.equal(view.booking.inFlight(),null,code+': cleared');assert.equal(view.storage.map.size,0,code+': nothing stored');
  const done=await view.booking.checkout(FORM);
  assert.notEqual(done.credential.request_id,view.checkouts()[0].body.request_id,code+': a new request id');
  assert.equal(view.checkouts()[1].body.request_id,done.credential.request_id);
 }
});

test('B2 K3 a refusal before the repeat check clears the credential while the request id never had an unknown outcome',async()=>{
 for(const code of BEFORE){
  const view=page();
  view.engine.next('/api/checkout',answer(code));
  const error=await failure(view.booking.checkout(FORM));
  assert.equal(error.code,code);assert.equal(view.checkouts().length,1,code);
  assert.equal(view.booking.inFlight(),null,code+': cleared on a fresh request id');
  if(code==='please_wait')assert.equal(error.retryAfter,37);
  await view.booking.checkout(FORM);
  assert.notEqual(view.checkouts()[1].body.request_id,view.checkouts()[0].body.request_id,code+': a new request id');
 }
});

// ---- B2: the unknown outcomes ----
test('B2 the one byte-identical resend: only after temporarily_unavailable, request_pending or no answer, and never twice',async()=>{
 for(const [kind,outcome] of Object.entries(UNKNOWN)){
  const view=page();
  const error=await unknownOutcome(view,kind);
  assert.equal(error.code,outcome.code,kind);assert.equal(error.status,outcome.status,kind+': status');
  const sent=view.checkouts();
  assert.equal(sent.length,outcome.resent?2:1,kind+': resent '+outcome.resent);
  if(outcome.resent)assert.ok(same(sent[0],sent[1]),kind+': the resend is byte for byte the same request');
  assert.equal(view.booking.inFlight()?.request_id,sent[0].body.request_id,kind+': the credential is kept');
 }
 const view=page();
 view.engine.next('/api/checkout',refusal(503,'temporarily_unavailable'),refusal(503,'temporarily_unavailable'),refusal(503,'temporarily_unavailable'));
 assert.equal((await failure(view.booking.checkout(FORM))).code,'temporarily_unavailable');
 assert.equal(view.checkouts().length,2,'at most one immediate resend');
 // A lost answer, then the booking on the resend.
 const once=page();
 once.engine.next('/api/checkout','network');
 const done=await once.booking.checkout(FORM);
 assert.equal(done.kind,'direct');assert.ok(same(once.checkouts()[0],once.checkouts()[1]));
 assert.equal(done.credential.request_id,once.checkouts()[0].body.request_id);
});

test('B2 the credential is kept on access_unavailable, page_unavailable and invalid_response, and the same form replays it',async()=>{
 for(const kind of ['access_unavailable','page_unavailable','a malformed 200','a code this page does not know','request_cancelled']){
  const view=page();
  await unknownOutcome(view,kind);
  const kept=view.booking.inFlight();
  assert.ok(kept,kind+': kept');
  const done=await view.booking.checkout(FORM);
  const [first,again]=view.checkouts();
  assert.ok(same(first,again),kind+': the same form resends the same request byte for byte');
  assert.equal(done.credential.request_id,kept.request_id);assert.equal(done.credential.secret,kept.secret);
 }
});

test('B2 checkout_in_progress without a request, and its recovery: status(inFlight()) then settle',async()=>{
 const storage=memoryStorage();
 const first=page({storage});
 await unknownOutcome(first,'no answer');
 const kept=first.booking.inFlight();
 // The same page with another form.
 const before=first.engine.requests.length;
 const other=await failure(first.booking.checkout({...FORM,full_name:'Nila V'}));
 assert.equal(other.code,'checkout_in_progress');assert.equal(first.engine.requests.length,before,'no request');
 // Another page (a reload) with the same form.
 const reload=page({storage});
 assert.equal((await failure(reload.booking.checkout(FORM))).code,'checkout_in_progress');
 assert.equal(reload.engine.requests.length,0,'no request from the reloaded page');
 const facts=await reload.booking.status(reload.booking.inFlight());
 const status=reload.engine.sent('/api/checkout/status')[0];
 assert.deepEqual(status.body,{request_id:kept.request_id});assert.equal(status.headers['x-booking-receipt'],kept.secret);
 assert.equal(facts.request_id,kept.request_id);
 reload.booking.settle(kept);
 assert.equal(reload.booking.inFlight(),null);
 reload.booking.settle(kept);   // quietly, when nothing is stored
 const fresh=await reload.booking.checkout(FORM);
 assert.notEqual(fresh.credential.request_id,kept.request_id);
 assert.equal(reload.checkouts().length,1);
});

test('B2 an unreadable stored credential is removed, never trusted; a store that cannot be read stops the checkout',async()=>{
 const key=`appointment:${INSTALLATION}:${ENVIRONMENT}:booking:v1`;
 for(const raw of ['{not json','{"version":1}',JSON.stringify({version:1,installation_id:INSTALLATION,environment:'production',
   request_id:'0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f',secret:'r1.k2030.'+'a'.repeat(43)})]){
  const view=page();view.storage.setItem(key,raw);
  const done=await view.booking.checkout(FORM);
  assert.equal(view.checkouts().length,1,'one new request');
  assert.notEqual(view.storage.getItem(key),raw,'the unreadable value is gone');
  assert.equal(view.booking.inFlight().request_id,done.credential.request_id);
 }
 const broken={getItem(){throw new Error('blocked');},setItem(){},removeItem(){}};
 const view=page({storage:broken});
 assert.equal((await failure(view.booking.checkout(FORM))).code,'storage_unavailable');
 assert.equal(view.engine.requests.length,0);
});

test('B2 promise_changed carries the new promise, is never resent, and the next checkout has a new request id and the new digest',async()=>{
 const view=page();
 view.engine.next('/api/checkout',promiseChanged('direct'));
 const error=await failure(view.booking.checkout(FORM,{phone_grant:'5'.repeat(64)}));
 assert.equal(error.code,'promise_changed');assert.equal(error.status,409);
 assert.equal(error.promiseDigest,NEW_PROMISE);assert.equal(error.promise.phone_code,true);assert.equal(error.promise.amount_paise,170000);
 assert.equal(view.checkouts().length,1);assert.equal(view.booking.inFlight(),null);
 const again=await view.booking.checkout({...FORM,promise:error.promiseDigest},{phone_grant:'5'.repeat(64)});
 assert.equal(view.checkouts()[1].body.promise,NEW_PROMISE);
 assert.notEqual(again.credential.request_id,view.checkouts()[0].body.request_id);
 // A promise_changed whose promise is malformed still clears, with no promise attached.
 const bad=page();
 bad.engine.next('/api/checkout',refusal(409,'promise_changed',{promise:{payment:'online'},promise_digest:NEW_PROMISE}));
 const plain=await failure(bad.booking.checkout(FORM));
 assert.equal(plain.code,'promise_changed');assert.equal(plain.promise,null);assert.equal(plain.promiseDigest,null);
 assert.equal(bad.booking.inFlight(),null);
});

test('B2 an online booking: the launch, or launch null with retry_after while the order is not ready',async()=>{
 const view=page();
 view.engine.next('/api/checkout',request=>json(200,launchAnswer(request.body.request_id,{email_optional:true})));
 const online=await view.booking.checkout(FORM);
 assert.equal(online.kind,'online');assert.equal(online.launch.mode,'test');assert.equal(online.launch.email_optional,true);
 assert.equal(online.retry_after,null);assert.ok(Object.isFrozen(online) && Object.isFrozen(online.launch));
 view.booking.settle(online.credential);
 view.engine.next('/api/checkout',request=>json(200,{receipt:receipt(request.body.request_id,{order_state:'creating'}),checkout:null,retry_after:15}));
 const later=await view.booking.checkout(FORM);
 assert.equal(later.kind,'online');assert.equal(later.launch,null);assert.equal(later.retry_after,15);
 assert.ok(view.booking.inFlight(),'kept until the caller settles');
 view.booking.settle(later.credential);
 for(const [name,build] of Object.entries({
   'retry_after 0':id=>({receipt:receipt(id),checkout:null,retry_after:0}),
   'retry_after past an hour':id=>({receipt:receipt(id),checkout:null,retry_after:3601}),
   'retry_after on a direct booking':id=>({receipt:directReceipt(id),checkout:null,retry_after:15}),
   'a direct booking with a launch':id=>({receipt:directReceipt(id),checkout:launchAnswer(id).checkout}),
   'a live key on a test installation':id=>launchAnswer(id,{key_id:'rzp_live_A1',mode:'live'}),
   'an extra key':id=>({receipt:directReceipt(id),checkout:null,payment:{}})})){
  const each=page();
  each.engine.next('/api/checkout',request=>json(200,build(request.body.request_id)));
  assert.equal((await failure(each.booking.checkout(FORM))).code,'invalid_response',name);
  assert.ok(each.booking.inFlight(),name+': a malformed 200 keeps the credential (the booking exists)');
 }
 const live=page({environment:'production'});
 live.engine.next('/api/checkout',request=>json(200,launchAnswer(request.body.request_id,{key_id:'rzp_live_A1',mode:'live'})));
 assert.equal((await live.booking.checkout(FORM)).launch.mode,'live');
});

test('B2 the request: the body the engine reads, the receipt header, and the policy read once per page',async()=>{
 const view=page();
 const done=await view.booking.checkout({...FORM,email:'',declaration:false,birth_date:null,birth_time:'',birth_place:'',notes:'',
  person2:{name:'Ravi Varma',birth_date:'1990-01-02'}},{turnstile_token:'synthetic.turnstile-token'});
 const [sent]=view.checkouts();
 assert.equal(sent.method,'POST');
 assert.deepEqual(Object.keys(sent.body).sort(),['birth_date','birth_place','birth_time','booking_for','email','full_name','language',
  'normalization_version','notes','person2','phone','promise','questions','request_id','service_id','starts_at','turnstile_token']);
 assert.equal(sent.body.email,null);assert.equal(sent.body.normalization_version,3);
 assert.equal(sent.body.request_id,done.credential.request_id);
 assert.match(sent.headers['x-booking-receipt'],/^r1\.k2030\.[A-Za-z0-9_-]{43}$/);
 assert.equal(sent.headers['x-booking-receipt'],done.credential.secret);
 view.booking.settle(done.credential);
 await view.booking.checkout({...FORM,booking_for:'other',declaration:true});
 assert.equal(view.checkouts()[1].body.declaration,true);
 assert.ok(!('phone_grant' in view.checkouts()[1].body) && !('turnstile_token' in view.checkouts()[1].body));
 assert.equal(view.engine.sent('/api/booking-policy').length,1,'the policy is read once per page');
 // A failed policy read makes no credential and is tried again at the next checkout.
 const flaky=page();
 flaky.engine.next('/api/booking-policy',refusal(503,'temporarily_unavailable'));
 assert.equal((await failure(flaky.booking.checkout(FORM))).code,'temporarily_unavailable');
 assert.equal(flaky.storage.map.size,0);assert.equal(flaky.checkouts().length,0);
 await flaky.booking.checkout(FORM);
 assert.equal(flaky.engine.sent('/api/booking-policy').length,2);
});

// ---- K3: review (a) I1 ----
test('K3 after each kind of unknown outcome, every refusal before the repeat check keeps the credential and the same form replays byte for byte',async()=>{
 for(const [kind,outcome] of Object.entries(UNKNOWN))for(const code of BEFORE){
  const label=kind+' then '+code;
  const view=page();
  if(outcome.resent){
   // The refusal meets the immediate resend.
   const error=await unknownOutcome(view,kind,answer(code));
   assert.equal(error.code,code,label);
  }else{
   await unknownOutcome(view,kind);
   view.engine.next('/api/checkout',answer(code));
   assert.equal((await failure(view.booking.checkout(FORM))).code,code,label);
  }
  const kept=view.booking.inFlight();
  assert.equal(kept?.request_id,view.checkouts()[0].body.request_id,label+': kept');
  const done=await view.booking.checkout(FORM);
  const sent=view.checkouts();
  assert.ok(sent.every(request=>same(request,sent[0])),label+': every request byte for byte the first');
  assert.equal(done.credential.request_id,kept.request_id,label+': the same booking');
 }
});

test('K3 after an unknown outcome, every refusal after the repeat check still clears',async()=>{
 for(const kind of ['no answer','access_unavailable','a malformed 200'])for(const code of DEFINITE){
  const view=page();
  if(UNKNOWN[kind].resent)await unknownOutcome(view,kind,answer(code));
  else{await unknownOutcome(view,kind);view.engine.next('/api/checkout',answer(code));await failure(view.booking.checkout(FORM));}
  assert.equal(view.booking.inFlight(),null,kind+' then '+code);
  const done=await view.booking.checkout(FORM);
  assert.notEqual(done.credential.request_id,view.checkouts()[0].body.request_id,kind+' then '+code+': a new request id');
 }
});

// ---- K4: review (a) I2, at the module's level (the website's recover() composes these calls) ----
test('K4 recovery after a reload: a booking at another time or service is shown from status, with no second checkout',async()=>{
 const storage=memoryStorage();
 const first=page({storage});
 await unknownOutcome(first,'no answer');
 const kept=first.booking.inFlight();
 const reload=page({storage});
 assert.deepEqual({...reload.booking.inFlight()},{...kept},'the stored credential, read with no request');
 assert.equal(reload.engine.requests.length,0);
 reload.engine.next('/api/checkout/status',request=>json(200,paidReceipt(request.body.request_id,
  {starts_at:'2030-03-08T11:00:00+05:30',ends_at:'2030-03-08T11:30:00+05:30',service_id:'tara-second',service_name:'Follow-up'})));
 const facts=await reload.booking.status(reload.booking.inFlight());
 assert.equal(facts.appointment_state,'confirmed');assert.equal(facts.service_id,'tara-second');
 assert.equal(facts.starts_at,'2030-03-08T11:00:00+05:30');
 assert.equal(reload.checkouts().length,0,'no second checkout');
 assert.ok(reload.booking.inFlight(),'kept until the caller has it in its own record');
 reload.booking.settle(kept);assert.equal(reload.booking.inFlight(),null);
});

test('K4 recovery: 403 means nothing stands under the id (settle, one new booking); expired or cancelled settle; held, payment review, 503 and please_wait keep it',async()=>{
 const kept=async()=>{const storage=memoryStorage();const first=page({storage});await unknownOutcome(first,'no answer');
  return {view:page({storage}),credential:first.booking.inFlight()};};
 {
  const {view,credential}=await kept();
  view.engine.next('/api/checkout/status',refusal(403,'access_unavailable'));
  const error=await failure(view.booking.status(view.booking.inFlight()));
  assert.equal(error.code,'access_unavailable');assert.equal(error.status,403);
  assert.equal(view.booking.inFlight().request_id,credential.request_id,'status itself never clears');
  view.booking.settle(view.booking.inFlight());
  const fresh=await view.booking.checkout(FORM);
  assert.equal(view.checkouts().length,1,'exactly one new booking');
  assert.notEqual(fresh.credential.request_id,credential.request_id);
 }
 for(const [state,build] of Object.entries({
   expired:id=>receipt(id,{appointment_state:'expired',next_actions:['choose_new_time'],customer_message_code:'hold_expired'}),
   cancelled:id=>directReceipt(id,{appointment_state:'cancelled',amount_due_paise:0,meeting_state:'cancelled',
    cancelled_at:'2030-03-04T03:00:00+00:00'})})){
  const {view}=await kept();
  view.engine.next('/api/checkout/status',request=>json(200,build(request.body.request_id)));
  assert.equal((await view.booking.status(view.booking.inFlight())).appointment_state,state);
  view.booking.settle(view.booking.inFlight());
  assert.equal(view.booking.inFlight(),null,state+': settled');
  await view.booking.checkout(FORM);
  assert.equal(view.checkouts().length,1,state+': then one new booking');
 }
 for(const [name,give] of Object.entries({
   held:request=>json(200,receipt(request.body.request_id)),
   'payment review':request=>json(200,receipt(request.body.request_id,{appointment_state:'payment_review',payment_state:'needs_attention',
    next_actions:['contact_support']})),
   '503':()=>refusal(503,'temporarily_unavailable'),
   please_wait:()=>refusal(429,'please_wait',{headers:{'retry-after':'37'}})})){
  const {view,credential}=await kept();
  view.engine.next('/api/checkout/status',give);
  const result=await view.booking.status(view.booking.inFlight()).catch(error=>error);
  if(result instanceof Format3Error){
   assert.equal(result.code,name==='503'?'temporarily_unavailable':'please_wait',name);
   if(name==='please_wait')assert.equal(result.retryAfter,37);
  }else assert.equal(result.appointment_state,name==='held'?'held':'payment_review',name);
  assert.equal(view.booking.inFlight().request_id,credential.request_id,name+': kept');
  assert.equal((await failure(view.booking.checkout(FORM))).code,'checkout_in_progress',name+': nothing else is booked meanwhile');
  assert.equal(view.checkouts().length,0,name);
 }
 const {view}=await kept();
 const other={request_id:'1b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f',secret:'r1.k2030.'+'b'.repeat(43)};
 assert.equal((()=>{try{view.booking.settle(other);}catch(error){return error.code;}})(),'receipt_conflict');
 assert.ok(view.booking.inFlight(),'another credential never clears the stored one');
 for(const value of [null,{request_id:'nope',secret:'x'},{request_id:other.request_id}])
  assert.equal((await failure(view.booking.status(value))).code,'invalid_request');
});

test('K4 the code start asks the in-flight credential first: a kept request replays the proof it was first given',async()=>{
 const storage=memoryStorage();
 const view=page({storage});
 const oldGrant='5'.repeat(64),newGrant='6'.repeat(64);
 view.engine.next('/api/checkout','network','network');
 await failure(view.booking.checkout(FORM,{phone_grant:oldGrant}));
 // Before a new code the website reads the in-flight credential; the phone code itself never touches the booking store.
 const kept=view.booking.inFlight();
 assert.ok(kept);
 const code=createPhoneCode({fetcher:view.engine.fetcher});
 await code.start({phone:FORM.phone,language:'en',turnstile_token:null});
 view.engine.next('/api/phone-code/check',json(200,{code:'verified',grant:newGrant,expires_at:'2030-03-04T03:30:00+00:00'}));
 assert.equal((await code.check('123456')).grant,newGrant);
 assert.deepEqual({...view.booking.inFlight()},{...kept});
 // The kept request is the booking that may exist: it is resent as first sent, with the grant it carried.
 await view.booking.checkout(FORM,{phone_grant:newGrant});
 const sent=view.checkouts();
 assert.equal(sent.length,3);assert.ok(same(sent[2],sent[0]));assert.equal(sent[2].body.phone_grant,oldGrant);
});

test('K4 field errors: the engine\'s field names pass through as the transport filters them; the module names its own',async()=>{
 const view=page();
 view.engine.next('/api/checkout',refusal(422,'invalid_details',{fields:['phone','birth_date']}));
 assert.deepEqual([...(await failure(view.booking.checkout(FORM))).fields],['phone','birth_date']);
 view.engine.next('/api/checkout',refusal(422,'invalid_details',{fields:['Phone','f'.repeat(33),'birth_place',1,'a','b','c','d','e','f','g','h']}));
 assert.deepEqual([...(await failure(view.booking.checkout(FORM))).fields],['birth_place','a','b','c','d','e','f','g'],'filtered, then at most 8');
 view.engine.next('/api/checkout',refusal(422,'invalid_details',{fields:'phone'}));
 assert.deepEqual([...(await failure(view.booking.checkout(FORM))).fields],[]);
 const before=view.engine.requests.length;
 for(const [form,proof,fields] of [
   [{...FORM,full_name:'N',phone:'9800000456'},{},['full_name','phone']],
   [{...FORM,email:'nila.example.test',starts_at:'2030-03-07 10:00'},{},['email','starts_at']],
   [{...FORM,service_id:SERVICE_ID.toUpperCase(),questions:11,promise:'x'},{},['service_id','questions','promise']],
   [{...FORM,booking_for:'other'},{},['declaration']],
   [{...FORM,declaration:true},{},['declaration']],
   [{...FORM,language:'fr',birth_date:'2030-02-30',birth_time:'25:00'},{},['language','birth_date','birth_time']],
   [{...FORM,person2:{name:'R'}},{},['second_person']],
   [{...FORM,person2:{name:'Ravi Varma',age:30}},{},['second_person']],
   [{...FORM,colour:'blue'},{},['colour']],
   [FORM,{phone_grant:'5'.repeat(64),turnstile_token:'synthetic.turnstile-token'},['proof']],
   [FORM,{phone_grant:'5'.repeat(63)},['proof']],
   [FORM,{email_code:'123456'},['proof']]]){
  const error=await failure(view.booking.checkout(form,proof));
  assert.equal(error.code,'invalid_request');assert.deepEqual([...error.fields],fields,JSON.stringify(fields));
 }
 assert.equal(view.engine.requests.length,before,'nothing was sent for a refused form');
});

// ---- Chunk 04: paying by one route or the visitor's choice (A1, RD-88), the booker and a child's age (B4, RD-79) ----
import {paymentChoice,routePromise,ROUTES,RELATIONS,LANGUAGES} from '../browser/booking/format-3.mjs';
const PROMISE=FORM.promise,OTHER_PROMISE='b'.repeat(64);

test('A1 a provider offering one route asks nothing; one offering both names her default first',()=>{
 assert.deepEqual(paymentChoice({payment:'online'}),{required:false,routes:['online']});
 assert.deepEqual(paymentChoice({payment:'direct'}),{required:false,routes:['direct']});
 assert.deepEqual(paymentChoice({payment:null}),{required:false,routes:[]});
 assert.deepEqual(paymentChoice({payment:'online',payments:['online','direct']}),{required:true,routes:['online','direct']});
 assert.ok(Object.isFrozen(paymentChoice({payment:'online'})));
 for(const bad of [null,[],{payment:'cash'},{payment:'online',payments:['direct','online']},{payment:'online',payments:['online']},
  {payment:'online',payments:['online','online']},{payment:'online',payments:['online','card']},{payment:'online',payments:'online'}])
  assert.throws(()=>paymentChoice(bad),{code:'invalid_response'},JSON.stringify(bad));
 assert.deepEqual([...ROUTES],['online','direct']);
});

test('A1 the promise echoed is the chosen route\'s',()=>{
 assert.equal(routePromise({promise:PROMISE},'online'),PROMISE);
 const both={promise:PROMISE,promises:{online:PROMISE,direct:OTHER_PROMISE}};
 assert.equal(routePromise(both,'direct'),OTHER_PROMISE);
 assert.equal(routePromise(both,'online'),PROMISE);
 for(const [service,route] of [[{promise:PROMISE},'cash'],[{promise:'x'},'online'],[{promise:PROMISE,promises:{online:PROMISE}},'online'],
  [{promise:PROMISE,promises:{online:PROMISE,direct:'x'}},'direct'],[null,'online']])
  assert.throws(()=>routePromise(service,route),{code:'invalid_response'});
});

test('A1/B4 the checkout sends the route and the booker\'s members as given, and checks each',async()=>{
 const view=page();
 view.engine.next('/api/checkout',request=>json(200,{receipt:directReceipt(request.body.request_id),checkout:null}));
 const form={...FORM,booking_for:'other',declaration:true,payment:'direct',booker_name:'Ravi Mehta',relation:'parent',age_years:9,guardian:true,
  language:'hi-Latn'};
 await view.booking.checkout(form,{turnstile_token:'token'});
 const [sent]=view.checkouts();
 assert.deepEqual([sent.body.payment,sent.body.booker_name,sent.body.relation,sent.body.age_years,sent.body.guardian,sent.body.language],
  ['direct','Ravi Mehta','parent',9,true,'hi-Latn']);
 // A form without them sends none (a provider offering one route, a website not asking the age).
 const plainView=page();
 plainView.engine.next('/api/checkout',request=>json(200,launchAnswer(request.body.request_id)));
 await plainView.booking.checkout(FORM);
 const [plain]=plainView.checkouts();
 for(const key of ['payment','booker_name','relation','age_years','guardian'])assert.equal(key in plain.body,false,key);
 const bad=[[{payment:'cash'},'payment'],[{booker_name:'Ravi Mehta'},'booker_name'],[{relation:'parent'},'relation'],[{guardian:true},'guardian'],
  [{booking_for:'other',declaration:true,booker_name:'R'},'booker_name'],[{booking_for:'other',declaration:true,booker_name:'  R '},'booker_name'],
  [{booking_for:'other',declaration:true,booker_name:'Ravi\u0007'},'booker_name'],[{booking_for:'other',declaration:true,relation:'cousin'},'relation'],
  [{booking_for:'other',declaration:true,guardian:false},'guardian'],[{age_years:121},'age_years'],[{age_years:'9'},'age_years'],
  [{age_years:9.5},'age_years'],[{language:'hi-latn'},'language']];
 for(const [changes,field] of bad){
  const error=await failure(page().booking.checkout({...FORM,...changes}));
  assert.equal(error.code,'invalid_request',field);assert.deepEqual(error.fields,[field],field);
 }
 assert.deepEqual([...RELATIONS],['parent','child','spouse','sibling','other_family','friend','ward']);
 assert.deepEqual([...LANGUAGES],['en','hi','hi-Latn']);
});

test('chunk 04: the visitor\'s words for the new codes, and none for the per-number limit any more', async () => {
 const {messageFor}=await import('../browser/booking/messages.mjs');
 const words={
  payment_choice_required:'Choose how you want to pay.',
  guardian_required:'A parent or guardian must book for a child and agree.',
  // Lane K's lookup by code and the private link (build map 11 §13 row K-6).
  lookup_unavailable:'We cannot send a code right now. Use the link in your confirmation, or call us.',
  lookup_expired:'Please ask for a new code to see your bookings.',
  link_unavailable:'This link no longer opens a booking. Ask for a code to see your bookings.',
  lookup_by_code:'Find your booking with a one-time code.',
 };
 for(const [code,text] of Object.entries(words))assert.equal(messageFor(new Format3Error(code,{status:422})),text,code);
 // RD-80 (RD-89 once written): `direct_limit_reached` has no words of its own; it reads as any unknown code.
 assert.equal(messageFor(new Format3Error('direct_limit_reached',{status:409})),messageFor(new Format3Error('no_such_code')));
});
