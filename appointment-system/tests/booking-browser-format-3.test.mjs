// The version 1/2-shaped controller's own journeys replayed against a settings format 3 engine (its policy answer carrying
// the public read as `read`, ruling W-R1) (plan chunk 02 section 7; format 3 only since 073, plan chunk 03 section 8.1): the
// one-provider shape (paid online, Google Meet) and the clinic's shape (two doctors, paid at the consultation, Cloudflare's
// token), the chosen meeting kind and the numbered receipt. The engine is scripted in exactly its format 3 answers; the
// state the websites read keeps its version 1/2 shape.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingController} from '../browser/booking/controller.mjs';
import {createReceiptStore} from '../browser/booking/credentials.mjs';
import {createReceiptFacts,createReceiptFields} from '../browser/booking/receipt-fields.mjs';
import {createBookingAPI,format3Policy,checkedPolicy,checkedAvailability,checkedReceipt,checkedReceiptFacts,checkedCheckout,
 rejectedWithoutBooking3,meetingChoices,isFormat3Receipt} from '../browser/booking/protocol.mjs';
import {createBookingBrowser,createUseBooking} from '../browser/booking/index.mjs';
import {RequestError} from '../browser/transport.mjs';
import {installation_id,epoch,now,starts,ends,PROMISE,REVISION,location,answer,service,provider,read,clinicRead,day,receipt,paid,
 direct,launch,engine,refuse} from './booking-browser-format-3-fixture.mjs';
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const settle=async()=>{for(let i=0;i<6;i++)await tick();};

async function fixture({body=read(),policy=answer(),routes={},environment='test',language,saved=false}={}){
 const values=new Map(),storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
 const receipts=createReceiptStore({installation_id,environment:'test'});
 if(saved)receipts.prepareReceipt(storage,policy);
 let state=null;
 const scripted=engine({'/api/booking-policy':()=>structuredClone({...policy,read:body}),
  '/api/availability':({path})=>{const url=new URL(path,'https://fixture.invalid'),asked={service_id:url.searchParams.get('service_id'),
   day:url.searchParams.get('day'),questions:Number(url.searchParams.get('questions'))};
   const owner=body.providers.find(item=>item.services.some(row=>row.id===asked.service_id));
   return day(asked,{provider:owner.id,promise:owner.services.find(row=>row.id===asked.service_id).promise});},
  '/api/checkout-context':()=>({ready:true}),
  '/api/checkout':({body:sent})=>sent.turnstile_token!==undefined || owner(body,sent.service_id).payment==='direct'
   ?{receipt:direct(sent.request_id,{resource_id:owner(body,sent.service_id).id,resource_name:owner(body,sent.service_id).names.en,service_id:sent.service_id}),checkout:null}
   :launch(sent.request_id),
  '/api/checkout/status':({body:sent})=>state?.(sent.request_id) ?? receipt(sent.request_id),
  '/api/checkout/resume':({body:sent})=>launch(sent.request_id),
  ...routes});
 const api=createBookingAPI({fetcher:scripted.fetcher,language});
 let product={enabled:true,verified:true,checking:false,retained_on_epoch:epoch,foreground_revision:0,activation_epoch:epoch},notifyProduct,poll,callbacks,opened=0;
 const payment={load:async()=>{},open:(_launch,c)=>{opened++;callbacks=c;return()=>{};},
  rememberAndSubmit:async(c,signed,order)=>{scripted.calls.push({path:'payment-reference',c,signed,order});return {receipt:paid(c.request_id)};}};
 const controller=createBookingController({api,receipts,storage:()=>storage,payment,environment,clock:()=>now,
  product:{getSnapshot:()=>product,subscribe:fn=>{notifyProduct=fn;return()=>{};}},interval:fn=>{poll=fn;return 1;},clearInterval:()=>{},
  documentObject:{visibilityState:'visible'}});
 controller.start();await settle();
 return {controller,calls:scripted.calls,values,receipts,storage,poll:()=>poll(),opened:()=>opened,callback:()=>callbacks,
  status:value=>{state=value;},sent:path=>scripted.calls.filter(call=>call.path===path),
  mode:enabled=>{product={...product,enabled,verified:true,checking:false,retained_on_epoch:enabled?epoch:null};notifyProduct();},
  draft:()=>{controller.details('full_name','Synthetic Visitor');controller.details('phone','9876543210');
   controller.edit('slot',controller.getSnapshot().slots[0]);controller.acknowledge(true);}};
}
const owner=(body,id)=>body.providers.find(item=>item.services.some(row=>row.id===id));
const only=(calls,path)=>calls.filter(call=>call.path===path);

test('one provider paid online: the policy and the read fold into the version 1/2 state the pages read',async()=>{
 const f=await fixture(),s=f.controller.getSnapshot();
 try{
  assert.deepEqual(only(f.calls,'/api/booking-policy').length,1);assert.equal(only(f.calls,'/api/public-read').length,0);
  assert.equal(s.policy.policy.version,3);assert.equal(s.policy.quote_version,REVISION);
  assert.deepEqual(s.policy.policy.services.map(row=>[row.id,row.name,row.enabled,row.pricing.amount_paise,row.resource_id,row.payment]),
   [['consultation','Consultation',true,210000,'kavya','online']]);
  assert.deepEqual(s.policy.policy.resources,[{id:'kavya',name:'Kavya Rao',weekly_windows:[]}]);
  assert.equal(s.service,'consultation');assert.equal(s.payment_method,'online');assert.equal(s.meeting,'');
  assert.equal(s.slotsStatus,'ready');assert.deepEqual(s.slots,[{starts_at:starts,ends_at:ends}]);
  assert.deepEqual([s.quote.amount_paise,s.quote.currency,s.quote.quote_version,s.quote.resource_name,s.quote.duration_minutes],
   [210000,'INR',PROMISE,'Kavya Rao',30]);
  // The availability request is the version 1/2 one; only the answer differs.
  assert.match(only(f.calls,'/api/availability?service_id=consultation&day=2026-10-03&questions=1')[0].path,/day=2026-10-03/);
 }finally{f.controller.stop();}
});

