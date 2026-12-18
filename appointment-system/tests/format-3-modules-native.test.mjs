// BP B7 (MR-14, chunk 07 section 5.3): the booking panel's four format 3 modules in a real Chrome, loaded as the
// package's own ES modules (no build, no bundler) from a loopback server, with the page's own fetch, crypto,
// localStorage, location and history. Every answer is the engine's format 3 shape from the shared fixtures; nothing
// leaves the loopback origin. The node-level checks of the same modules are tests/owed-panel-*.test.mjs.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve,relative,extname} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {localDate} from '../browser/display-formatting.mjs';
import {read,provider,service,receipt,paid,direct,launch,starts,ends,PROMISE} from './booking-browser-format-3-fixture.mjs';

const root=fileURLToPath(new URL('../',import.meta.url));
const available=!!(process.env.BOOKING_CHROME_EXECUTABLE && process.env.BOOKING_BROWSER_NODE_MODULES);
const skip=!available && 'Chrome and the pinned browser packages are required (BOOKING_CHROME_EXECUTABLE, BOOKING_BROWSER_NODE_MODULES)';
const INSTALLATION='991c0e85-4f14-4b18-850b-acab0d4d6da4';
const later=minutes=>new Date(Date.now()+minutes*60000).toISOString();
const PAGE=`<!doctype html><meta charset="utf-8"><title>Modules</title><script type="module">
 import * as booking from '/browser/booking/format-3.mjs';
 import * as phone from '/browser/booking/format-3-phone-code.mjs';
 import * as lookup from '/browser/booking/format-3-lookup.mjs';
 import * as interest from '/browser/enquiry/interest.mjs';
 window.modules={booking,phone,lookup,interest};window.ready=true;
</script>`;

async function chromePage(run){
 // Only the package's own browser modules are served; anything else is absent.
 const server=createServer(async(request,response)=>{
  const url=new URL(request.url,'http://127.0.0.1');
  if(url.pathname==='/' || url.pathname==='/page'){response.writeHead(200,{'content-type':'text/html'});return response.end(PAGE);}
  const path=resolve(root,'.'+decodeURIComponent(url.pathname));
  if(!url.pathname.startsWith('/browser/') || relative(resolve(root,'browser'),path).startsWith('..') || extname(path)!=='.mjs'){response.writeHead(404);return response.end();}
  try{const body=await readFile(path);response.writeHead(200,{'content-type':'text/javascript'});response.end(body);}
  catch{response.writeHead(404);response.end();}
 });
 await new Promise(done=>server.listen(0,'127.0.0.1',done));
 const origin='http://127.0.0.1:'+server.address().port;
 const {chromium}=await import(pathToFileURL(resolve(process.env.BOOKING_BROWSER_NODE_MODULES,'playwright-core/index.mjs')).href);
 const browser=await chromium.launch({headless:true,executablePath:process.env.BOOKING_CHROME_EXECUTABLE,args:['--no-sandbox']});
 const context=await browser.newContext(),page=await context.newPage(),errors=[],calls=[];const answers=new Map();
 page.on('pageerror',error=>errors.push(error.message));
 await context.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin!==origin)return route.abort();
  if(!url.pathname.startsWith('/api/'))return route.continue();
  const body=request.postData()?request.postDataJSON():null;calls.push({path:url.pathname+url.search,body,headers:request.headers()});
  const answer=answers.get(url.pathname);
  if(!answer)return route.fulfill({status:500,contentType:'application/json',body:'{"code":"unexpected_fixture_request"}'});
  const value=await answer({url,body,headers:request.headers()});
  if(value==='network')return route.abort('connectionreset');
  const refused=value && value.status>=400;
  return route.fulfill({status:refused?value.status:200,contentType:'application/json',headers:refused?value.headers:{},body:JSON.stringify(refused?value.body:value)});
 });
 try{
  await page.goto(origin+'/page');await page.waitForFunction(()=>window.ready===true);
  await run({page,calls,answer:(path,value)=>answers.set(path,value),origin});
  assert.deepEqual(errors,[]);
 }finally{await context.close();await browser.close();await new Promise(done=>server.close(done));}
}
const refusal=(status,code,body={})=>({status,body:{code,...body}});
const policyAnswer=readValue=>({settings_version:3,server_now:new Date().toISOString(),schedule_browsing_open:true,
 booking_verification_policy_hash:'b'.repeat(64),required_contacts:['phone'],booking_verification:{email:false,sms:true},
 receipt_access:{version:1,key_id:'current'},read:readValue});

