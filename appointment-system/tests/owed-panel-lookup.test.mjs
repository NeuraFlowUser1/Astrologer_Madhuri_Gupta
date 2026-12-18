// Owed by the format 3 panel session (tests-owed.md B4): "View my booking" in browser/booking/format-3-lookup.mjs —
// the row filter (13 keys exactly; rows made before format 3 dropped), the cursor passed back as given, and "not found"
// (404 booking_not_found → {server_now: null, booking: null}). Run from the release folder:
// node --test tests/owed-panel-lookup.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createLookup,createCodeLookup,createLinkLookup,codeAllowedPath,linkAllowedPath,linkToken,takeLinkToken,allowedPath,Format3Error}
 from '../browser/booking/format-3-lookup.mjs';
import {createEngine,json,refusal,failure,listRow,directReceipt,paidReceipt,SERVER_NOW} from './owed-panel-fixture.mjs';

const WHO={full_name:'Nila Varma',phone:'+919800000456'};
const ROW_KEYS=['request_id','booking_revision','service_name','starts_at','ends_at','timezone','appointment_state','facts_version',
 'resource_id','resource_name','display_duration','booking_number','service_id'];
const IDS=['7a6b5c4d-3e2f-4a1b-8c9d-0e1f2a3b4c5d','8b7c6d5e-4f30-4b2c-9d0e-1f2a3b4c5d6e','9c8d7e6f-5041-4c3d-8e1f-2a3b4c5d6e7f'];
const list=(items,next_cursor=null)=>json(200,{version:1,kind:'list',server_now:SERVER_NOW,items,next_cursor});
// A booking made before the website moved to format 3: its row has neither the number nor the service id.
const older=id=>{const row=listRow(id);delete row.booking_number;delete row.service_id;return row;};

test('B4 the list: exactly the name and number are sent; each row is exactly the 13 keys, copied and frozen',async()=>{
 const engine=createEngine();const lookup=createLookup({fetcher:engine.fetcher});
 engine.next('/api/booking/details',list([listRow(IDS[0]),listRow(IDS[1],{appointment_state:'held',booking_number:'40213308'})]));
 const answer=await lookup.list(WHO);
 const sent=engine.requests[0];
 assert.equal(sent.method,'POST');assert.deepEqual(sent.body,WHO);
 assert.equal(answer.server_now,SERVER_NOW);assert.equal(answer.cursor,null);
 assert.equal(answer.items.length,2);
 for(const row of answer.items)assert.deepEqual(Object.keys(row).sort(),[...ROW_KEYS].sort());
 assert.deepEqual(answer.items[0],listRow(IDS[0]));
 assert.ok(Object.isFrozen(answer) && Object.isFrozen(answer.items) && Object.isFrozen(answer.items[0]));
 assert.deepEqual(Object.keys(answer).sort(),['cursor','items','server_now']);
});

test('B4 rows made before format 3 are dropped; a row missing only one of the two keys is refused, not dropped',async()=>{
 const engine=createEngine();const lookup=createLookup({fetcher:engine.fetcher});
 engine.next('/api/booking/details',list([older(IDS[0]),listRow(IDS[1]),older(IDS[2])]));
 const answer=await lookup.list(WHO);
 assert.deepEqual(answer.items.map(row=>row.request_id),[IDS[1]]);
 engine.next('/api/booking/details',list([older(IDS[0])]));
 assert.deepEqual((await lookup.list(WHO)).items,[],'only older rows: an empty list');
 for(const key of ['booking_number','service_id']){
  const row=listRow(IDS[0]);delete row[key];
  engine.next('/api/booking/details',list([row]));
  assert.equal((await failure(lookup.list(WHO))).code,'invalid_response','without only '+key);
 }
 const olderWithExtra={...older(IDS[0]),fee:1};
 engine.next('/api/booking/details',list([olderWithExtra]));
 assert.deepEqual((await lookup.list(WHO)).items,[],'an older row is dropped whatever else it carries');
});