test('the online checkout sends the format 3 body, nothing typed is stored, and the paid receipt carries her number',async()=>{
 const f=await fixture();
 try{
  f.draft();f.controller.details('email','Visitor@example.net');f.controller.acknowledge(true);
  await f.controller.checkout();assert.equal(f.opened(),1);
  const sent=only(f.calls,'/api/checkout')[0];
  assert.deepEqual(Object.keys(sent.body).sort(),['birth_date','birth_place','birth_time','booking_for','email','full_name','language',
   'normalization_version','notes','phone','promise','questions','request_id','service_id','starts_at']);
  assert.deepEqual([sent.body.promise,sent.body.phone,sent.body.email,sent.body.booking_for,sent.body.language,sent.body.normalization_version],
   [PROMISE,'+919876543210','Visitor@example.net','self','en',3]);
  assert.equal(sent.headers['X-Booking-Receipt'],f.controller.getSnapshot().credential.secret);
  assert.equal([...f.values.values()].some(value=>value.includes('Visitor') || value.includes('9876543210')),false);
  assert.equal(f.controller.getSnapshot().receipt.booking_number,'40000001');assert.equal(f.controller.getSnapshot().phase,'payment');
  await f.callback().onSuccess({razorpay_order_id:'order_fixture',razorpay_payment_id:'pay_fixture',razorpay_signature:'a'.repeat(64)});
  const r=f.controller.getSnapshot().receipt;
  assert.deepEqual([r.appointment_state,r.receipt_number,r.paid_at!==null,isFormat3Receipt(r)],['confirmed','KR/26-27/0001',true,true]);
  // A confirmed Meet booking still waiting for its link keeps being checked; the same with a link ready stops.
  f.status(id=>paid(id,{meeting_state:'ready',meet_url:'https://meet.google.com/abc-defg-hij'}));
  f.poll();await settle();assert.equal(f.controller.getSnapshot().receipt.meet_url,'https://meet.google.com/abc-defg-hij');
  const n=f.calls.length;f.poll();await settle();assert.equal(f.calls.length,n);
 }finally{f.controller.stop();}
});

test('the page\'s language names the services and goes with the booking; Hindi is sent as hi',async()=>{
 const f=await fixture({language:'hi'});
 try{
  assert.equal(f.controller.getSnapshot().policy.policy.services[0].name,'परामर्श');
  f.draft();await f.controller.checkout();assert.equal(only(f.calls,'/api/checkout')[0].body.language,'hi');
 }finally{f.controller.stop();}
 // A language the document does not hold falls back to its first one; a document in neither booking language books in English.
 const policy=format3Policy(answer(),read({site:{languages:['ta']},providers:[provider('kavya',{names:{ta:'கவ்யா'},services:[service('consultation',{names:{ta:'ஆலோசனை'}})]})]}),{language:'hi'});
 assert.deepEqual([policy.policy.language,policy.policy.services[0].name],['ta','ஆலோசனை']);
 assert.throws(()=>createBookingAPI({fetcher:async()=>{},language:'Hindi'}),{code:'invalid_configuration'});
 assert.throws(()=>createBookingAPI({fetcher:async()=>{},read:'not a function'}),{code:'invalid_configuration'});
});

test('a lost checkout answer keeps the exact request; the explicit retry resends it byte for byte',async()=>{
 let failed=false;
 const f=await fixture({routes:{'/api/checkout':({body})=>{if(!failed){failed=true;return refuse(503,'temporarily_unavailable');}return launch(body.request_id);}}});
 try{
  f.draft();await f.controller.checkout();
  const s=f.controller.getSnapshot();assert.ok(s.credential);assert.equal(f.controller.canRetryOriginal(),true);assert.equal(s.receipt,null);
  f.controller.details('full_name','Changed');assert.equal(f.controller.getSnapshot().details.full_name,'Synthetic Visitor');
  await f.controller.retryOriginal();
  const sent=only(f.calls,'/api/checkout');assert.equal(sent.length,2);assert.deepEqual(sent[0].body,sent[1].body);
  assert.equal(f.opened(),1);
 }finally{f.controller.stop();}
});