test('format-3.mjs in Chrome: times, the choice of route, checkout with its one resend, promise_changed, status and settle',{skip},()=>chromePage(async({page,calls,answer})=>{
 const both=provider('kavya',{payment:'online',payments:['online','direct'],direct_note:{en:'Pay at the visit.'},
  services:[service('consultation',{promises:{online:PROMISE,direct:'e'.repeat(64)}})]});
 const value=read({providers:[both,provider('mira',{services:[service('follow-up')]})]});
 answer('/api/booking-policy',()=>policyAnswer(value));
 // Her today, by her time zone: a day before it is `off`, so the range starts there.
 const now=new Date().toISOString(),from=localDate(now,'Asia/Kolkata');
 const later1=new Date(Date.parse(from+'T00:00:00Z')+86400000).toISOString().slice(0,10);
 answer('/api/availability',({url})=>url.searchParams.has('from')?{settings_version:3,service:{id:'consultation',provider_id:'kavya',duration_minutes:30,
   questions:1,amount_paise:210000,timezone:'Asia/Kolkata'},promise:PROMISE,server_now:now,from,
  days:[{date:from,day:'full',slots:[],taken:[]},{date:later1,day:'open',slots:[{starts_at:later1+'T06:00:00+00:00',ends_at:later1+'T06:30:00+00:00'}],taken:[]}]}:
  {settings_version:3,service:{id:'consultation',provider_id:'kavya',duration_minutes:30,questions:1,amount_paise:210000,timezone:'Asia/Kolkata'},
   promise:PROMISE,date:later1,server_now:now,slots:[{starts_at:later1+'T06:00:00+00:00',ends_at:later1+'T06:30:00+00:00'}],taken:[],day:'open'});
 answer('/api/checkout-context',()=>({ready:true}));
 let checkouts=0,mode='lost';
 answer('/api/checkout',({body})=>{checkouts++;
  if(mode==='lost'){mode='launch';return refusal(503,'temporarily_unavailable');}
  if(mode==='changed')return refusal(409,'promise_changed',{promise:{provider_id:'kavya',service_id:'consultation',payment:'online',amount_paise:240000,
   maximum_questions:1,pricing_kind:'fixed',duration_minutes:30,cancellation:{rule:'talk',hours:null}},promise_digest:'9'.repeat(64)});
  return launch(body.request_id);});
 answer('/api/checkout/status',({body})=>paid(body.request_id));
 const result=await page.evaluate(async({from,INSTALLATION})=>{
  const {createFormat3Booking,paymentChoice,routePromise}=window.modules.booking;
  const policy=await (await fetch('/api/booking-policy')).json();
  const owner=policy.read.providers[0],choice=paymentChoice(owner),single=paymentChoice(policy.read.providers[1]);
  const panel=createFormat3Booking({installation_id:INSTALLATION,environment:'test',storage:localStorage});
  const range=await panel.times({service_id:'consultation',from,days:2});
  const day=await panel.day({service_id:'consultation',day:range.days[1].date});
  await panel.context();
  const form={full_name:'Synthetic Visitor',phone:'+919876543210',email:null,service_id:'consultation',starts_at:day.slots[0].starts_at,
   questions:1,promise:routePromise(owner.services[0],'online'),booking_for:'self',language:'hi-Latn',payment:'online'};
  const first=await panel.checkout(form);
  const kept=panel.inFlight();
  const status=await panel.status(first.credential);panel.settle(first.credential);const after=panel.inFlight();
  let refused=null;
  try{const second=await panel.checkout({...form,starts_at:day.slots[0].starts_at});panel.settle(second.credential);}
  catch(error){refused={code:error.code,name:error.name};}
  return {choice:{...choice},single:{...single},direct:routePromise(owner.services[0],'direct'),days:range.days.map(item=>item.day),
   kind:first.kind,launch:{...first.launch},kept:!!kept,status:status.appointment_state,after,refused,left:localStorage.length};
 },{from,INSTALLATION});
 assert.deepEqual(result.choice,{required:true,routes:['online','direct']});assert.deepEqual(result.single,{required:false,routes:['online']});
 assert.equal(result.direct,'e'.repeat(64));assert.deepEqual(result.days,['full','open']);
 assert.equal(result.kind,'online');assert.equal(result.launch.key_id,'rzp_test_fake');assert.equal(result.kept,true);
 assert.equal(result.status,'confirmed');assert.equal(result.after,null);assert.equal(result.left,0);
 // A lost answer is resent once, byte for byte, with the same request id and receipt key.
 const sent=calls.filter(call=>call.path==='/api/checkout');
 assert.equal(sent.length,3);assert.deepEqual(sent[0].body,sent[1].body);assert.equal(sent[0].headers['x-booking-receipt'],sent[1].headers['x-booking-receipt']);
 assert.equal(sent[0].body.payment,'online');assert.equal(sent[0].body.language,'hi-Latn');assert.equal(sent[0].body.normalization_version,3);
 assert.equal(calls.filter(call=>call.path==='/api/booking-policy').length,2,'The page\'s own read, then the receipt key once per page');
 assert.equal(result.refused,null,'A settled booking lets the next checkout start with a new request id');
 assert.notEqual(sent[2].body.request_id,sent[0].body.request_id);
 // promise_changed: never resent, the credential cleared, the new digest handed to the page.
 mode='changed';
 const changed=await page.evaluate(async({INSTALLATION,form})=>{
  const panel=window.modules.booking.createFormat3Booking({installation_id:INSTALLATION,environment:'test',storage:localStorage});
  try{await panel.checkout(form);return null;}catch(error){return {code:error.code,digest:error.promiseDigest,amount:error.promise?.amount_paise,kept:panel.inFlight()};}
 },{INSTALLATION,form:Object.fromEntries(Object.entries(sent[0].body).filter(([key])=>!['request_id','normalization_version'].includes(key)))});
 assert.deepEqual(changed,{code:'promise_changed',digest:'9'.repeat(64),amount:240000,kept:null});
 assert.equal(checkouts,4);
}));