test('B4 the cursor is passed back exactly as given, alone, and never with a request id',async()=>{
 const engine=createEngine();const lookup=createLookup({fetcher:engine.fetcher});
 const cursor='eyJ2IjoxLCJhZnRlciI6IjIwMzAtMDMtMDcifQ_-';
 engine.next('/api/booking/details',list([listRow(IDS[0])],cursor),list([listRow(IDS[1])],null));
 const first=await lookup.list(WHO);
 assert.equal(first.cursor,cursor);
 const second=await lookup.list(WHO,first.cursor);
 assert.deepEqual(engine.requests[1].body,{...WHO,cursor});
 assert.equal(second.cursor,null);assert.equal(second.items[0].request_id,IDS[1]);
 const longest='c'.repeat(512);
 engine.next('/api/booking/details',list([],longest));
 assert.equal((await lookup.list(WHO)).cursor,longest);
 await lookup.list(WHO,longest);
 assert.equal(engine.requests.at(-1).body.cursor,longest);
});

test('B4 the detail: name, number and request id are sent; the receipt facts come without actions; not found is null',async()=>{
 const engine=createEngine();const lookup=createLookup({fetcher:engine.fetcher});
 engine.next('/api/booking/details',json(200,{version:1,kind:'detail',receipt:paidReceipt(IDS[0],{customer_message_code:'x',
  next_actions:['check_status']}),capabilities:{refresh:true,download_pdf:false}}));
 const found=await lookup.detail(WHO,IDS[0]);
 assert.deepEqual(engine.requests[0].body,{...WHO,request_id:IDS[0]});
 assert.equal(found.booking.request_id,IDS[0]);assert.equal(found.server_now,found.booking.server_now);
 assert.equal(found.booking.receipt_number,'TM/29-30/0042');assert.equal(found.booking.service_id,'tara-first');
 assert.ok(!('next_actions' in found.booking) && !('customer_message_code' in found.booking));
 assert.ok(Object.isFrozen(found) && Object.isFrozen(found.booking));
 engine.next('/api/booking/details',refusal(404,'booking_not_found'));
 assert.deepEqual({...await lookup.detail(WHO,IDS[1])},{server_now:null,booking:null});
 assert.ok(Object.isFrozen(await (engine.next('/api/booking/details',refusal(404,'booking_not_found')),lookup.detail(WHO,IDS[1]))));
 // Only the 404 with that code means "not found".
 for(const [status,code] of [[404,'page_unavailable'],[404,'booking_disabled'],[409,'booking_not_found'],[403,'access_unavailable']]){
  engine.next('/api/booking/details',refusal(status,code));
  const error=await failure(lookup.detail(WHO,IDS[1]));
  assert.ok(error instanceof Format3Error && error.code===code && error.status===status,status+' '+code);
 }
 engine.next('/api/booking/details',refusal(404,'booking_not_found'));
 assert.equal((await failure(lookup.list(WHO))).code,'booking_not_found','the list never turns a refusal into an empty answer');
});

test('B4 refusals pass through with their fields and wait; answers up to 131,072 bytes',async()=>{
 const engine=createEngine();const lookup=createLookup({fetcher:engine.fetcher});
 engine.next('/api/booking/details',refusal(422,'invalid_name',{fields:['full_name']}));
 const name=await failure(lookup.list(WHO));
 assert.equal(name.code,'invalid_name');assert.deepEqual([...name.fields],['full_name']);
 engine.next('/api/booking/details',refusal(429,'please_wait',{headers:{'retry-after':'42'}}));
 const wait=await failure(lookup.list(WHO));
 assert.equal(wait.code,'please_wait');assert.equal(wait.retryAfter,42);
 engine.next('/api/booking/details',refusal(422,'invalid_cursor'));
 assert.equal((await failure(lookup.list(WHO,'abc'))).code,'invalid_cursor');
 const padded=size=>json(200,{version:1,kind:'detail',receipt:{...directReceipt(IDS[0],{},{actions:false}),pad:'x'.repeat(size)},
  capabilities:{refresh:true,download_pdf:true}});
 engine.next('/api/booking/details',padded(100000));
 assert.equal((await lookup.detail(WHO,IDS[0])).booking.request_id,IDS[0],'an answer above 65,536 bytes is read');
 assert.ok(!('pad' in (await (engine.next('/api/booking/details',padded(100000)),lookup.detail(WHO,IDS[0]))).booking));
 engine.next('/api/booking/details',padded(132000));
 assert.equal((await failure(lookup.detail(WHO,IDS[0]))).code,'invalid_response','above 131,072 bytes');
});

