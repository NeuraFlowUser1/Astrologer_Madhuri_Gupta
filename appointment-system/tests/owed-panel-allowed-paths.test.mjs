// Owed by the format 3 panel session (tests-owed.md B6): each format 3 module's allowed-address predicate (its own paths
// allowed, every foreign path and every other module's path refused, a refused path never fetched), and the
// fact-keeping fetch wrapper judging every answer exactly as the bare transport does (docs/format-3-browser.md, "The
// error" and "Allowed paths and limits"). Run from the release folder: node --test tests/owed-panel-allowed-paths.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createTransport} from '../browser/transport.mjs';
import * as booking from '../browser/booking/format-3.mjs';
import * as phoneCode from '../browser/booking/format-3-phone-code.mjs';
import * as lookup from '../browser/booking/format-3-lookup.mjs';
import * as interest from '../browser/enquiry/interest.mjs';
import {INSTALLATION,ENVIRONMENT,FORM,SERVICE_ID,TODAY,createEngine,memoryStorage,failure} from './owed-panel-fixture.mjs';

const MODULES={
 'format-3.mjs':{module:booking,own:['/api/booking-policy','/api/availability?service_id=tara-first&from=2030-03-04&days=3&questions=1',
  '/api/availability?service_id=tara-first&day=2030-03-04&questions=1','/api/checkout-context','/api/checkout','/api/checkout/status']},
 'format-3-phone-code.mjs':{module:phoneCode,own:['/api/phone-code/start','/api/phone-code/resend','/api/phone-code/check']},
 'format-3-lookup.mjs':{module:lookup,own:['/api/booking/details']},
 'interest.mjs':{module:interest,own:['/api/contact/policy','/api/interest/start']},
};
const FOREIGN=['/api/checkout/email-details','/api/checkout/','/api/checkout?x=1','/API/checkout','/api/checkout/status/','/api/availability',
 '/api/availability/','/api/availabilityx?service_id=a','/api/booking-policy/x','/api/booking-policy?x','/api/checkout-context/',
 '/api/phone-code/start/','/api/phone-code/verify','/api/phone-code/','/api/phone-code/start?x','/api/phone-code/START',
 '/api/booking/details/','/api/booking/details?x','/api/booking','/api/contact/policy/','/api/contact/start','/api/interest/start/',
 '/api/interest/start?x','/api/interest/resend','/api/enquiry/start','/api/public-read','/api/openings','/site/clear-pages',
 '/assets/appointment-system/booking.js','https://booking.example.test/api/checkout','//booking.example.test/api/checkout',
 '/api/../api/checkout','/api/checkout#x','',' /api/checkout','/api/checkout\n'];

test('B6 each module allows exactly its own paths: every other module\'s and every foreign path is refused',()=>{
 for(const [name,{module,own}] of Object.entries(MODULES)){
  assert.equal(typeof module.allowedPath,'function',name);
  for(const path of own)assert.equal(module.allowedPath(path),true,name+' allows '+path);
  for(const [other,entry] of Object.entries(MODULES))if(other!==name)
   for(const path of entry.own)assert.equal(module.allowedPath(path),false,name+' refuses '+other+'\'s '+path);
  for(const path of FOREIGN)assert.equal(module.allowedPath(path),false,name+' refuses '+JSON.stringify(path));
 }
});

test('B6 a refused path is never fetched: the call fails invalid_request before any request',async()=>{
 for(const [name,{module,own}] of Object.entries(MODULES)){
  let fetched=0;
  const call=booking.format3Caller({fetcher:async()=>{fetched+=1;throw new Error('must not be fetched');},allowed:module.allowedPath,timeout:1000});
  const refused=[...FOREIGN,...Object.entries(MODULES).filter(([other])=>other!==name).flatMap(([,entry])=>entry.own)];
  for(const path of refused){
   const error=await failure(call(path));
   assert.ok(error instanceof booking.Format3Error && error.code==='invalid_request' && error.status===0,name+' '+JSON.stringify(path));
  }
  assert.equal(fetched,0,name+': nothing fetched');
 }
});