test('refusals after the engine\'s repeat check release the saved access; ones before it only while the outcome was never unknown',async()=>{
 // Chunk 04: `direct_limit_reached` left with the per-number limit (RD-89); the route's and the guardian's refusals joined.
 for(const code of ['promise_changed','time_unavailable','payment_choice_required','guardian_required','turnstile_required','meeting_unavailable','checkout_in_progress']){
  const f=await fixture({routes:{'/api/checkout':()=>refuse(409,code)}});
  try{f.draft();await f.controller.checkout();const s=f.controller.getSnapshot();
   assert.equal(s.credential,null,code);assert.equal(f.values.size,0,code);assert.equal(s.phase,'draft',code);
  }finally{f.controller.stop();}
 }
 // Before the repeat check (the visitor-address limit): definite on a fresh request id ...
 const first=await fixture({routes:{'/api/checkout':()=>refuse(429,'please_wait',{'retry-after':'30'})}});
 try{first.draft();await first.controller.checkout();assert.equal(first.controller.getSnapshot().credential,null);}finally{first.controller.stop();}
 // ... but kept once the same request id had an unknown outcome, because the lost request may have booked.
 let round=0;
 const kept=await fixture({routes:{'/api/checkout':()=>++round===1?refuse(503,'temporarily_unavailable'):refuse(422,'invalid_request')}});
 try{
  kept.draft();await kept.controller.checkout();await kept.controller.retryOriginal();
  assert.ok(kept.controller.getSnapshot().credential);assert.equal(kept.values.size,1);assert.equal(kept.controller.canRetryOriginal(),true);
 }finally{kept.controller.stop();}
 assert.equal(rejectedWithoutBooking3(new RequestError('page_unavailable',{status:404}),false),false);
 assert.equal(rejectedWithoutBooking3(new RequestError('request_conflict',{status:409}),false),true);
 assert.equal(rejectedWithoutBooking3(new RequestError('request_conflict',{status:409}),true),false);
 assert.equal(rejectedWithoutBooking3(new RequestError('promise_changed'),false),false,'no answer is never a refusal');
 assert.equal(rejectedWithoutBooking3(Error('promise_changed'),false),false);
});

test('a changed promise reads the policy and the times again; the next checkout echoes the new promise with a new request id',async()=>{
 let promise=PROMISE;const body=read();
 const f=await fixture({body,routes:{'/api/availability':({path})=>{const url=new URL(path,'https://x.invalid');
   return day({service_id:url.searchParams.get('service_id'),day:url.searchParams.get('day'),questions:1},{promise,amount:220000});},
  '/api/checkout':({body:sent})=>sent.promise===PROMISE?refuse(409,'promise_changed'):launch(sent.request_id,{amount_paise:220000})}});
 try{
  f.draft();promise='f'.repeat(64);await f.controller.checkout();await settle();
  const s=f.controller.getSnapshot();
  assert.equal(s.credential,null);assert.equal(s.quote.quote_version,promise);assert.equal(s.quote.amount_paise,220000);assert.equal(s.ack,false);
  assert.equal(only(f.calls,'/api/booking-policy').length,2);
  f.controller.edit('slot',s.slots[0]);f.controller.acknowledge(true);
  await assert.doesNotReject(f.controller.checkout());
  const sent=only(f.calls,'/api/checkout');assert.equal(sent[1].body.promise,promise);assert.notEqual(sent[0].body.request_id,sent[1].body.request_id);
 }finally{f.controller.stop();}
});

test('a reloaded saved booking is checked by status without a context or a new booking; resume relaunches a test order',async()=>{
 const f=await fixture({saved:true});
 try{
  assert.equal(f.controller.getSnapshot().receipt.appointment_state,'held');
  f.status(id=>receipt(id,{next_actions:['check_status','resume_payment']}));await f.controller.check();
  await f.controller.resume();assert.equal(f.opened(),1);
  assert.equal(only(f.calls,'/api/checkout-context').length,0);assert.equal(only(f.calls,'/api/checkout').length,0);
 }finally{f.controller.stop();}
});

test('a live key is taken only on a production installation and must match the order\'s own mode',async()=>{
 const id='5d0b8b52-6d1a-4f0e-9c38-0d8f2b4f7a11';
 assert.equal(checkedCheckout(launch(id),id,{environment:'test'}).checkout.mode,'test');
 assert.equal(checkedCheckout(launch(id,{key_id:'rzp_live_fake',mode:'live'}),id,{environment:'production'}).checkout.mode,'live');
 for(const [changes,environment] of [[{key_id:'rzp_live_fake',mode:'live'},'test'],[{key_id:'rzp_live_fake',mode:'test'},'production'],
  [{mode:'live'},'production'],[{amount_paise:1},'test'],[{currency:'USD'},'test'],[{order_id:'bad'},'test'],[{extra:true},'test'],
  [{email_optional:'yes'},'test']])
  assert.throws(()=>checkedCheckout(launch(id,changes),id,{environment}),{code:'invalid_response'},JSON.stringify(changes));
 assert.equal(checkedCheckout({...launch(id),checkout:{...launch(id).checkout,email_optional:true}},id,{environment:'test'}).checkout.email_optional,true);
 // A launch on a receipt that cannot be paid now, a direct receipt with a launch or a wait, an unknown key: refused.
 assert.throws(()=>checkedCheckout({receipt:receipt(id,{next_actions:['check_status']}),checkout:launch(id).checkout},id,{environment:'test'}));
 assert.throws(()=>checkedCheckout({receipt:direct(id),checkout:launch(id).checkout},id,{environment:'test'}));
 assert.throws(()=>checkedCheckout({receipt:direct(id),checkout:null,retry_after:15},id,{environment:'test'}));
 assert.throws(()=>checkedCheckout({receipt:direct(id),checkout:null,extra:1},id,{environment:'test'}));
 assert.throws(()=>checkedCheckout({receipt:direct(id)},id,{environment:'test'}));
 assert.throws(()=>checkedCheckout({receipt:receipt(id),checkout:launch(id).checkout,retry_after:15},id,{environment:'test'}));
 assert.equal(checkedCheckout({receipt:receipt(id),checkout:null,retry_after:15},id,{environment:'test'}).retry_after,15);
 assert.equal(checkedCheckout({receipt:direct(id),checkout:null},id).checkout,null);
});