// ---- Chunk 04 lane K (plan chunk-04 §7 B3; docs/format-3-lookup.md): "My booking" by one-time code and private link ----
const CHALLENGE='6f1e2d3c-4b5a-4968-8776-655443322110';
const TOKEN='l1.k1.'+'A'.repeat(21)+'Q.'+'b'.repeat(64);
const sent=(changes={})=>json(200,{code:'code_sent',challenge:CHALLENGE,channel:'sms',expires_at:SERVER_NOW,resend_at:SERVER_NOW,
 sends_left:2,tries_left:5,...changes});
const verified=()=>json(200,{code:'verified',grant:'5'.repeat(64),expires_at:SERVER_NOW});
const ids=(()=>{let n=0;return {randomUUID:()=>['1','2','3','4','5','6','7','8','9'].map(d=>d.repeat(8)+'-'+d.repeat(4)+'-4'+d.repeat(3)+
 '-8'+d.repeat(3)+'-'+d.repeat(12))[n++ % 9]};})();

test('K the code and link paths are their own; the name-and-number path stays alone',()=>{
 for(const path of ['/api/booking/lookup/start','/api/booking/lookup/resend','/api/booking/lookup/check','/api/booking/lookup/list'])
  {assert.equal(codeAllowedPath(path),true,path);assert.equal(allowedPath(path),false,path);assert.equal(linkAllowedPath(path),false);}
 assert.equal(linkAllowedPath('/api/booking/link'),true);
 for(const path of ['/api/booking/link','/api/booking/details','/api/booking/lookup/','/api/booking/lookup/start?x','/api/booking/link/'])
  assert.equal(codeAllowedPath(path),false,path);
 assert.equal(linkAllowedPath('/api/booking/link?k=x'),false);
});

test('K the token is read only from the fragment, exactly once and well formed',()=>{
 assert.equal(linkToken('#k='+TOKEN),TOKEN);
 assert.equal(linkToken('#x=1&k='+TOKEN),TOKEN);
 for(const hash of ['?k='+TOKEN,'k='+TOKEN,'#k='+TOKEN+'&k='+TOKEN,'#k='+TOKEN.toUpperCase(),'#k=l1.k1.short.'+'b'.repeat(64),'',
  '#'+'k='.repeat(100)+TOKEN,null,7])assert.equal(linkToken(hash),null,String(hash).slice(0,20));
});

test('K the page takes the token off its address bar once it has read it (security review 04 L3)',()=>{
 const calls=[];
 const history=state=>({state,replaceState:(...args)=>calls.push(args)});
 const location={hash:'#k='+TOKEN,pathname:'/my-booking',search:'?lang=hi'};
 assert.equal(takeLinkToken({location,history:history(undefined)}),TOKEN);
 assert.deepEqual(calls,[[null,'','/my-booking?lang=hi']]);
 // The page's own history state is kept; a bad fragment is taken off too, and gives no token.
 assert.equal(takeLinkToken({location:{...location,hash:'#k=wrong'},history:history({step:2})}),null);
 assert.deepEqual(calls[1],[{step:2},'','/my-booking?lang=hi']);
 // Nothing to take: no call. No history to change, or no address at all: still nothing thrown.
 assert.equal(takeLinkToken({location:{...location,hash:''},history:history(null)}),null);
 assert.equal(calls.length,2);
 assert.equal(takeLinkToken({location,history:{}}),TOKEN);
 assert.equal(takeLinkToken({location,history:null}),TOKEN);
 assert.equal(takeLinkToken({location:undefined,history:history(null)}),null);
 assert.equal(takeLinkToken({location:{hash:7},history:history(null)}),null);
 assert.equal(calls.length,2);
 // By default, the page's own address and history.
 const saved={location:globalThis.location,history:globalThis.history};
 try{
  globalThis.location=location;globalThis.history=history(null);
  assert.equal(takeLinkToken(),TOKEN);
  assert.deepEqual(calls[2],[null,'','/my-booking?lang=hi']);
 }finally{globalThis.location=saved.location;globalThis.history=saved.history;}
});