test('B6 every request the four modules make in use is on its own module\'s list, and on no other\'s',async()=>{
 const engine=createEngine();
 const owner=new Map();const mark=(name,from)=>{for(const request of engine.requests.slice(from))owner.set(request,name);};
 let from=0;
 const book=booking.createFormat3Booking({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 await book.times({service_id:SERVICE_ID,from:TODAY,days:2});await book.day({service_id:SERVICE_ID,day:TODAY});await book.context();
 const done=await book.checkout(FORM);await book.status(done.credential);book.settle(done.credential);
 mark('format-3.mjs',from);from=engine.requests.length;
 const code=phoneCode.createPhoneCode({fetcher:engine.fetcher});
 await code.start({phone:FORM.phone,language:'en',turnstile_token:null});await code.resend();await code.check('123456');
 mark('format-3-phone-code.mjs',from);from=engine.requests.length;
 const view=lookup.createLookup({fetcher:engine.fetcher});
 await view.list({full_name:FORM.full_name,phone:FORM.phone});await view.detail({full_name:FORM.full_name,phone:FORM.phone},done.credential.request_id);
 mark('format-3-lookup.mjs',from);from=engine.requests.length;
 const sender=interest.createInterestSender({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 await sender.send({teacher_id:'tara',offer_id:null,name:'Nila Varma',phone:FORM.phone,email:null,topics:[],note:'',consent:true,
  language:'en',turnstile_token:null});
 mark('interest.mjs',from);
 assert.equal(engine.requests.length,13,'six booking, three code, two lookup and two interest requests');
 for(const request of engine.requests){
  const name=owner.get(request);
  for(const [other,{module}] of Object.entries(MODULES))
   assert.equal(module.allowedPath(request.path),other===name,request.path+' and '+other);
  assert.ok(!request.path.includes('email-details'));
 }
});

// ---- The fact-keeping wrapper and the bare transport judge every answer alike ----
const bytes=text=>new TextEncoder().encode(text);
const respond=(status,body,headers={'content-type':'application/json'})=>()=>new Response(body,{status,headers});
const streamed=(status,parts)=>()=>new Response(new ReadableStream({start(controller){for(const part of parts)controller.enqueue(bytes(part));controller.close();}}),
 {status,headers:{'content-type':'application/json'}});
const promise={provider_id:'tara',service_id:'tara-first',payment:'direct',amount_paise:170000,maximum_questions:1,pricing_kind:'fixed',
 duration_minutes:30,cancellation:{rule:'talk',hours:null},phone_code:true};
const ANSWERS={
 'a 200 answer':respond(200,JSON.stringify({ready:true})),
 'promise_changed with its facts':respond(409,JSON.stringify({code:'promise_changed',promise,promise_digest:'2'.repeat(64)})),
 'promise_changed of 20 KB':respond(409,JSON.stringify({code:'promise_changed',promise,promise_digest:'2'.repeat(64),pad:'x'.repeat(20000)})),
 'promise_changed with a bad promise':respond(409,JSON.stringify({code:'promise_changed',promise:{payment:'direct'},promise_digest:'2'.repeat(64)})),
 'code_wrong with tries left':respond(422,JSON.stringify({code:'code_wrong',tries_left:3})),
 'code_wrong out of range':respond(422,JSON.stringify({code:'code_wrong',tries_left:9})),
 'a 422 with fields':respond(422,JSON.stringify({code:'invalid_details',fields:['phone','Bad Field','birth_date']})),
 'a 409 with charset':respond(409,JSON.stringify({code:'request_conflict'}),{'content-type':'application/json; charset=utf-8'}),
 'a 409 as text':respond(409,JSON.stringify({code:'request_conflict'}),{'content-type':'text/plain'}),
 'a 409 of invalid UTF-8':respond(409,new Uint8Array([0x7b,0xff,0x7d])),
 'a 409 not JSON':respond(409,'{code:'),
 'a 409 JSON array':respond(409,'["promise_changed"]'),
 'a 409 JSON null':respond(409,'null'),
 'a 409 with a malformed code':respond(409,JSON.stringify({code:'Bad Code'})),
 'a 409 over the answer limit':respond(409,JSON.stringify({code:'promise_changed',pad:'x'.repeat(70000)})),
 'a 409 in several parts':streamed(409,['{"code":"promise_','changed","promise":',JSON.stringify(promise),',"promise_digest":"'+'2'.repeat(64)+'"}']),
 'a 422 without a body':()=>new Response(null,{status:422,headers:{'content-type':'application/json'}}),
 'a 503 with a wait':respond(503,JSON.stringify({code:'temporarily_unavailable'}),{'content-type':'application/json','retry-after':'12'}),
 'a 429 with a bad wait':respond(429,JSON.stringify({code:'please_wait'}),{'content-type':'application/json','retry-after':'soon'}),
 'a 429 with a long wait':respond(429,JSON.stringify({code:'please_wait'}),{'content-type':'application/json','retry-after':'99999'}),
 'a 200 as text':respond(200,'{}',{'content-type':'text/html'}),
};

test('B6 the fact-keeping wrapper hands the transport an equal answer: the same judgement for every answer',async()=>{
 const allowed=path=>path==='/api/checkout';
 for(const [name,make] of Object.entries(ANSWERS)){
  const bare=createTransport({allowed,fetcher:async()=>make(),timeout:1000,maximum:65536});
  const wrapped=booking.format3Caller({allowed,fetcher:async()=>make(),timeout:1000,maximum:65536});
  const left=await bare('/api/checkout',{body:{}}).then(data=>({data}),error=>({error}));
  const right=await wrapped('/api/checkout',{body:{}}).then(data=>({data}),error=>({error}));
  assert.equal(!!left.error,!!right.error,name+': both resolve or both reject');
  if(left.error){
   assert.ok(right.error instanceof booking.Format3Error,name);
   for(const key of ['code','status','retryAfter'])assert.equal(right.error[key],left.error[key],name+': '+key);
   assert.deepEqual([...right.error.fields],[...left.error.fields],name+': fields');
  }else assert.deepEqual(right.data,left.data,name+': the same data');
  const facts=right.error;
  if(name==='promise_changed with its facts' || name==='a 409 in several parts'){
   assert.equal(facts.promiseDigest,'2'.repeat(64),name);assert.deepEqual(facts.promise,promise,name);
  }else if(facts)assert.equal(facts.promise,null,name+': no promise kept');
  if(name==='code_wrong with tries left')assert.equal(facts.triesLeft,3);
  else if(facts)assert.equal(facts.triesLeft,null,name+': no tries kept');
 }
});