test('the clinic\'s shape: the doctor\'s route is the method, Cloudflare\'s token is asked for first and sent, no payment window opens',async()=>{
 const f=await fixture({body:clinicRead()});
 try{
  const s=f.controller.getSnapshot();
  assert.deepEqual(s.policy.policy.services.map(row=>[row.id,row.resource_id,row.payment,row.location.name]),
   [['first-visit','doctor-a','direct','Synthetic clinic'],['second-visit','doctor-b','direct','Synthetic clinic']]);
  assert.deepEqual(s.policy.policy.payment_methods,['direct']);assert.deepEqual(s.policy.payment_availability,{direct:{available:true,reason:null}});
  assert.equal(s.payment_method,'direct');f.controller.edit('payment_method','online');assert.equal(f.controller.getSnapshot().payment_method,'direct');
  f.draft();await f.controller.checkout();
  assert.equal(f.controller.getSnapshot().error.length>0,true);assert.equal(only(f.calls,'/api/checkout').length,0);
  assert.equal(only(f.calls,'/api/checkout-context').length,0);assert.equal(f.values.size,0);
  // The token neither resets the acknowledgement nor counts as typed details.
  f.controller.details('turnstile_token','x'.repeat(2049));assert.equal(f.controller.getSnapshot().details.turnstile_token,'');
  f.controller.details('turnstile_token','synthetic-token');assert.equal(f.controller.getSnapshot().ack,true);
  await f.controller.checkout();
  const sent=only(f.calls,'/api/checkout')[0].body;
  assert.equal(sent.turnstile_token,'synthetic-token');assert.equal(sent.payment_method,undefined);assert.equal(sent.quote_version,undefined);
  const r=f.controller.getSnapshot().receipt;
  assert.deepEqual([r.appointment_state,r.payment_method,r.payment_state,r.amount_due_paise,r.receipt_number],['confirmed','direct','due_to_provider',210000,null]);
  assert.equal(f.opened(),0);
  // Confirmed in person: no more automatic checks, and resume never applies.
  const n=f.calls.length;f.poll();await settle();await f.controller.resume();assert.equal(f.calls.length,n);
 }finally{f.controller.stop();}
});

test('the clinic\'s shape: changing doctor clears the time and asks her own times; a definite refusal asks for a fresh token',async()=>{
 const f=await fixture({body:clinicRead(),routes:{'/api/checkout':()=>refuse(409,'turnstile_required')}});
 try{
  f.draft();f.controller.edit('service','second-visit');
  assert.equal(f.controller.getSnapshot().slot,null);await settle();
  assert.deepEqual([f.controller.getSnapshot().quote.resource_id,f.controller.getSnapshot().quote.resource_name,f.controller.getSnapshot().quote.quote_version],
   ['doctor-b','Doctor B','e'.repeat(64)]);
  f.controller.details('turnstile_token','used-token');f.controller.edit('slot',f.controller.getSnapshot().slots[0]);f.controller.acknowledge(true);
  await f.controller.checkout();
  assert.equal(f.controller.getSnapshot().details.turnstile_token,'');assert.equal(f.controller.getSnapshot().credential,null);
  assert.equal(only(f.calls,'/api/checkout')[0].body.service_id,'second-visit');
 }finally{f.controller.stop();}
});

test('services this interface cannot book are listed but not offered',()=>{
 const code=format3Policy(answer(),clinicRead({site:{phone_code:true}}));
 assert.deepEqual(code.policy.services.map(row=>row.enabled),[false,false]);assert.equal(code.payment_availability.direct.available,false);
 assert.equal(code.payment_availability.direct.reason,'temporarily_unavailable');
 const pair=format3Policy(answer(),read({providers:[provider('kavya',{services:[service('pair',{preparation:['birth_date','second_person']})]})]}));
 assert.deepEqual([pair.policy.services[0].enabled,pair.policy.services[0].required_preparation],[false,['birth_date']]);
 const closed=format3Policy(answer(),read({providers:[provider('kavya',{booking:false,payment:null})]}));
 assert.deepEqual([closed.policy.services[0].enabled,closed.policy.payment_methods,closed.payment_availability],[false,[],{}]);
 assert.equal(format3Policy(answer(),read({site:{booking:false}})).policy.services[0].enabled,false);
 assert.equal(format3Policy(answer(),read({providers:[]})).policy.services.length,0);
 // Nothing is booked without a service: no checkout is offered.
});

test('a service offering several kinds asks for one; the choice travels as meeting; one kind sends none',async()=>{
 const kinds=[{kind:'google_meet',bookable:false},{kind:'phone',bookable:true},{kind:'in_person',bookable:true}];
 const body=read({providers:[provider('kavya',{services:[service('consultation',{meetings:kinds,location}),service('call',{meetings:[{kind:'phone',bookable:true}],promise:'a'.repeat(64)})]})]});
 const f=await fixture({body});
 try{
  assert.deepEqual(meetingChoices(f.controller.getSnapshot().policy.policy.services[0]),['phone','in_person']);
  assert.equal(f.controller.getSnapshot().meeting,'');
  f.draft();await f.controller.checkout();assert.equal(only(f.calls,'/api/checkout').length,0);assert.ok(f.controller.getSnapshot().error);
  for(const value of ['google_meet','internal','video',3])f.controller.edit('meeting',value);
  assert.equal(f.controller.getSnapshot().meeting,'');
  f.controller.edit('meeting','phone');assert.equal(f.controller.getSnapshot().ack,false);f.controller.edit('meeting','phone');
  f.controller.acknowledge(true);await f.controller.checkout();
  assert.equal(only(f.calls,'/api/checkout')[0].body.meeting,'phone');
 }finally{f.controller.stop();}
 const one=await fixture({body});
 try{
  one.controller.edit('service','call');await settle();assert.equal(one.controller.getSnapshot().meeting,'');
  one.draft();await one.controller.checkout();assert.equal(only(one.calls,'/api/checkout')[0].body.meeting,undefined);
  assert.equal(only(one.calls,'/api/checkout')[0].body.promise,'a'.repeat(64));
 }finally{one.controller.stop();}
 // A single bookable kind among several is chosen for the visitor.
 assert.equal(meetingChoices({meetings:[{kind:'phone',bookable:true},{kind:'google_meet',bookable:false}]}).length,1);
 const lone=await fixture({body:read({providers:[provider('kavya',{services:[service('consultation',{meetings:[{kind:'phone',bookable:true},{kind:'google_meet',bookable:false}]})]})]})});
 try{assert.equal(lone.controller.getSnapshot().meeting,'phone');}finally{lone.controller.stop();}
 // None bookable: the service is not offered.
 assert.equal(format3Policy(answer(),read({providers:[provider('kavya',{services:[service('consultation',{meetings:[{kind:'phone',bookable:false}]})]})]})).policy.services[0].enabled,false);
});