test('K start → check → list → detail: the number and language, the six digits, then the kept grant',async()=>{
 const engine=createEngine();const lookup=createCodeLookup({fetcher:engine.fetcher,cryptoSource:ids});
 engine.next('/api/booking/lookup/start',sent({channel:'email'}));
 const started=await lookup.start({phone:WHO.phone,language:'hi-Latn',turnstile_token:'tok'});
 assert.equal(started.channel,'email');assert.ok(Object.isFrozen(started));
 const startBody=engine.requests[0].body;
 assert.deepEqual(Object.keys(startBody).sort(),['language','operation_id','phone','turnstile_token']);
 assert.equal(startBody.language,'hi-Latn');
 engine.next('/api/booking/lookup/check',verified());
 assert.deepEqual({...await lookup.check('123456')},{code:'verified',expires_at:SERVER_NOW},'the grant is never handed out');
 assert.deepEqual({...engine.requests[1].body,operation_id:undefined},{operation_id:undefined,challenge:CHALLENGE,code:'123456'});
 engine.next('/api/booking/lookup/list',json(200,{version:1,kind:'list',server_now:SERVER_NOW,items:[listRow(IDS[0])],next_cursor:'abc'}));
 const listed=await lookup.list();
 assert.deepEqual(engine.requests[2].body,{grant:'5'.repeat(64)});assert.equal(listed.cursor,'abc');
 engine.next('/api/booking/lookup/list',json(200,{version:1,kind:'list',server_now:SERVER_NOW,items:[],next_cursor:null}));
 await lookup.list('abc');
 assert.deepEqual(engine.requests[3].body,{grant:'5'.repeat(64),cursor:'abc'});
 engine.next('/api/booking/lookup/list',json(200,{version:1,kind:'detail',receipt:paidReceipt(IDS[0],{},{actions:false}),
  capabilities:{refresh:true,download_pdf:true}}));
 assert.equal((await lookup.detail(IDS[0])).booking.request_id,IDS[0]);
 engine.next('/api/booking/lookup/list',refusal(404,'booking_not_found'));
 assert.deepEqual({...await lookup.detail(IDS[1])},{server_now:null,booking:null});
 engine.next('/api/booking/lookup/list',refusal(403,'access_unavailable'));
 assert.equal((await failure(lookup.detail(IDS[1]))).code,'access_unavailable');
 // An ended grant is forgotten: the next read refuses before any request.
 engine.next('/api/booking/lookup/list',refusal(410,'lookup_expired'));
 assert.equal((await failure(lookup.list())).code,'lookup_expired');
 const before=engine.requests.length;
 assert.equal((await failure(lookup.list())).code,'lookup_expired');
 assert.equal((await failure(lookup.detail(IDS[0]))).code,'lookup_expired');
 assert.equal(engine.requests.length,before);
});

