// Owed by the format 3 panel session (tests-owed.md B1): every strict check of the four format 3 browser modules — free
// times in the range and the day form, the receipt's invariants, the launch rule, the promise object, and each module's
// answer and input checks. Extends tests/format-3-meeting-kinds.test.mjs (kinds, a phone receipt, the promise's kinds)
// without repeating it. Run from the release folder: node --test tests/owed-panel-checks.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Format3Error,checkedRange,checkedDayAnswer,checkedReceipt3,checkedLaunch,checkedPromise,createFormat3Booking}
 from '../browser/booking/format-3.mjs';
import {createPhoneCode} from '../browser/booking/format-3-phone-code.mjs';
import {createLookup} from '../browser/booking/format-3-lookup.mjs';
import {createInterestSender} from '../browser/enquiry/interest.mjs';
import {INSTALLATION,ENVIRONMENT,PROMISE,TODAY,SERVER_NOW,SERVICE_ID,addDays,dayEntry,rangeAnswer,dayAnswer,receipt,
 paidReceipt,directReceipt,launchAnswer,promiseObject,listRow,createEngine,memoryStorage,json,refusal,failure,FORM}
 from './owed-panel-fixture.mjs';

const ID='0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f';
const refused=code=>error=>error instanceof Format3Error && error.code===code;
const invalidResponse=refused('invalid_response');
const deepFrozen=value=>!value || typeof value!=='object' || (Object.isFrozen(value) && Object.values(value).every(deepFrozen));
const asked={service_id:SERVICE_ID,from:TODAY,days:3,questions:1};
const at=(date,time)=>`${date}T${time}:00+05:30`;

// ---- Free times: the range form (056) ----
test('B1 range: a good answer is accepted whole and frozen at every level',()=>{
 const data=checkedRange(rangeAnswer(),asked);
 assert.equal(data.days.length,3);
 assert.deepEqual(data.days.map(day=>day.date),[TODAY,addDays(TODAY,1),addDays(TODAY,2)]);
 assert.equal(data.days[0].day,'open');
 assert.ok(deepFrozen(data));
});

test('B1 range: the days a check must accept (full without taken, off before her today, passed today)',()=>{
 assert.equal(checkedRange(rangeAnswer({},data=>{data.days[1]=dayEntry(addDays(TODAY,1),{day:'full',free:[],taken:[]});}),asked)
  .days[1].day,'full');
 const before={...asked,from:addDays(TODAY,-1)};
 assert.equal(checkedRange(rangeAnswer({from:before.from},data=>{data.days[0]=dayEntry(before.from,{day:'off'});}),before)
  .days[0].day,'off');
 assert.equal(checkedRange(rangeAnswer({},data=>{data.days[0]=dayEntry(TODAY,{day:'passed'});}),asked).days[0].day,'passed');
});

test('B1 range: every strict check refuses its own fault as invalid_response',()=>{
 const tomorrow=addDays(TODAY,1);
 const cases={
  'settings version 2':data=>{data.settings_version=2;},
  'an extra key':data=>{data.extra=1;},
  'no promise':data=>{delete data.promise;},
  'a promise in upper-case hex':data=>{data.promise='A'.repeat(64);},
  'server_now without its offset':data=>{data.server_now='2030-03-04T03:00:00';},
  'another first date':data=>{data.from=tomorrow;},
  'fewer days than asked':data=>{data.days.pop();},
  'more days than asked':data=>{data.days.push(dayEntry(addDays(TODAY,3)));},
  'dates not consecutive':data=>{data.days[1]=dayEntry(addDays(TODAY,2));},
  'a day with an extra key':data=>{data.days[0].extra=true;},
  'a day without taken':data=>{delete data.days[0].taken;},
  'another service':data=>{data.service.id='tara-second';},
  'other questions':data=>{data.service.questions=2;},
  'a length not in fives':data=>{data.service.duration_minutes=32;},
  'a length under five':data=>{data.service.duration_minutes=0;},
  'no fee':data=>{data.service.amount_paise=0;},
  'an unknown time zone':data=>{data.service.timezone='Nowhere/Nothing';},
  'a service with an extra key':data=>{data.service.name='x';},
  'an unknown day state':data=>{data.days[0].day='closed';},
  'a slot of the wrong length':data=>{data.days[0].slots[0].ends_at=at(TODAY,'10:25');},
  'a slot before server_now':data=>{data.days[0].slots.unshift({starts_at:at(TODAY,'08:00'),ends_at:at(TODAY,'08:30')});},
  'a slot on another date':data=>{data.days[0].slots.push({starts_at:at(tomorrow,'10:00'),ends_at:at(tomorrow,'10:30')});},
  'a slot with an extra key':data=>{data.days[0].slots[0].kind='x';},
  'a naive slot time':data=>{data.days[0].slots[0].starts_at='2030-03-04T10:00:00';},
  'slots out of order':data=>{data.days[0].slots.reverse();},
  'a taken start that is also free':data=>{data.days[0].taken=[data.days[0].slots[0].starts_at];},
  'a taken start before server_now':data=>{data.days[0].taken=[at(TODAY,'08:00')];},
  'a taken start on another date':data=>{data.days[0].taken=[at(tomorrow,'11:00')];},
  'taken out of order':data=>{data.days[1]=dayEntry(tomorrow,{free:['11:30'],taken:['11:00','10:00']});},
  'open without slots':data=>{data.days[1]={date:tomorrow,day:'open',slots:[],taken:[]};},
  'full with slots':data=>{data.days[1].day='full';},
  'off with something taken':data=>{data.days[1]={date:tomorrow,day:'off',slots:[],taken:[at(tomorrow,'11:00')]};},
  'passed with something taken':data=>{data.days[1]={date:tomorrow,day:'passed',slots:[],taken:[at(tomorrow,'11:00')]};},
  'slots not a list':data=>{data.days[0].slots={};},
 };
 for(const [name,change] of Object.entries(cases))
  assert.throws(()=>checkedRange(rangeAnswer({},change),asked),invalidResponse,name);
 // A date before her today must be off: passed or full there is refused.
 const before={...asked,from:addDays(TODAY,-1)};
 for(const day of ['passed','full'])
  assert.throws(()=>checkedRange(rangeAnswer({from:before.from},data=>{data.days[0]={date:before.from,day,slots:[],taken:[]};}),before),
   invalidResponse,day+' before today');
});