// The receipt's `meeting_mode` names the chosen kind (gains section 2); format-3.mjs checks the receipt facts and
// accepts `phone` there (build map section 15, row G1-W (a)).
test('a booking by phone, paid and confirmed, has no link to wait for, so the automatic checks stop',async()=>{
 const body=read({providers:[provider('kavya',{services:[service('consultation',{meetings:[{kind:'google_meet',bookable:true},{kind:'phone',bookable:true}]})]})]});
 const f=await fixture({body,routes:{'/api/checkout/status':({body:sent})=>paid(sent.request_id,{meeting_mode:'phone',meeting_state:'not_created'})}});
 try{
  f.controller.edit('meeting','phone');f.draft();await f.controller.checkout();
  await f.callback().onSuccess({razorpay_order_id:'order_fixture',razorpay_payment_id:'pay_fixture',razorpay_signature:'a'.repeat(64)});
  await f.controller.check();assert.equal(f.controller.getSnapshot().receipt.meeting_mode,'phone');
  const n=f.calls.length;f.poll();await settle();assert.equal(f.calls.length,n);
 }finally{f.controller.stop();}
});

test('booking OFF closes checkout under format 3 exactly as before',async()=>{
 const f=await fixture();
 try{f.draft();f.mode(false);await f.controller.checkout();assert.equal(only(f.calls,'/api/checkout').length,0);}finally{f.controller.stop();}
});

test('the policy fold and the day answer refuse what they cannot trust',()=>{
 const good=format3Policy(answer(),read());assert.equal(checkedPolicy(good),good);
 for(const [a,r] of [[{...answer(),extra:1},read()],[{...answer(),settings_version:2},read()],[{...answer(),receipt_access:{version:2,key_id:'x'}},read()],
  [{...answer(),required_contacts:['fax']},read()],[{...answer(),booking_verification:{email:true}},read()],
  [answer(),{...read(),contract:2}],[answer(),{...read(),revision:'x'}],[answer(),read({site:{timezone:'Mars/Base'}})],
  [answer(),read({site:{languages:[]}})],[answer(),read({site:{meeting:'phone'}})],[answer(),read({site:{location:{...location,maps_url:'javascript:x'}}})],
  [answer(),read({providers:[provider('Bad id')]})],[answer(),read({providers:[provider('kavya',{names:{}})]})],
  [answer(),read({providers:[provider('kavya',{payment:'cash'})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{duration_minutes:31})]})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{pricing:{kind:'fixed',amount_paise:1,maximum_questions:2}})]})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{preparation:['shoe_size']})]})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{promise:'short'})]})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{meetings:[]})]})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{meetings:[{kind:'phone',bookable:true},{kind:'phone',bookable:true}]})]})]})],
  [answer(),read({providers:[provider('kavya',{services:[service('consultation',{meetings:[{kind:'internal',bookable:true}]})]})]})],
  [answer(),read({providers:[provider('a'),provider('b')]})]])
  assert.throws(()=>format3Policy(a,r),{code:'invalid_response'});
 assert.throws(()=>checkedPolicy({...good,quote_version:'x'}));
 assert.throws(()=>checkedPolicy({...good,policy:{...good.policy,services:[{...good.policy.services[0],resource_id:'nobody'}]}}));
 // An offered service always has a route (the fold lists one without as not offered).
 assert.throws(()=>checkedPolicy({...good,policy:{...good.policy,services:[{...good.policy.services[0],payment:null}]}}),{code:'invalid_response'});
 const closed={...good,policy:{...good.policy,services:[{...good.policy.services[0],payment:null,enabled:false}]}};assert.equal(checkedPolicy(closed),closed);
 const context={service:'consultation',day:'2026-10-03',questions:1,policy:good},asked={service_id:'consultation',day:'2026-10-03',questions:1};
 assert.equal(checkedAvailability(day(asked),context).service.quote_version,PROMISE);
 for(const changes of [{provider:'someone-else'},{slots:[{starts_at:starts,ends_at:starts}]}])
  assert.throws(()=>checkedAvailability(day(asked,changes),context));
 const other=day(asked);other.service.timezone='Europe/London';assert.throws(()=>checkedAvailability(other,context));
 const longer=day(asked);longer.service.duration_minutes=45;longer.slots=[];longer.day='full';assert.throws(()=>checkedAvailability(longer,context));
 assert.throws(()=>checkedAvailability(day(asked),{...context,service:'unknown'}));
 assert.throws(()=>checkedAvailability(day(asked),{...context,questions:2}));
});

