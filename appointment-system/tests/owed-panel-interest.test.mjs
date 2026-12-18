// Owed by the format 3 panel session: tests-owed.md B5 (the course interest's request-id lifecycle in
// browser/enquiry/interest.mjs: the identity leaves out turnstile_token; a reference left by an earlier page is dropped)
// and K3's interest half (review (a) I1: please_wait, turnstile_required and turnstile_unavailable drop the reference only
// while it never had an unknown outcome). Run from the release folder: node --test tests/owed-panel-interest.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createInterestSender,Format3Error} from '../browser/enquiry/interest.mjs';
import {INSTALLATION,ENVIRONMENT,createEngine,memoryStorage,json,refusal,failure} from './owed-panel-fixture.mjs';

const KEY=`appointment:${INSTALLATION}:${ENVIRONMENT}:enquiry:interest:v1`;
const values=(changes={})=>({teacher_id:'tara',offer_id:'evening-course',name:'Nila Varma',phone:'+919800000456',email:null,
 topics:['basics'],note:'',consent:true,language:'en',turnstile_token:'synthetic.token-one',...changes});
const DEFINITE={enquiry_closed:404,offer_unavailable:409,request_conflict:409,interest_limit_reached:429,invalid_request:422,
 contact_unavailable:503,access_unavailable:403,json_required:415,request_too_large:413,website_address_required:421};
const BEFORE={please_wait:429,turnstile_required:409,turnstile_unavailable:503};
const UNKNOWN={
 'no answer':()=>'network',temporarily_unavailable:()=>refusal(503,'temporarily_unavailable'),
 request_pending:()=>refusal(503,'request_pending'),'a malformed 200':()=>json(200,{code:'ok'}),
 page_unavailable:()=>refusal(404,'page_unavailable'),'a code this page does not know':()=>refusal(409,'something_new'),
};

function page({storage=memoryStorage(),engine=createEngine()}={}){
 const sender=createInterestSender({installation_id:INSTALLATION,environment:ENVIRONMENT,storage,fetcher:engine.fetcher});
 return {sender,engine,storage,sends:()=>engine.sent('/api/interest/start')};
}

test('B5 the request: the request id with the ten values, the receipt header, and the reference dropped once received',async()=>{
 const view=page();
 assert.deepEqual({...await view.sender.send(values())},{state:'received'});
 const [sent]=view.sends();
 assert.match(sent.headers['x-enquiry-receipt'],/^q1\.kq1\.[A-Za-z0-9_-]{43}$/);
 assert.deepEqual(sent.body,{request_id:sent.body.request_id,...values()});
 assert.equal(view.sender.saved(),false);assert.equal(view.storage.map.size,0);
 assert.ok(!JSON.stringify([...view.storage.map]).includes('Nila'),'nothing typed is stored');
 await view.sender.send(values());
 assert.notEqual(view.sends()[1].body.request_id,sent.body.request_id,'a received interest ends its request id');
 assert.equal(view.engine.sent('/api/contact/policy').length,1,'the receipt key is read once per page');
});

test('B5 the identity leaves out the Turnstile token: a retry with a new token replays the same request id',async()=>{
 for(const [name,give] of Object.entries(UNKNOWN)){
  const view=page();
  view.engine.next('/api/interest/start',give());
  await failure(view.sender.send(values()));
  assert.equal(view.sender.saved(),true,name+': kept');
  await view.sender.send(values({turnstile_token:'synthetic.token-two'}));
  const [first,again]=view.sends();
  assert.equal(again.body.request_id,first.body.request_id,name+': the same request id');
  assert.equal(again.headers['x-enquiry-receipt'],first.headers['x-enquiry-receipt'],name+': the same receipt');
  assert.equal(again.body.turnstile_token,'synthetic.token-two',name+': with its new token');
  assert.equal(view.sender.saved(),false,name+': dropped once received');
 }
});

test('B5 other values after an unknown outcome start a new request id; the old reference is dropped first',async()=>{
 // Chunk 04 (B1, RD-95): `hi-Latn` (a Hinglish page) is sent as it is.
 for(const changes of [{name:'Nila V'},{topics:[]},{offer_id:null,topics:[]},{email:'nila@example.test'},{language:'hi'},{language:'hi-Latn'},
  {note:'Evenings.'}]){
  const view=page();
  view.engine.next('/api/interest/start','network');
  await failure(view.sender.send(values()));
  await view.sender.send(values(changes));
  const [first,again]=view.sends();
  assert.notEqual(again.body.request_id,first.body.request_id,JSON.stringify(changes));
  assert.notEqual(again.headers['x-enquiry-receipt'],first.headers['x-enquiry-receipt']);
  assert.deepEqual(again.body,{request_id:again.body.request_id,...values(changes)});
 }
});