test('format-3-phone-code.mjs in Chrome: a lost start keeps its operation, a wrong code says the tries left, the grant is returned',{skip},()=>chromePage(async({page,calls,answer})=>{
 let starts=0;const challenge='7b0f3f6a-1c2d-4e5f-8a9b-0c1d2e3f4a5b';
 answer('/api/phone-code/start',()=>++starts===1?'network':{code:'code_sent',challenge,expires_at:later(10),resend_at:later(1),sends_left:2,tries_left:5});
 answer('/api/phone-code/check',({body})=>body.code==='111111'?refusal(422,'code_wrong',{tries_left:3}):{code:'verified',grant:'a'.repeat(64),expires_at:later(10)});
 const result=await page.evaluate(async()=>{
  const code=window.modules.phone.createPhoneCode();const out={};
  try{await code.start({phone:'+919876543210',language:'hi-Latn',turnstile_token:null});}catch(error){out.lost=error.code;}
  out.sent=(await code.start({phone:'+919876543210',language:'hi-Latn',turnstile_token:null})).code;
  try{await code.check('111111');}catch(error){out.wrong={code:error.code,tries:error.triesLeft,status:error.status};}
  out.verified=(await code.check('222222')).grant;
  code.reset();try{await code.resend();}catch(error){out.reset=error.code;}
  return out;
 });
 assert.equal(result.lost,'temporarily_unavailable');assert.equal(result.sent,'code_sent');
 assert.deepEqual(result.wrong,{code:'code_wrong',tries:3,status:422});assert.equal(result.verified,'a'.repeat(64));assert.equal(result.reset,'code_expired');
 const sent=calls.filter(call=>call.path==='/api/phone-code/start');
 assert.equal(sent.length,2);assert.equal(sent[0].body.operation_id,sent[1].body.operation_id,'A lost start is retried as the same operation');
 assert.equal(sent[0].body.language,'hi-Latn');assert.equal('turnstile_token' in sent[0].body,false);
 const checks=calls.filter(call=>call.path==='/api/phone-code/check');
 assert.notEqual(checks[0].body.operation_id,checks[1].body.operation_id,'Other digits are a new operation');
 assert.equal(checks[1].body.challenge,challenge);
}));