test('format 3 receipts: checked key by key, lookup facts without actions, and version 1/2 receipts unchanged',()=>{
 const id='5d0b8b52-6d1a-4f0e-9c38-0d8f2b4f7a11';
 assert.equal(checkedReceipt(paid(id),id).receipt_number,'KR/26-27/0001');
 assert.equal(checkedReceipt({...paid(id),email_copy:{}},id).email_copy,undefined);
 for(const changes of [{receipt_number:'XX/26-27/0001'},{booking_number:'123'},{next_actions:['pay_twice']},{payment_method:'cash'}])
  assert.throws(()=>checkedReceipt(paid(id,changes),id));
 const facts={...paid(id)};delete facts.next_actions;delete facts.customer_message_code;
 assert.equal(checkedReceiptFacts(facts,id).booking_number,'40000001');
 assert.equal(isFormat3Receipt(null),false);assert.equal(isFormat3Receipt({}),false);
});

test('the receipt facts draw a format 3 booking: its numbers, her route and the chosen kind',()=>{
 const React={Fragment:'fragment',createElement:(tag,props,...children)=>typeof tag==='function'?tag({...props,children}):({tag,props,children})};
 const render=createReceiptFacts(React),id='5d0b8b52-6d1a-4f0e-9c38-0d8f2b4f7a11',text=value=>JSON.stringify(render({receipt:value}));
 const online=text(paid(id));
 for(const value of ['Booking number','40000001','Receipt number','KR/26-27/0001','Kavya Rao','Payment recorded','Online','Duration'])assert.ok(online.includes(value),value);
 for(const value of ['Doctor','Confirmation email','Meeting-details email'])assert.ok(!online.includes(value),value);
 const clinic=text(direct(id));
 for(const value of ['Pay at the consultation','Amount to pay','Pay at the clinic desk.','1 Test Road','Place'])assert.ok(clinic.includes(value),value);
 for(const value of ['Receipt number','Payment recorded','Duration'])assert.ok(!clinic.includes(value),value);
 assert.ok(text(paid(id,{meeting_mode:'phone'})).includes('You will be called on your mobile number at the booked time.'));
 assert.ok(text(paid(id,{meeting_state:'ready',meet_url:'https://meet.google.com/abc-defg-hij'})).includes('Open Google Meet'));
 assert.ok(text(paid(id,{meeting_mode:'internal'})).includes('Contact the practice'));
 assert.ok(text(paid(id,{meeting_state:'needs_attention'})).includes('needs attention'));
 assert.ok(text(receipt(id)).includes('available after confirmation'));
 assert.ok(text(paid(id)).includes('being prepared'));
 assert.ok(text(direct(id,{direct_note:{hi:'काउंटर पर'}})).includes('काउंटर पर'));
 assert.ok(JSON.stringify(render({receipt:direct(id),stale:true})).includes('current location'));
 assert.ok(JSON.stringify(render({receipt:paid(id),stale:true})).includes('current meeting details'));
});

test('the receipt fields show a format 3 booking without the email-copy or PDF actions',()=>{
 const hooks={useRef:value=>({current:value}),useEffect:()=>{},useState:value=>[value,()=>{}],useSyncExternalStore:(_s,get)=>get(),useId:()=>'id'};
 const React={...hooks,Fragment:'fragment',createElement:(tag,props,...children)=>typeof tag==='function'?tag({...props,children}):({tag,props,children})};
 const product={getSnapshot:()=>({enabled:true,verified:true,checking:false,activation_epoch:epoch}),subscribe:()=>()=>{}};
 const Fields=createReceiptFields(React,{browser:{api:async()=>{},product},brand:{},loadPDF:async()=>{}});
 const id='5d0b8b52-6d1a-4f0e-9c38-0d8f2b4f7a11';
 const tree=JSON.stringify(Fields({flow:{state:{receipt:paid(id),credential:{request_id:id,secret:'s'}},updateReceipt:()=>{}}}));
 assert.ok(tree.includes('Your appointment is confirmed'));assert.ok(tree.includes('KR/26-27/0001'));
 for(const value of ['Email appointment details','Download appointment PDF','Check the latest booking status'])assert.ok(!tree.includes(value),value);
});