test('B5 a reference left by an earlier page is dropped: the same values start a new request id',async()=>{
 const storage=memoryStorage();
 const earlier=page({storage});
 earlier.engine.next('/api/interest/start','network');
 await failure(earlier.sender.send(values()));
 const left=earlier.sends()[0].body.request_id;
 const later=page({storage});
 assert.equal(later.sender.saved(),true,'the earlier page\'s reference is seen');
 await later.sender.send(values());
 assert.notEqual(later.sends()[0].body.request_id,left);
 assert.equal(later.sender.saved(),false);
 // forget() on load drops it without a request.
 const third=page({storage});
 earlier.engine.next('/api/interest/start','network');
 await failure(earlier.sender.send(values({name:'Nila Again'})));
 assert.equal(third.sender.saved(),true);
 third.sender.forget();
 assert.equal(third.sender.saved(),false);assert.equal(third.engine.requests.length,0);
 // An unreadable reference is removed (only this channel's own key) and a new one made.
 const broken=memoryStorage();
 broken.setItem(KEY,'{broken');broken.setItem('another:key','kept');
 const view=page({storage:broken});
 assert.equal(view.sender.saved(),false,'an unreadable reference is not reported as kept');
 await view.sender.send(values());
 assert.equal(view.sends().length,1);assert.equal(broken.getItem('another:key'),'kept');
 assert.equal(broken.getItem(KEY),null);
});

test('B5 definite refusals drop the reference; unknown outcomes keep it',async()=>{
 for(const [code,status] of Object.entries(DEFINITE)){
  const view=page();
  view.engine.next('/api/interest/start',refusal(status,code));
  const error=await failure(view.sender.send(values()));
  assert.ok(error instanceof Format3Error && error.code===code && error.status===status,code);
  assert.equal(view.sender.saved(),false,code+': dropped');
  await view.sender.send(values());
  assert.notEqual(view.sends()[1].body.request_id,view.sends()[0].body.request_id,code+': a new request id');
 }
 // Definite after an unknown outcome still drops.
 const view=page();
 view.engine.next('/api/interest/start','network',refusal(409,'offer_unavailable'));
 await failure(view.sender.send(values()));
 await failure(view.sender.send(values()));
 assert.equal(view.sender.saved(),false);
 // A failed policy read makes no reference and is tried again.
 const flaky=page();
 flaky.engine.next('/api/contact/policy',refusal(503,'temporarily_unavailable'));
 assert.equal((await failure(flaky.sender.send(values()))).code,'temporarily_unavailable');
 assert.equal(flaky.sender.saved(),false);assert.equal(flaky.sends().length,0);
 await flaky.sender.send(values());
 assert.equal(flaky.engine.sent('/api/contact/policy').length,2);
});

test('K3 interest: please_wait and the Turnstile answers drop a fresh reference, and keep one that had an unknown outcome',async()=>{
 for(const [code,status] of Object.entries(BEFORE)){
  const fresh=page();
  fresh.engine.next('/api/interest/start',refusal(status,code,code==='please_wait'?{headers:{'retry-after':'30'}}:{}));
  const error=await failure(fresh.sender.send(values()));
  assert.equal(error.code,code);
  if(code==='please_wait')assert.equal(error.retryAfter,30);
  assert.equal(fresh.sender.saved(),false,code+' on a fresh reference: dropped');
  for(const [kind,give] of Object.entries(UNKNOWN)){
   const label=kind+' then '+code;
   const view=page();
   view.engine.next('/api/interest/start',give(),refusal(status,code));
   await failure(view.sender.send(values()));
   await failure(view.sender.send(values()));
   assert.equal(view.sender.saved(),true,label+': kept');
   await view.sender.send(values());
   const sends=view.sends();
   assert.equal(sends.length,3,label);
   assert.ok(sends.every(request=>request.bodyText===sends[0].bodyText
    && request.headers['x-enquiry-receipt']===sends[0].headers['x-enquiry-receipt']),label+': the same request byte for byte');
   assert.equal(view.sender.saved(),false,label+': dropped once received');
  }
 }
});