test('format-3-lookup.mjs in Chrome: by name and number, by a one-time code, and by the link taken off the address bar',{skip},()=>chromePage(async({page,calls,answer,origin})=>{
 const id='5c2f9a10-3b4d-4e6f-9a1b-2c3d4e5f6a7b',saved=direct(id),row=Object.fromEntries(['request_id','booking_revision','service_name','starts_at',
  'ends_at','timezone','appointment_state','facts_version','resource_id','resource_name','display_duration','booking_number','service_id'].map(key=>[key,saved[key]]));
 const detail={version:1,kind:'detail',receipt:saved,capabilities:{refresh:true,download_pdf:false}};
 answer('/api/booking/details',({body})=>body.request_id?detail:{version:1,kind:'list',server_now:new Date().toISOString(),
  items:[row,{request_id:'6d261093-5de8-4d7e-b1ca-699d617ed5d5',booking_revision:1,service_name:'Before the move',starts_at:starts,ends_at:ends,
   timezone:'Asia/Kolkata',appointment_state:'confirmed',facts_version:2,resource_id:'doctor-a',resource_name:'Doctor A',display_duration:false}],next_cursor:null});
 const challenge='8c1e2d3f-4a5b-4c6d-8e7f-9a0b1c2d3e4f',grant='c'.repeat(64);
 answer('/api/booking/lookup/start',()=>({code:'code_sent',challenge,channel:'email',expires_at:later(10),resend_at:later(1),sends_left:2,tries_left:5}));
 answer('/api/booking/lookup/check',()=>({code:'verified',grant,expires_at:later(15)}));
 answer('/api/booking/lookup/list',({body})=>body.request_id?detail:{version:1,kind:'list',server_now:new Date().toISOString(),items:[row],next_cursor:null});
 const token='l1.current.'+'Z'.repeat(22)+'.'+'d'.repeat(64);
 answer('/api/booking/link',({body})=>body.token===token?detail:refusal(404,'link_unavailable'));
 const names=await page.evaluate(async id=>{
  const lookup=window.modules.lookup.createLookup();const identity={full_name:'Synthetic Visitor',phone:'+919876543210'};
  const list=await lookup.list(identity);const one=await lookup.detail(identity,id);
  const code=window.modules.lookup.createCodeLookup();
  const sent=await code.start({phone:'+919876543210',language:'en',turnstile_token:null});
  let early=null;try{await window.modules.lookup.createCodeLookup().list();}catch(error){early=error.code;}
  await code.check('135790');const mine=await code.list();const opened=await code.detail(id);
  return {items:list.items.map(item=>item.booking_number),detail:one.booking.payment_method,channel:sent.channel,early,
   mine:mine.items.length,opened:opened.booking.booking_number,frozen:Object.isFrozen(opened.booking)};
 },id);
 assert.deepEqual(names.items,[saved.booking_number],'A booking made before the move is left out of a format 3 list');
 assert.equal(names.detail,'direct');assert.equal(names.channel,'email');assert.equal(names.early,'lookup_expired');
 assert.equal(names.mine,1);assert.equal(names.opened,saved.booking_number);assert.equal(names.frozen,true);
 assert.equal(calls.filter(call=>call.path==='/api/booking/lookup/list').every(call=>call.body.grant===grant),true);
 // The link: read from after "#", taken off the address bar with no new history entry, sent only in the body.
 await page.goto(origin+'/page?from=message#k='+token);await page.waitForFunction(()=>window.ready===true);
 const link=await page.evaluate(async()=>{
  const before=history.length,token=window.modules.lookup.takeLinkToken(),address=location.href;
  const opened=await window.modules.lookup.createLinkLookup().open(token);
  let bad=null;try{await window.modules.lookup.createLinkLookup().open('l1.current.'+'Y'.repeat(22)+'.'+'e'.repeat(64));}catch(error){bad=error.code;}
  let malformed=null;try{await window.modules.lookup.createLinkLookup().open('not-a-link');}catch(error){malformed=error.code;}
  return {token,address,same:history.length===before,number:opened.booking.booking_number,bad,malformed,
   query:window.modules.lookup.linkToken('?k='+token)};
 });
 assert.equal(link.token,token);assert.equal(link.address,origin+'/page?from=message');assert.equal(link.same,true);
 assert.equal(link.number,saved.booking_number);assert.equal(link.bad,'link_unavailable');assert.equal(link.malformed,'link_unavailable');
 assert.equal(link.query,null,'A token is never read from a query string');
 const links=calls.filter(call=>call.path==='/api/booking/link');
 assert.equal(links.length,2,'A malformed token is refused without a request');assert.deepEqual(links[0].body,{token});
 assert.ok(calls.every(call=>!call.path.includes(token)));
}));