test('B1 day form: accepted, and refused when it is not the day asked or not the day form',()=>{
 const day={service_id:SERVICE_ID,day:TODAY,questions:1};
 const data=checkedDayAnswer(dayAnswer(),day);
 assert.equal(data.day,'open');assert.ok(deepFrozen(data));
 const cases={
  'another date':value=>{value.date=addDays(TODAY,1);},
  'the range form\'s key':value=>{value.from=TODAY;},
  'no day state':value=>{delete value.day;},
  'settings version 2':value=>{value.settings_version=2;},
  'open without slots':value=>{value.slots=[];},
  'another service':value=>{value.service.id='tara-second';},
  'a slot of the wrong length':value=>{value.slots[0].ends_at=at(TODAY,'10:45');},
 };
 for(const [name,change] of Object.entries(cases))assert.throws(()=>checkedDayAnswer(dayAnswer({},change),day),invalidResponse,name);
});

test('B1 free times: inputs refused before any request; the exact query strings of both forms',async()=>{
 const engine=createEngine();
 const booking=createFormat3Booking({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 for(const input of [{service_id:'Tara',from:TODAY,days:3},{service_id:SERVICE_ID,from:'2030-02-30',days:3},
   {service_id:SERVICE_ID,from:TODAY,days:0},{service_id:SERVICE_ID,from:TODAY,days:366},{service_id:SERVICE_ID,from:TODAY,days:1.5},
   {service_id:SERVICE_ID,from:TODAY,days:3,questions:0},{service_id:SERVICE_ID,from:TODAY,days:3,questions:11},{}])
  assert.ok(refused('invalid_request')(await failure(booking.times(input))),JSON.stringify(input));
 for(const input of [{service_id:SERVICE_ID,day:'2030-3-4'},{service_id:'-tara',day:TODAY},{service_id:SERVICE_ID,day:TODAY,questions:'1'}])
  assert.ok(refused('invalid_request')(await failure(booking.day(input))),JSON.stringify(input));
 assert.equal(engine.requests.length,0,'nothing was sent for a refused input');
 const range=await booking.times({service_id:SERVICE_ID,from:TODAY,days:3});
 assert.equal(engine.requests[0].path,'/api/availability?service_id=tara-first&from=2030-03-04&days=3&questions=1');
 assert.equal(engine.requests[0].method,'GET');assert.equal(range.days.length,3);
 await booking.day({service_id:SERVICE_ID,day:TODAY,questions:2});
 assert.equal(engine.requests[1].path,'/api/availability?service_id=tara-first&day=2030-03-04&questions=2');
 // 365 days pass the input check (the engine then judges her window).
 engine.next('/api/availability',refusal(422,'invalid_request'));
 assert.ok(refused('invalid_request')(await failure(booking.times({service_id:SERVICE_ID,from:TODAY,days:365}))));
 assert.equal(engine.requests.length,3);
 // A wrong answer through the call is invalid_response, as the checker says.
 engine.next('/api/availability',json(200,rangeAnswer({},data=>{data.settings_version=2;})));
 assert.ok(invalidResponse(await failure(booking.times({service_id:SERVICE_ID,from:TODAY,days:3}))));
});

// ---- The receipt's invariants (052 + 056) ----
test('B1 receipt: the receipt numbers her prefix allows, and the ones it refuses',()=>{
 for(const number of ['TM/29-30/0042','TM/29-30/12345','TM/29-30/123456','TM/29-30/9999','TM/29-30/0000'])
  assert.equal(checkedReceipt3(paidReceipt(ID,{receipt_number:number}),ID).receipt_number,number);
 for(const number of ['TM/29-30/042','TM/29-30/1234567','TM/29-30/01234','TM/29-30/012345','XY/29-30/0042','TM/2930/0042',
   'tm/29-30/0042','TM/29-30/','',42])
  assert.throws(()=>checkedReceipt3(paidReceipt(ID,{receipt_number:number}),ID),invalidResponse,String(number));
 assert.throws(()=>checkedReceipt3(directReceipt(ID,{receipt_number:'TM/29-30/0042'}),ID),invalidResponse,'a direct booking has none');
});

test('B1 receipt: 056\'s four keys come together, and the paid pair is null together',()=>{
 for(const key of ['service_id','paid_at','payment_reference','cancelled_at']){
  const data=paidReceipt(ID);delete data[key];
  assert.throws(()=>checkedReceipt3(data,ID),invalidResponse,'without '+key);
 }
 const none=receipt(ID);for(const key of ['service_id','paid_at','payment_reference','cancelled_at'])delete none[key];
 assert.throws(()=>checkedReceipt3(none,ID),invalidResponse,'a receipt before 056');
 assert.throws(()=>checkedReceipt3(paidReceipt(ID,{payment_reference:null}),ID),invalidResponse,'paid_at without a reference');
 assert.throws(()=>checkedReceipt3(paidReceipt(ID,{paid_at:null}),ID),invalidResponse,'a reference without paid_at');
 const paid=checkedReceipt3(paidReceipt(ID),ID);
 assert.equal(paid.paid_at,SERVER_NOW);assert.equal(paid.payment_reference,'pay_Synthetic01');assert.equal(paid.service_id,SERVICE_ID);
 const unpaid=checkedReceipt3(receipt(ID),ID);
 assert.equal(unpaid.paid_at,null);assert.equal(unpaid.payment_reference,null);
 for(const [name,changes] of Object.entries({'a naive paid_at':{paid_at:'2030-03-04T03:00:00'},'a reference with a hyphen':{payment_reference:'pay-1'},
   'a reference of 65 characters':{payment_reference:'p'.repeat(65)},'an empty reference':{payment_reference:''},
   'a service id in capitals':{service_id:'Tara-First'},'an empty service id':{service_id:''}}))
  assert.throws(()=>checkedReceipt3(paidReceipt(ID,changes),ID),invalidResponse,name);
});

test('B1 receipt: a direct booking carries no payment facts and is due in full while confirmed',()=>{
 const direct=checkedReceipt3(directReceipt(ID),ID);
 assert.equal(direct.payment_method,'direct');assert.deepEqual(direct.direct_note,{en:'Pay at the consultation.'});
 for(const [name,changes] of Object.entries({
   'paid':{paid_at:SERVER_NOW,payment_reference:'pay_Synthetic01'},'a payment reference':{payment_reference:'pay_Synthetic01'},
   'a hold':{hold_expires_at:SERVER_NOW},'something captured':{captured_paise:150000},'nothing due':{amount_due_paise:0},
   'an order':{order_state:'ready'},'held':{appointment_state:'held'},'without its note':{direct_note:undefined}})){
  const data=directReceipt(ID,changes);if(changes.direct_note===undefined && 'direct_note' in changes)delete data.direct_note;
  assert.throws(()=>checkedReceipt3(data,ID),invalidResponse,name);
 }
 assert.throws(()=>checkedReceipt3(receipt(ID,{direct_note:{en:'Pay at the consultation.'}}),ID),invalidResponse,'an online note');
 const cancelled=checkedReceipt3(directReceipt(ID,{appointment_state:'cancelled',amount_due_paise:0,meeting_state:'cancelled',
  cancelled_at:SERVER_NOW}),ID);
 assert.equal(cancelled.cancelled_at,SERVER_NOW);
 assert.throws(()=>checkedReceipt3(directReceipt(ID,{appointment_state:'cancelled',meeting_state:'cancelled',cancelled_at:SERVER_NOW}),ID),
  invalidResponse,'a cancelled direct booking is due nothing');
 assert.throws(()=>checkedReceipt3(directReceipt(ID,{cancelled_at:SERVER_NOW}),ID),invalidResponse,'cancelled_at on a confirmed booking');
});

test('B1 receipt: key by key, frozen, the asked request only, and every other fact checked',()=>{
 const data=paidReceipt(ID,{email_copy:{available:true},extra_field:'x'});
 const checked=checkedReceipt3(data,ID);
 assert.ok(!('email_copy' in checked) && !('extra_field' in checked));
 assert.ok(deepFrozen(checked));
 assert.ok(!('direct_note' in checked));
 const lookup=checkedReceipt3(paidReceipt(ID,{},{actions:false}),ID,{actions:false});
 assert.ok(!('next_actions' in lookup) && !('customer_message_code' in lookup));
 assert.ok(!('next_actions' in checkedReceipt3(paidReceipt(ID),ID,{actions:false})),'the lookup never keeps actions');
 assert.throws(()=>checkedReceipt3(paidReceipt(ID,{},{actions:false}),ID),invalidResponse,'checkout and status need the actions');
 assert.throws(()=>checkedReceipt3(paidReceipt(ID),'1b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f'),invalidResponse,'another request id');
 for(const [name,changes] of Object.entries({
   'an unknown action':{next_actions:['email_copy']},'a repeated action':{next_actions:['check_status','check_status']},
   'a booking number with a leading zero':{booking_number:'01234567'},'a booking number of 7 digits':{booking_number:'1234567'},
   'another Meet address':{meet_url:'https://meet.example.test/abc-defg-hij'},'refunded more than captured':{refunded_paise:150001},
   'another currency':{currency:'USD'},'an unknown state':{appointment_state:'booked'},'facts version 1':{facts_version:1},
   'ends before it starts':{ends_at:'2030-03-07T09:30:00+05:30'},'a seller with an extra key':{seller:{...paidReceipt(ID).seller,vat:null}},
   'a seller phone without its plus':{seller:{...paidReceipt(ID).seller,phone:'919800000123'}}}))
  assert.throws(()=>checkedReceipt3(paidReceipt(ID,changes),ID),invalidResponse,name);
 assert.equal(checkedReceipt3(paidReceipt(ID,{meet_url:'https://meet.google.com/abc-defg-hij',meeting_state:'ready'}),ID).meet_url,
  'https://meet.google.com/abc-defg-hij');
});

// ---- The launch rule ----
test('B1 launch: practice and live keys, the environment, the amount and the receipt it launches',()=>{
 const held=checkedReceipt3(receipt(ID),ID);
 const launch=changes=>launchAnswer(ID,changes).checkout;
 for(const environment of ['test','development','production'])
  assert.equal(checkedLaunch(launch(),held,environment).mode,'test',environment);
 assert.equal(checkedLaunch(launch({key_id:'rzp_live_A1',mode:'live'}),held,'production').mode,'live');
 assert.ok(Object.isFrozen(checkedLaunch(launch({email_optional:true}),held,'test')));
 const cases={
  'live outside production (development)':[launch({key_id:'rzp_live_A1',mode:'live'}),'development'],
  'live outside production (test)':[launch({key_id:'rzp_live_A1',mode:'live'}),'test'],
  'a practice key claiming live':[launch({mode:'live'}),'production'],
  'a live key claiming practice':[launch({key_id:'rzp_live_A1'}),'production'],
  'no mode':[(({mode,...rest})=>rest)(launch()),'test'],
  'an unknown mode':[launch({mode:'sandbox'}),'test'],
  'the wrong amount':[launch({amount_paise:150001}),'test'],
  'another currency':[launch({currency:'USD'}),'test'],
  'email_optional not a boolean':[launch({email_optional:'yes'}),'test'],
  'an extra key':[launch({name:'x'}),'test'],
  'a bad order id':[launch({order_id:'Synthetic01'}),'test'],
  'a key id of another provider':[launch({key_id:'pk_test_A1'}),'test'],
 };
 for(const [name,[value,environment]] of Object.entries(cases))
  assert.throws(()=>checkedLaunch(value,held,environment),invalidResponse,name);
 const receiptCases={
  'a confirmed booking':paidReceipt(ID),
  'an order not ready':receipt(ID,{order_state:'creating'}),
  'something captured':receipt(ID,{captured_paise:150000,payment_state:'captured'}),
  'no resume_payment action':receipt(ID,{next_actions:['check_status']}),
  'a hold already over':receipt(ID,{hold_expires_at:SERVER_NOW}),
  'a payment being checked':receipt(ID,{payment_state:'needs_attention'}),
 };
 for(const [name,value] of Object.entries(receiptCases))
  assert.throws(()=>checkedLaunch(launch(),checkedReceipt3(value,ID),'test'),invalidResponse,name);
 assert.throws(()=>checkedLaunch(launch(),checkedReceipt3(directReceipt(ID),ID),'test'),invalidResponse,'a direct booking');
});

// ---- The promise object (054) ----
test('B1 promise: 054\'s keys, and phone_code only on a direct promise',()=>{
 assert.ok(checkedPromise(promiseObject('direct')));
 assert.ok(checkedPromise(promiseObject('direct',{phone_code:false})));
 assert.ok(checkedPromise(promiseObject('online')));
 assert.ok(checkedPromise(promiseObject('online',{cancellation:{rule:'hours',hours:24},pricing_kind:'per_question',maximum_questions:10})));
 assert.ok(!checkedPromise(promiseObject('online',{phone_code:true})),'an online promise has no phone_code');
 const withoutCode=promiseObject('direct');delete withoutCode.phone_code;
 assert.ok(!checkedPromise(withoutCode),'a direct promise always says whether the code is asked');
 assert.ok(!checkedPromise(promiseObject('direct',{phone_code:'yes'})));
 for(const key of ['provider_id','service_id','payment','amount_paise','maximum_questions','pricing_kind','duration_minutes','cancellation']){
  const value=promiseObject('online');delete value[key];
  assert.ok(!checkedPromise(value),'without '+key);
 }
 for(const [name,changes] of Object.entries({'an extra key':{fee:1},'a bad provider':{provider_id:'Tara'},'a bad service':{service_id:''},
   'an unknown payment':{payment:'card'},'no fee':{amount_paise:0},'a fraction':{amount_paise:1.5},'eleven questions':{maximum_questions:11},
   'no questions':{maximum_questions:0},'an unknown pricing':{pricing_kind:'tiered'},'four minutes':{duration_minutes:4},
   '481 minutes':{duration_minutes:481},'a cancellation without hours':{cancellation:{rule:'talk'}},
   'negative hours':{cancellation:{rule:'hours',hours:-1}},'too many hours':{cancellation:{rule:'hours',hours:10081}},
   'an empty rule':{cancellation:{rule:'',hours:null}},'a rule of 41 characters':{cancellation:{rule:'r'.repeat(41),hours:null}}}))
  assert.ok(!checkedPromise(promiseObject('online',changes)),name);
 for(const value of [null,[],'promise',1])assert.ok(!checkedPromise(value));
 const kept=new Format3Error('promise_changed',{status:409,promise:promiseObject('direct'),promiseDigest:'2'.repeat(64)});
 assert.equal(kept.promise.phone_code,true);assert.equal(kept.promiseDigest,'2'.repeat(64));
 for(const [promise,digest] of [[promiseObject('online',{phone_code:true}),'2'.repeat(64)],[promiseObject('direct'),'2'.repeat(63)],
   [promiseObject('direct'),'Z'.repeat(64)],[promiseObject('direct'),null]]){
  const error=new Format3Error('promise_changed',{promise,promiseDigest:digest});
  assert.equal(error.promise,null);assert.equal(error.promiseDigest,null);
 }
});

// ---- The booking policy and the checkout context ----
test('B1 policy and context: the narrowed policy and the context answer are checked strictly',async()=>{
 const policyCases={
  'the website\'s catalogue in the read':{read:{contract:1,revision:'3'.repeat(64),site_catalogue:{}}},
  'the reviews in the read':{read:{contract:1,revision:'3'.repeat(64),reviews:[]}},
  'another read contract':{read:{contract:2,revision:'3'.repeat(64)}},
  'a bad read revision':{read:{contract:1,revision:'3'.repeat(63)}},
  'settings version 2':{settings_version:2},'a bad receipt key id':{receipt_access:{version:1,key_id:'K!'}},
  'receipt access version 2':{receipt_access:{version:2,key_id:'k2030'}},'an unknown contact':{required_contacts:['post']},
  'verification without sms':{booking_verification:{email:false}},'browsing not a boolean':{schedule_browsing_open:'yes'},
  'an extra key':{switches:{}},
 };
 const {policyAnswer}=await import('./owed-panel-fixture.mjs');
 for(const [name,changes] of Object.entries(policyCases)){
  const engine=createEngine();
  engine.next('/api/booking-policy',json(200,policyAnswer(changes)));
  const storage=memoryStorage();
  const booking=createFormat3Booking({installation_id:INSTALLATION,environment:ENVIRONMENT,storage,fetcher:engine.fetcher});
  assert.ok(invalidResponse(await failure(booking.checkout(FORM))),name);
  assert.equal(engine.sent('/api/checkout').length,0,name+': no checkout was sent');
  assert.equal(storage.map.size,0,name+': no credential was made');
 }
 const engine=createEngine();
 const booking=createFormat3Booking({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 assert.equal(await booking.context(),undefined);
 assert.deepEqual(engine.requests[0].body,{});assert.equal(engine.requests[0].method,'POST');
 engine.next('/api/checkout-context',json(200,{ready:true,renewed:false}));
 assert.equal(await booking.context(),undefined);
 for(const answer of [{ready:false},{ready:true,renewed:'no'},{ready:true,cookie:'x'},{}]){
  engine.next('/api/checkout-context',json(200,answer));
  assert.ok(invalidResponse(await failure(booking.context())),JSON.stringify(answer));
 }
});

// ---- The phone code's answers ----
test('B1 phone code: code_sent and verified are taken only in their exact shapes',async()=>{
 const sent={code:'code_sent',challenge:'6f1e2d3c-4b5a-4968-8776-655443322110',expires_at:'2030-03-04T03:10:00+00:00',
  resend_at:'2030-03-04T03:01:00+00:00',sends_left:2,tries_left:5};
 const start={phone:'+919800000456',language:'en',turnstile_token:null};
 for(const [name,changes] of Object.entries({'another code':{code:'sent'},'a zero challenge':{challenge:'00000000-0000-0000-0000-000000000000'},
   'a challenge in capitals':{challenge:'6F1E2D3C-4B5A-4968-8776-655443322110'},'a naive expiry':{expires_at:'2030-03-04T03:10:00'},
   'three sends left':{sends_left:3},'six tries left':{tries_left:6},'a negative send count':{sends_left:-1},'an extra key':{phone:'+91'}})){
  const engine=createEngine();engine.next('/api/phone-code/start',json(200,{...sent,...changes}));
  assert.ok(invalidResponse(await failure(createPhoneCode({fetcher:engine.fetcher}).start(start))),name);
 }
 const engine=createEngine();const code=createPhoneCode({fetcher:engine.fetcher});
 const answer=await code.start(start);
 assert.deepEqual({...answer},{...sent,challenge:'6f1e2d3c-4b5a-4968-8776-655443322110',expires_at:answer.expires_at,resend_at:answer.resend_at});
 assert.ok(Object.isFrozen(answer));
 for(const [name,value] of Object.entries({'a grant in capitals':{code:'verified',grant:'A'.repeat(64),expires_at:SERVER_NOW},
   'a short grant':{code:'verified',grant:'5'.repeat(63),expires_at:SERVER_NOW},'another code':{code:'ok',grant:'5'.repeat(64),expires_at:SERVER_NOW},
   'no expiry':{code:'verified',grant:'5'.repeat(64)},'an extra key':{code:'verified',grant:'5'.repeat(64),expires_at:SERVER_NOW,tries_left:5}})){
  engine.next('/api/phone-code/check',json(200,value));
  assert.ok(invalidResponse(await failure(code.check('123456'))),name);
 }
 const verified=await code.check('123456');
 assert.deepEqual({...verified},{code:'verified',grant:'5'.repeat(64),expires_at:verified.expires_at});
 const before=engine.requests.length;
 for(const input of [{phone:'9800000456',language:'en',turnstile_token:null},{phone:'+919800000456',language:'fr',turnstile_token:null},
   {phone:'+919800000456',language:'en',turnstile_token:''},{phone:'+919800000456',language:'en',turnstile_token:'t'.repeat(2049)}])
  assert.ok(refused('invalid_request')(await failure(code.start(input))),JSON.stringify(input).slice(0,80));
 const fields=await failure(code.start({phone:'+0',language:'fr',turnstile_token:''}));
 assert.deepEqual([...fields.fields],['phone','language','turnstile_token']);
 for(const digits of ['12345','1234567','12345a',123456,null]){
  const error=await failure(code.check(digits));
  assert.ok(refused('invalid_request')(error) && error.fields.join()==='code',String(digits));
 }
 assert.equal(engine.requests.length,before,'nothing was sent for a refused input');
});

// ---- The lookup's answers ----
test('B1 lookup: the list and detail answers and the inputs are checked strictly',async()=>{
 const who={full_name:'Nila Varma',phone:'+919800000456'};
 const ROW_ID='7a6b5c4d-3e2f-4a1b-8c9d-0e1f2a3b4c5d';
 const list=items=>({version:1,kind:'list',server_now:SERVER_NOW,items,next_cursor:null});
 const listCases={
  'version 2':{...list([listRow(ROW_ID)]),version:2},'another kind':{...list([listRow(ROW_ID)]),kind:'detail'},
  '21 rows':list(Array.from({length:21},()=>listRow(ROW_ID))),'a cursor with a space':{...list([]),next_cursor:'a b'},
  'a naive server_now':{...list([]),server_now:'2030-03-04T03:00:00'},'an extra key':{...list([]),total:0},
  'a row with an extra key':list([listRow(ROW_ID,{fee:1})]),'a row with a number but no service':list([(({service_id,...row})=>row)(listRow(ROW_ID))]),
  'a row with a service but no number':list([(({booking_number,...row})=>row)(listRow(ROW_ID))]),
  'a row of facts version 1':list([listRow(ROW_ID,{facts_version:1})]),'a row ending before it starts':list([listRow(ROW_ID,{ends_at:'2030-03-07T09:00:00+05:30'})]),
  'a row in an unknown zone':list([listRow(ROW_ID,{timezone:'Nowhere/Nothing'})]),'a row with a bad booking number':list([listRow(ROW_ID,{booking_number:'0213307'})]),
  'a row with an unknown state':list([listRow(ROW_ID,{appointment_state:'booked'})]),'a row that is not an object':list(['row']),
 };
 for(const [name,answer] of Object.entries(listCases)){
  const engine=createEngine();engine.next('/api/booking/details',json(200,answer));
  assert.ok(invalidResponse(await failure(createLookup({fetcher:engine.fetcher}).list(who))),name);
 }
 const detail=(changes={})=>({version:1,kind:'detail',receipt:directReceipt(ROW_ID,{},{actions:false}),capabilities:{refresh:true,download_pdf:true},...changes});
 for(const [name,answer] of Object.entries({'version 2':detail({version:2}),'another kind':detail({kind:'list'}),
   'a capability more':detail({capabilities:{refresh:true,download_pdf:true,email:true}}),'no capabilities':(({capabilities,...rest})=>rest)(detail()),
   'another booking\'s receipt':detail({receipt:directReceipt('1b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f',{},{actions:false})}),
   'a receipt before 056':detail({receipt:(({paid_at,...rest})=>rest)(directReceipt(ROW_ID,{},{actions:false}))})})){
  const engine=createEngine();engine.next('/api/booking/details',json(200,answer));
  assert.ok(invalidResponse(await failure(createLookup({fetcher:engine.fetcher}).detail(who,ROW_ID))),name);
 }
 const engine=createEngine();const lookup=createLookup({fetcher:engine.fetcher});
 for(const [input,fields] of [[{full_name:'N',phone:'+919800000456'},'full_name'],[{full_name:'Nila Varma',phone:'9800000456'},'phone'],
   [{},'full_name,phone'],[{full_name:'n'.repeat(101),phone:'+91'},'full_name,phone']]){
  const error=await failure(lookup.list(input));
  assert.ok(refused('invalid_request')(error) && error.fields.join()===fields,JSON.stringify(input));
 }
 for(const cursor of ['',' ','a/b','c'.repeat(513),1]){
  const error=await failure(lookup.list(who,cursor));
  assert.ok(refused('invalid_request')(error) && error.fields.join()==='cursor',String(cursor).slice(0,20));
 }
 for(const id of ['nope','00000000-0000-0000-0000-000000000000',null]){
  const error=await failure(lookup.detail(who,id));
  assert.ok(refused('invalid_request')(error) && error.fields.join()==='request_id',String(id));
 }
 assert.equal(engine.requests.length,0,'nothing was sent for a refused input');
});

// ---- The course interest's values and answer ----
test('B1 interest: the ten values, their types, lengths and control characters, and the one received answer',async()=>{
 const values=(changes={})=>({teacher_id:'tara',offer_id:'evening-course',name:'Nila Varma',phone:'+919800000456',email:null,
  topics:['basics'],note:'First line\nsecond line',consent:true,language:'en',turnstile_token:null,...changes});
 const engine=createEngine();
 const sender=createInterestSender({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 const cases={
  teacher_id:[{teacher_id:'T'},{teacher_id:''}],offer_id:[{offer_id:'Evening'},{offer_id:''}],
  name:[{name:'N'},{name:'Nila\u0007Varma'},{name:'Nila\tVarma'},{name:'n'.repeat(101)}],phone:[{phone:'9800000456'},{phone:'+0123'}],
  email:[{email:'nila.example.test'},{email:''}],
  topics:[{topics:Array(7).fill('basics')},{topics:['a\u0000b']},{topics:['']},{topics:'basics'},{offer_id:null,topics:['basics']}],
  note:[{note:'n'.repeat(1001)},{note:'one\ttwo'},{note:'one\r\ntwo'},{note:'bell\u0085'},{note:null}],
  consent:[{consent:false},{consent:'true'}],language:[{language:'fr'},{language:'hi-latn'},{language:'hi_Latn'}],
  turnstile_token:[{turnstile_token:''},{turnstile_token:'t'.repeat(2049)}],
 };
 for(const [field,list] of Object.entries(cases))for(const changes of list){
  const error=await failure(sender.send(values(changes)));
  assert.ok(refused('invalid_request')(error) && error.fields.includes(field),field+' '+JSON.stringify(changes).slice(0,60));
 }
 const extra=await failure(sender.send({...values(),source:'x'}));
 assert.ok(refused('invalid_request')(extra) && extra.fields.join()==='source');
 const missing=await failure(sender.send((({note,...rest})=>rest)(values())));
 assert.ok(refused('invalid_request')(missing));
 assert.ok(refused('invalid_request')(await failure(sender.send(null))));
 assert.equal(engine.requests.length,0,'nothing was sent for refused values');
 assert.deepEqual({...await sender.send(values({email:'nila@example.test',note:'',turnstile_token:'synthetic.turnstile-token'}))},{state:'received'});
 const request=engine.sent('/api/interest/start').at(-1);
 assert.deepEqual(Object.keys(request.body).sort(),['consent','email','language','name','note','offer_id','phone','request_id',
  'teacher_id','topics','turnstile_token']);
 for(const [name,answer] of Object.entries({'another request':body=>({code:'ok',request_id:'1b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f',state:'received'}),
   'another state':body=>({code:'ok',request_id:body.request_id,state:'kept'}),'another code':body=>({code:'received',request_id:body.request_id,state:'received'}),
   'an extra key':body=>({code:'ok',request_id:body.request_id,state:'received',id:1})})){
  engine.next('/api/interest/start',request=>json(200,answer(request.body)));
  assert.ok(invalidResponse(await failure(sender.send(values({name:'Nila '+name})))),name);
  sender.forget();
 }
 const policyEngine=createEngine();
 for(const answer of [{version:2,receipt_key_id:'kq1'},{version:1,receipt_key_id:'K!'},{version:1,receipt_key_id:'kq1',extra:1}]){
  policyEngine.next('/api/contact/policy',json(200,answer));
  const fresh=createInterestSender({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:policyEngine.fetcher});
  assert.ok(invalidResponse(await failure(fresh.send(values()))),JSON.stringify(answer));
 }
 assert.equal(policyEngine.sent('/api/interest/start').length,0,'no interest is sent without its receipt key');
});

test('B1 construction: every module refuses a bad configuration at once',()=>{
 const storage=memoryStorage(),fetcher=()=>null;
 const bad=make=>{try{make();return null;}catch(error){return error;}};
 for(const options of [{installation_id:'nope',environment:'test',storage,fetcher},
   {installation_id:'00000000-0000-0000-0000-000000000000',environment:'test',storage,fetcher},
   {installation_id:INSTALLATION,environment:'live',storage,fetcher},
   {installation_id:INSTALLATION,environment:'test',storage:{getItem(){},setItem(){}},fetcher},
   {installation_id:INSTALLATION,environment:'test',storage,fetcher:'fetch'},
   {installation_id:INSTALLATION,environment:'test',storage,fetcher,cryptoSource:{getRandomValues(){}}}]){
  assert.ok(refused('invalid_configuration')(bad(()=>createFormat3Booking(options))),'booking '+JSON.stringify(options).slice(0,60));
  assert.ok(refused('invalid_configuration')(bad(()=>createInterestSender(options))),'interest '+JSON.stringify(options).slice(0,60));
 }
 assert.ok(refused('invalid_configuration')(bad(()=>createPhoneCode({fetcher:null}))));
 assert.ok(refused('invalid_configuration')(bad(()=>createPhoneCode({fetcher,cryptoSource:{}}))));
 assert.ok(refused('invalid_configuration')(bad(()=>createLookup({fetcher:1}))));
 assert.ok(Object.isFrozen(createFormat3Booking({installation_id:INSTALLATION,environment:'test',storage,fetcher})));
});

// ---- Row T2-1 (VB's strict id check): `RegExp.test` turns null, 123 or true into text that `ID` matches ----
test('T2-1: every id check refuses an id that is not a string, in answers and in inputs',async()=>{
 const notStrings=[null,123,true];
 // The answers: the promise, the receipt, the free times' service and a lookup row.
 for(const bad of notStrings){
  for(const key of ['provider_id','service_id'])
   assert.ok(!checkedPromise(promiseObject('direct',{[key]:bad})),'promise '+key+' '+bad);
  for(const key of ['resource_id','service_id'])
   assert.throws(()=>checkedReceipt3(paidReceipt(ID,{[key]:bad}),ID),invalidResponse,'receipt '+key+' '+bad);
  assert.throws(()=>checkedRange(rangeAnswer({},data=>{data.service.provider_id=bad;}),asked),invalidResponse,'range provider '+bad);
  assert.throws(()=>checkedDayAnswer(dayAnswer({},data=>{data.service.provider_id=bad;}),{service_id:SERVICE_ID,day:TODAY,questions:1}),
   invalidResponse,'day provider '+bad);
  for(const key of ['resource_id','service_id']){
   const engine=createEngine();
   engine.next('/api/booking/details',json(200,{version:1,kind:'list',server_now:SERVER_NOW,items:[listRow(ID,{[key]:bad})],next_cursor:null}));
   assert.ok(invalidResponse(await failure(createLookup({fetcher:engine.fetcher}).list({full_name:'Nila Varma',phone:'+919800000456'}))),
    'lookup row '+key+' '+bad);
  }
 }
 // The same answers with a string id are accepted, so each refusal above is the id's own.
 assert.ok(checkedPromise(promiseObject('direct')));
 assert.ok(checkedReceipt3(paidReceipt(ID),ID));
 assert.ok(checkedRange(rangeAnswer(),asked));
 // The inputs: the free times, the checkout form and the interest, each refused before any request.
 const engine=createEngine();
 const booking=createFormat3Booking({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 const sender=createInterestSender({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 const interest={teacher_id:'tara',offer_id:'evening-course',name:'Nila Varma',phone:'+919800000456',email:null,topics:['basics'],
  note:'',consent:true,language:'en',turnstile_token:null};
 for(const bad of notStrings){
  assert.ok(refused('invalid_request')(await failure(booking.times({service_id:bad,from:TODAY,days:3}))),'times '+bad);
  assert.ok(refused('invalid_request')(await failure(booking.day({service_id:bad,day:TODAY}))),'day '+bad);
  const form=await failure(booking.checkout({...FORM,service_id:bad}));
  assert.ok(refused('invalid_request')(form) && form.fields.join()==='service_id','checkout '+bad);
  // offer_id null is the general interest (no course), refused only with topics, so only 123 and true are its faults.
  for(const key of bad===null?['teacher_id']:['teacher_id','offer_id']){
   const error=await failure(sender.send({...interest,[key]:bad}));
   assert.ok(refused('invalid_request')(error) && error.fields.includes(key),'interest '+key+' '+bad);
  }
 }
 assert.equal(engine.requests.length,0,'nothing was sent for a refused input');
});