test('createBookingAPI folds the read the policy answer carries; the browser never calls the read',async()=>{
 const v1={policy:{version:1},quote_version:'a'.repeat(64)};
 let s=engine({'/api/booking-policy':()=>v1});
 // Since 073 a version 1/2 answer is no longer passed through: it is refused as booking off, after one request
 // (tests/booking-browser.test.mjs, "a version 1 or 2 policy during the move").
 await assert.rejects(createBookingAPI({fetcher:s.fetcher})('/api/booking-policy'),{code:'booking_unavailable'});assert.equal(s.calls.length,1);
 // The format 3 answer carries `read` (065, ruling W-R1); one request, and `read` is not kept beside the folded policy.
 s=engine({'/api/booking-policy':()=>({...answer(),read:read()})});let asked=0;
 const page=async()=>{asked++;return read({site:{languages:['hi']}});};
 const folded=await createBookingAPI({fetcher:s.fetcher,read:page})('/api/booking-policy');
 assert.deepEqual([folded.policy.version,folded.quote_version,folded.read,asked,s.calls.length],[3,REVISION,undefined,0,1]);
 // Only an answer without one uses the page's own read; with neither nothing is guessed.
 s=engine({'/api/booking-policy':()=>answer()});
 const held=await createBookingAPI({fetcher:s.fetcher,read:async({signal})=>{asked++;assert.ok(signal===undefined || signal instanceof AbortSignal);return read();}})('/api/booking-policy');
 assert.deepEqual([held.quote_version,asked,s.calls.length],[REVISION,1,1]);
 await assert.rejects(createBookingAPI({fetcher:s.fetcher})('/api/booking-policy'),{code:'invalid_response'});
 for(const carried of [null,{...read(),contract:2}])
  await assert.rejects(createBookingAPI({fetcher:engine({'/api/booking-policy':()=>({...answer(),read:carried})}).fetcher})('/api/booking-policy'),{code:'invalid_response'});
 // The read's own address is on no allowed list.
 await assert.rejects(createBookingAPI({fetcher:s.fetcher})('/api/public-read'),{code:'invalid_request'});
 // A policy answer as large as the largest read (131,072 bytes) is taken; other answers keep their limit.
 const large=read();large.providers[0].hours=Array.from({length:1500},(_,i)=>({weekday:i%7,start:'10:00',end:'12:00'}));
 assert.ok(JSON.stringify(large).length>65536);
 s=engine({'/api/booking-policy':()=>({...answer(),read:large}),'/api/checkout-context':()=>({ready:true,padding:'x'.repeat(70000)})});
 assert.equal((await createBookingAPI({fetcher:s.fetcher})('/api/booking-policy')).policy.version,3);
 await assert.rejects(createBookingAPI({fetcher:s.fetcher})('/api/checkout-context',{body:{}}),{code:'invalid_response'});
 // Other answers pass through untouched, as before.
 s=engine({'/api/checkout-context':()=>({ready:true})});
 assert.deepEqual(await createBookingAPI({fetcher:s.fetcher})('/api/checkout-context',{body:{}}),{ready:true});
});

test('createBookingBrowser and useBooking carry the format 3 state, the chosen kind and the token through dispatch',async()=>{
 const kinds=[{kind:'phone',bookable:true},{kind:'in_person',bookable:true}];
 const s=engine({'/api/booking-policy':()=>({...answer(),
  read:read({site:{location},providers:[provider('kavya',{payment:'direct',direct_note:{en:'Pay at the desk.'},services:[service('consultation',{meetings:kinds})]})]})}),
  '/api/availability':({path})=>{const url=new URL(path,'https://x.invalid');return day({service_id:'consultation',day:url.searchParams.get('day'),questions:1});},
  '/api/checkout-context':()=>({ready:true}),'/api/checkout':({body})=>({receipt:direct(body.request_id,{resource_id:'kavya',resource_name:'Kavya Rao',service_id:'consultation',
   direct_note:{en:'Pay at the desk.'}}),checkout:null})});
 const values=new Map(),storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
 const product={getSnapshot:()=>({enabled:true,verified:true,checking:false,activation_epoch:epoch,foreground_revision:0}),subscribe:()=>()=>{}};
 const browser=createBookingBrowser({environment:'test',installation_id,legacy_callbacks:[],legacy_receipts:[],version:1,
  payment:{name:'Synthetic practice',description:'Consultation',color:'#123456'}},{product,storage:()=>storage,fetcher:s.fetcher,language:'en'});
 const controller=browser.controller('');controller.start();await settle();
 try{
  const React={useRef:value=>({current:value}),useSyncExternalStore:(_s,get)=>get(),useEffect:()=>{},useCallback:fn=>fn};
  const hook=createUseBooking(React,{...browser,controller:()=>controller})('');
  hook.dispatch({type:'edit',name:'meeting',value:'in_person'});hook.dispatch({type:'details',name:'turnstile_token',value:'synthetic-token'});
  hook.dispatch({type:'details',name:'full_name',value:'Synthetic Visitor'});hook.dispatch({type:'details',name:'phone',value:'9876543210'});
  hook.dispatch({type:'edit',name:'slot',value:controller.getSnapshot().slots[0]});hook.dispatch({type:'ack',value:true});
  await controller.checkout();
  const sent=s.calls.find(call=>call.path==='/api/checkout').body;
  assert.deepEqual([sent.meeting,sent.turnstile_token,sent.language],['in_person','synthetic-token','en']);
  assert.equal(controller.getSnapshot().receipt.direct_note.en,'Pay at the desk.');
 }finally{controller.stop();}
});