test('interest.mjs in Chrome: one request id across an unknown outcome, a new token replays it, received drops the reference',{skip},()=>chromePage(async({page,calls,answer})=>{
 answer('/api/contact/policy',()=>({version:1,receipt_key_id:'kq1'}));
 let sends=0;
 answer('/api/interest/start',({body})=>++sends===1?refusal(503,'temporarily_unavailable'):{code:'ok',request_id:body.request_id,state:'received'});
 const result=await page.evaluate(async INSTALLATION=>{
  const sender=window.modules.interest.createInterestSender({installation_id:INSTALLATION,environment:'test',storage:localStorage});
  const values={teacher_id:'tara',offer_id:'evening-course',name:'Synthetic Visitor',phone:'+919876543210',email:null,
   topics:['basics'],note:'',consent:true,language:'hi-Latn',turnstile_token:'synthetic.token-one'};
  let first=null;try{await sender.send(values);}catch(error){first=error.code;}
  const kept=sender.saved(),stored=JSON.stringify(Object.entries(localStorage));
  const second=await sender.send({...values,turnstile_token:'synthetic.token-two'});
  return {first,kept,typed:stored.includes('Synthetic Visitor'),second:second.state,after:sender.saved(),left:localStorage.length};
 },INSTALLATION);
 assert.deepEqual(result,{first:'temporarily_unavailable',kept:true,typed:false,second:'received',after:false,left:0});
 const sent=calls.filter(call=>call.path==='/api/interest/start');
 assert.equal(sent.length,2);assert.equal(sent[0].body.request_id,sent[1].body.request_id);
 assert.equal(sent[0].headers['x-enquiry-receipt'],sent[1].headers['x-enquiry-receipt']);
 assert.equal(sent[1].body.turnstile_token,'synthetic.token-two');assert.equal(sent[0].body.language,'hi-Latn');
 assert.equal(calls.filter(call=>call.path==='/api/contact/policy').length,1);
}));