test('K a lost answer keeps the operation; resend and reset; inputs and answers checked strictly',async()=>{
 const engine=createEngine();const lookup=createCodeLookup({fetcher:engine.fetcher,cryptoSource:ids});
 assert.equal((await failure(lookup.resend())).code,'code_expired');
 assert.equal((await failure(lookup.check('123456'))).code,'code_expired');
 engine.next('/api/booking/lookup/start','network',sent());
 assert.equal((await failure(lookup.start({phone:WHO.phone,language:'en'}))).code,'temporarily_unavailable');
 await lookup.start({phone:WHO.phone,language:'en'});
 assert.equal(engine.requests[0].body.operation_id,engine.requests[1].body.operation_id,'the retry reuses its operation');
 assert.ok(!('turnstile_token' in engine.requests[1].body));
 engine.next('/api/booking/lookup/resend',sent({sends_left:1}));
 assert.equal((await lookup.resend()).sends_left,1);
 assert.deepEqual(Object.keys(engine.requests[2].body).sort(),['challenge','operation_id']);
 engine.next('/api/booking/lookup/check',refusal(422,'code_wrong',{tries_left:3}));
 const wrong=await failure(lookup.check('000000'));
 assert.equal(wrong.code,'code_wrong');assert.equal(wrong.triesLeft,3);
 lookup.reset();
 assert.equal((await failure(lookup.resend())).code,'code_expired');
 for(const input of [{phone:'98000',language:'en'},{phone:WHO.phone,language:'fr'},{phone:WHO.phone,language:'en',turnstile_token:''}])
  assert.equal((await failure(lookup.start(input))).code,'invalid_request',JSON.stringify(input));
 assert.deepEqual([...(await failure(lookup.start({phone:'x',language:'x'}))).fields],['phone','language']);
 assert.equal((await failure(lookup.check('12345'))).code,'invalid_request');
 assert.equal((await failure(lookup.list('a b'))).code,'invalid_request');
 assert.equal((await failure(lookup.detail('not-an-id'))).code,'invalid_request');
 for(const answer of [sent({channel:'whatsapp'}),sent({phone:WHO.phone}),sent({sends_left:3}),json(200,{code:'code_sent'})]){
  engine.next('/api/booking/lookup/start',answer);
  assert.equal((await failure(lookup.start({phone:WHO.phone,language:'en'}))).code,'invalid_response');
 }
 engine.next('/api/booking/lookup/start',refusal(503,'lookup_unavailable'));
 assert.equal((await failure(lookup.start({phone:WHO.phone,language:'en'}))).code,'lookup_unavailable');
 engine.next('/api/booking/lookup/start',sent());
 await lookup.start({phone:WHO.phone,language:'en'});
 engine.next('/api/booking/lookup/check',json(200,{code:'verified',grant:'G'.repeat(64),expires_at:SERVER_NOW}));
 assert.equal((await failure(lookup.check('123456'))).code,'invalid_response');
 assert.throws(()=>createCodeLookup({fetcher:null}),Format3Error);
 assert.throws(()=>createCodeLookup({fetcher:engine.fetcher,cryptoSource:{}}),Format3Error);
 const bad=createCodeLookup({fetcher:engine.fetcher,cryptoSource:{randomUUID:()=>'not-a-uuid'}});
 assert.equal((await failure(bad.start({phone:WHO.phone,language:'en'}))).code,'invalid_configuration');
});

test('K a reset during a start or check keeps the step forgotten',async()=>{
 const engine=createEngine();const lookup=createCodeLookup({fetcher:engine.fetcher,cryptoSource:ids});
 engine.next('/api/booking/lookup/start',()=>{lookup.reset();return sent();});
 await lookup.start({phone:WHO.phone,language:'en'});
 assert.equal((await failure(lookup.resend())).code,'code_expired');
 engine.next('/api/booking/lookup/start',sent());
 await lookup.start({phone:WHO.phone,language:'en'});
 engine.next('/api/booking/lookup/check',()=>{lookup.reset();return verified();});
 await lookup.check('123456');
 assert.equal((await failure(lookup.list())).code,'lookup_expired');
});

test('K the link: the token alone is posted; the receipt facts come back; every bad link is link_unavailable',async()=>{
 const engine=createEngine();const link=createLinkLookup({fetcher:engine.fetcher});
 engine.next('/api/booking/link',json(200,{version:1,kind:'detail',receipt:directReceipt(IDS[2],{},{actions:false}),
  capabilities:{refresh:true,download_pdf:true}}));
 const opened=await link.open(TOKEN);
 assert.deepEqual(engine.requests[0].body,{token:TOKEN});assert.equal(engine.requests[0].query.k,undefined);
 assert.equal(opened.booking.request_id,IDS[2]);assert.ok(Object.isFrozen(opened));
 engine.next('/api/booking/link',refusal(404,'link_unavailable'));
 const ended=await failure(link.open(TOKEN));
 assert.ok(ended instanceof Format3Error && ended.code==='link_unavailable' && ended.status===404);
 const before=engine.requests.length;
 for(const token of ['', 'l1.k1.short.'+'b'.repeat(64), null])assert.equal((await failure(link.open(token))).code,'link_unavailable');
 assert.equal(engine.requests.length,before,'a malformed token is never posted');
 for(const answer of [json(200,{version:1,kind:'detail',receipt:null,capabilities:{refresh:true,download_pdf:true}}),
  json(200,{version:1,kind:'list',receipt:directReceipt(IDS[2],{},{actions:false}),capabilities:{refresh:true,download_pdf:true}})]){
  engine.next('/api/booking/link',answer);
  assert.equal((await failure(link.open(TOKEN))).code,'invalid_response');
 }
});