// Build map section 15, T2-1: a regular expression's `test` turns its argument into text, so `null`, `123`, `true` and
// `['tara']` once passed as ids. Every id check of the format 3 modules now asks for a string first (`isId`).
test('every format 3 id check refuses null, numbers, booleans, objects and arrays',async()=>{
 const F3=await import('../browser/booking/format-3.mjs');
 const {createLookup}=await import('../browser/booking/format-3-lookup.mjs');
 const {createInterestSender}=await import('../browser/enquiry/interest.mjs');
 const O=await import('./owed-panel-fixture.mjs');
 const ID='0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f',ROW='7a6b5c4d-3e2f-4a1b-8c9d-0e1f2a3b4c5d',who={full_name:'Nila Varma',phone:'+919800000456'};
 const refused=code=>error=>error instanceof F3.Format3Error && error.code===code;
 const BAD=[null,123,0,true,false,{},[],['tara']];
 assert.deepEqual([F3.isId('tara'),...BAD.map(F3.isId)],[true,...BAD.map(()=>false)]);
 // Valid controls first: each place still takes a string id.
 assert.ok(F3.checkedPromise(O.promiseObject('direct')));F3.checkedReceipt3(O.paidReceipt(ID),ID);
 F3.checkedDayAnswer(O.dayAnswer(),{service_id:O.SERVICE_ID,day:O.TODAY,questions:1});
 const engine=O.createEngine();
 const booking=F3.createFormat3Booking({installation_id:O.INSTALLATION,environment:O.ENVIRONMENT,storage:O.memoryStorage(),fetcher:engine.fetcher});
 const lookup=createLookup({fetcher:engine.fetcher});
 const sender=createInterestSender({installation_id:O.INSTALLATION,environment:O.ENVIRONMENT,storage:O.memoryStorage(),fetcher:engine.fetcher});
 const interest=(changes={})=>({teacher_id:'tara',offer_id:'evening-course',name:'Nila Varma',phone:'+919800000456',email:null,
  topics:['basics'],note:'',consent:true,language:'en',turnstile_token:null,...changes});
 for(const bad of BAD){
  const label=JSON.stringify(bad);
  // Answers: the promise object, the day answer's provider, the receipt, the lookup's list rows.
  for(const key of ['provider_id','service_id'])assert.equal(F3.checkedPromise(O.promiseObject('direct',{[key]:bad})),false,key+' '+label);
  assert.throws(()=>F3.checkedDayAnswer(O.dayAnswer({},data=>{data.service.provider_id=bad;}),{service_id:O.SERVICE_ID,day:O.TODAY,questions:1}),
   refused('invalid_response'),'provider_id '+label);
  for(const key of ['resource_id','service_id']){
   assert.throws(()=>F3.checkedReceipt3(O.paidReceipt(ID,{[key]:bad}),ID),refused('invalid_response'),key+' '+label);
   engine.next('/api/booking/details',O.json(200,{version:1,kind:'list',server_now:O.SERVER_NOW,items:[O.listRow(ROW,{[key]:bad})],next_cursor:null}));
   assert.ok(refused('invalid_response')(await O.failure(lookup.list(who))),'lookup '+key+' '+label);
  }
  // Inputs, refused before any request: free times in both forms, the checkout form, the course interest.
  const sent=engine.requests.length;
  assert.ok(refused('invalid_request')(await O.failure(booking.times({service_id:bad,from:O.TODAY,days:3}))),'times '+label);
  assert.ok(refused('invalid_request')(await O.failure(booking.day({service_id:bad,day:O.TODAY}))),'day '+label);
  const form=await O.failure(booking.checkout({...O.FORM,service_id:bad}));
  assert.ok(refused('invalid_request')(form) && form.fields.includes('service_id'),'checkout '+label);
  for(const [field,ok] of [['teacher_id',true],['offer_id',bad!==null]]){
   if(!ok)continue;const error=await O.failure(sender.send(interest({[field]:bad})));
   assert.ok(refused('invalid_request')(error) && error.fields.includes(field),field+' '+label);
  }
  assert.equal(engine.requests.length,sent,'nothing was sent for '+label);
 }
 // A course interest without an offer still names none (null), as before.
 assert.deepEqual({...await sender.send(interest({offer_id:null,topics:[]}))},{state:'received'});
});

// Chunk 04 (A1, RD-88): a provider offering both routes lists them and each service a promise per route; this interface
// books her default route and names it at checkout (a provider offering one route is sent exactly as before).
test('a provider offering both routes is booked on her default route, named at checkout',async()=>{
 const both=provider('kavya',{payments:['online','direct'],direct_note:{en:'Pay at the visit'},
  services:[service('consultation',{promises:{online:PROMISE,direct:'d'.repeat(64)}})]});
 const f=await fixture({body:read({providers:[both]})});
 try{
  const [folded]=f.controller.getSnapshot().policy.policy.services;
  assert.deepEqual([folded.payment,folded.payments,folded.promise,folded.enabled],['online',['online','direct'],PROMISE,true]);
  f.draft();await f.controller.checkout();
  const [sent]=only(f.calls,'/api/checkout');
  assert.equal(sent.body.payment,'online');
 }finally{f.controller.stop();}
 const one=await fixture();
 try{one.draft();await one.controller.checkout();assert.equal('payment' in only(one.calls,'/api/checkout')[0].body,false);}finally{one.controller.stop();}
});

test('a provider\'s routes and a service\'s promises are checked; Hinglish is a language',()=>{
 const shaped=(providerChanges,serviceChanges={})=>()=>format3Policy(answer(),read({providers:[provider('kavya',{...providerChanges,
  services:[service('consultation',serviceChanges)]})]}));
 for(const changes of [{payments:['direct','online']},{payments:['online']},{payments:['online','cash']},{payments:'online'},
  {payments:['online','online']}])
  assert.throws(shaped(changes),{code:'invalid_response'},JSON.stringify(changes));
 assert.throws(shaped({},{promises:{online:PROMISE,direct:'d'.repeat(64)}}),{code:'invalid_response'},'promises without payments');
 for(const promises of [{online:PROMISE},{online:'d'.repeat(64),direct:PROMISE},{online:PROMISE,direct:'x'}])
  assert.throws(shaped({payments:['online','direct']},{promises}),{code:'invalid_response'},JSON.stringify(promises));
 assert.equal(shaped({payments:['online','direct']},{promises:{online:PROMISE,direct:'d'.repeat(64)}})().policy.services[0].payments.length,2);
 const hinglish=format3Policy(answer(),read({site:{languages:['hi-Latn','en']}}),{language:'en'});
 assert.deepEqual(hinglish.policy.languages,['hi-Latn','en']);
 assert.throws(()=>format3Policy(answer(),read({site:{languages:['hi-latn']}})),{code:'invalid_response'});
});
