// Owed by the format 3 panel session (tests-owed.md H3): hosting/site-purge.mjs, the website's page-clearing endpoint,
// as a Node test (the p4 matrix), and the engine's Python signer (engine/appointment_system/site_purge.py) agreeing with
// this file's signature. No network: a pretend purge. Run from the release folder:
// node --test tests/owed-panel-site-purge.test.mjs   (BOOKING_PYTHON may name the Python to run; default python3)
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {createHmac,randomBytes} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {handleSitePurge,signSitePurge,PURGE_TAG,MAX_BODY} from '../hosting/site-purge.mjs';

const ORIGIN='https://site.example.test';
const KEY='synthetic-purge-key-'+'a'.repeat(30);   // 50 characters of the key alphabet
const REVISION='9'.repeat(64);
const NOW=1_900_000_000_000;
const SECONDS=Math.floor(NOW/1000);

function harness(options={}){
 const purged=[];
 const purge=options.purge ?? (async tags=>{purged.push(tags);});
 const call=async({method='POST',body,headers={},init={}}={})=>{
  const request=new Request(ORIGIN+'/site/clear-pages',{method,headers:{'content-type':'application/json',...headers},
   ...(body===undefined || ['GET','HEAD'].includes(method)?{}:{body}),...init});
  const response=await handleSitePurge(request,{origin:ORIGIN,key:KEY,purge,now:()=>NOW,...options.settings});
  const text=await response.text();
  return {status:response.status,code:JSON.parse(text).code,headers:response.headers};
 };
 return {purged,call};
}
const signed=async(fields={revision:REVISION,timestamp:SECONDS},{key=KEY,origin=ORIGIN}={})=>({body:JSON.stringify(fields),
 headers:{'x-site-purge-signature':await signSitePurge({origin,key,revision:fields.revision,timestamp:fields.timestamp})}});
const HEADERS={'content-type':'application/json','cache-control':'no-store','referrer-policy':'no-referrer','x-content-type-options':'nosniff'};
const assertHeaders=(answer,label)=>{for(const [name,value] of Object.entries(HEADERS))assert.equal(answer.headers.get(name),value,label+': '+name);};

test('H3 a good call clears the tag abs-public once: 200 cleared, with or without charset',async()=>{
 const {purged,call}=harness();
 const answer=await call(await signed());
 assert.equal(answer.status,200);assert.equal(answer.code,'cleared');assertHeaders(answer,'good');
 assert.deepEqual(purged,[['abs-public']]);assert.equal(PURGE_TAG,'abs-public');
 for(const type of ['application/json; charset=utf-8','application/json;charset=UTF-8','APPLICATION/JSON']){
  const good=await signed();
  assert.equal((await call({...good,headers:{...good.headers,'content-type':type}})).status,200,type);
 }
 assert.equal(purged.length,4);
 assert.equal(MAX_BODY,1024);
});

test('H3 the signature and the 60-second window: one code, signature_invalid, and nothing cleared',async()=>{
 const {purged,call}=harness();
 const good=await signed();
 const cases={
  'a wrong key':await signed(undefined,{key:'b'.repeat(43)}),
  'no signature':{body:good.body},
  'a signature not hex':{body:good.body,headers:{'x-site-purge-signature':'z'.repeat(64)}},
  'a signature in upper case':{body:good.body,headers:{'x-site-purge-signature':good.headers['x-site-purge-signature'].toUpperCase()}},
  'a short signature':{body:good.body,headers:{'x-site-purge-signature':good.headers['x-site-purge-signature'].slice(1)}},
  'a timestamp 61 s old':await signed({revision:REVISION,timestamp:SECONDS-61}),
  'a timestamp 61 s ahead':await signed({revision:REVISION,timestamp:SECONDS+61}),
  'signed for another revision':{body:JSON.stringify({revision:'8'.repeat(64),timestamp:SECONDS}),headers:good.headers},
  'signed for another timestamp':{body:JSON.stringify({revision:REVISION,timestamp:SECONDS-1}),headers:good.headers},
  'signed for another origin':await signed(undefined,{origin:'https://other.example.test'}),
 };
 for(const [name,request] of Object.entries(cases)){
  const answer=await call(request);
  assert.equal(answer.status,401,name);assert.equal(answer.code,'signature_invalid',name);assertHeaders(answer,name);
 }
 assert.equal(purged.length,0);
 for(const offset of [-60,60]){
  assert.equal((await call(await signed({revision:REVISION,timestamp:SECONDS+offset}))).status,200,'exactly '+offset+' s');
 }
 assert.equal(purged.length,2);
});

test('H3 the body: size declared and streamed, exact keys and types, JSON, UTF-8 and the content type',async()=>{
 const {purged,call}=harness();
 const good=await signed();
 const oversize=JSON.stringify({revision:REVISION,timestamp:SECONDS,pad:'x'.repeat(1000)});
 assert.ok(new TextEncoder().encode(oversize).length>MAX_BODY);
 const answer=await call({body:oversize,headers:good.headers});
 assert.equal(answer.status,413);assert.equal(answer.code,'too_large');assertHeaders(answer,'declared');
 const stream=new ReadableStream({start(controller){for(let i=0;i<5;i+=1)controller.enqueue(new TextEncoder().encode('x'.repeat(300)));controller.close();}});
 const streamed=await call({body:stream,headers:good.headers,init:{duplex:'half'}});
 assert.equal(streamed.status,413,'streamed without a length');assert.equal(streamed.code,'too_large');
 const exact=JSON.stringify({revision:REVISION,timestamp:SECONDS})+' '.repeat(MAX_BODY-JSON.stringify({revision:REVISION,timestamp:SECONDS}).length);
 assert.equal(new TextEncoder().encode(exact).length,MAX_BODY);
 assert.equal((await call({body:exact,headers:good.headers})).status,200,'exactly 1024 bytes');
 // The declared length is read before the body (a request object as a host hands it, with its own headers).
 const declared=async length=>{const response=await handleSitePurge({method:'POST',body:new Response(good.body).body,
  headers:new Headers({...good.headers,'content-type':'application/json','content-length':length})},
  {origin:ORIGIN,key:KEY,purge:async tags=>{purged.push(tags);},now:()=>NOW});
  return {status:response.status,code:JSON.parse(await response.text()).code};};
 assert.deepEqual(await declared('12a'),{status:400,code:'invalid_request'},'a malformed length');
 assert.deepEqual(await declared('-1'),{status:400,code:'invalid_request'},'a negative length');
 assert.deepEqual(await declared('12345678901'),{status:400,code:'invalid_request'},'an 11-digit length');
 assert.deepEqual(await declared('1025'),{status:413,code:'too_large'},'a declared length past the limit');
 assert.deepEqual(await declared(String(good.body.length)),{status:200,code:'cleared'},'a true length');
 const refusals={
  'an extra field':await signed({revision:REVISION,timestamp:SECONDS,extra:1}),
  'a missing field':{body:JSON.stringify({revision:REVISION}),headers:good.headers},
  'a revision in upper case':await signed({revision:'A'.repeat(64),timestamp:SECONDS}),
  'a short revision':await signed({revision:'9'.repeat(63),timestamp:SECONDS}),
  'a timestamp as text':{body:JSON.stringify({revision:REVISION,timestamp:String(SECONDS)}),headers:good.headers},
  'a fractional timestamp':{body:JSON.stringify({revision:REVISION,timestamp:SECONDS+0.5}),headers:good.headers},
  'a negative timestamp':{body:JSON.stringify({revision:REVISION,timestamp:-1}),headers:good.headers},
  'a revision as a number':{body:JSON.stringify({revision:9,timestamp:SECONDS}),headers:good.headers},
  'an array':{body:JSON.stringify([REVISION,SECONDS]),headers:good.headers},
  'JSON null':{body:'null',headers:good.headers},
  'not JSON':{body:'revision='+REVISION,headers:good.headers},
  'an empty body':{body:'',headers:good.headers},
  'invalid UTF-8':{body:new Uint8Array([0x7b,0xff,0x7d]),headers:good.headers},
  'text/plain':{body:good.body,headers:{...good.headers,'content-type':'text/plain'}},
  'another charset':{body:good.body,headers:{...good.headers,'content-type':'application/json; charset=latin1'}},
  'no content type':{body:good.body,headers:{...good.headers,'content-type':''}},
 };
 for(const [name,request] of Object.entries(refusals)){
  const each=await call(request);
  assert.equal(each.status,400,name);assert.equal(each.code,'invalid_request',name);assertHeaders(each,name);
 }
 assert.equal(purged.length,2,'only the exact 1024-byte call and the truly declared one cleared');
});

test('H3 methods, missing settings and a failing purge',async()=>{
 const {purged,call}=harness();
 const good=await signed();
 for(const method of ['GET','PUT','DELETE','PATCH','HEAD']){
  const request=new Request(ORIGIN+'/site/clear-pages',{method,headers:good.headers,...(['GET','HEAD'].includes(method)?{}:{body:good.body})});
  const response=await handleSitePurge(request,{origin:ORIGIN,key:KEY,purge:async()=>{},now:()=>NOW});
  assert.equal(response.status,405,method);assert.equal(response.headers.get('allow'),'POST',method);
  assert.equal(JSON.parse(await response.text()).code,'method_not_allowed',method);
  assert.equal(response.headers.get('cache-control'),'no-store');
 }
 for(const [name,settings] of Object.entries({'no key':{key:undefined},'an empty key':{key:''},'a short key':{key:'a'.repeat(42)},
   'a key with a dot':{key:'a'.repeat(42)+'.'},'no origin':{origin:undefined},'an http origin':{origin:'http://site.example.test'},
   'an origin with a path':{origin:ORIGIN+'/'},'no purge':{purge:undefined},'a purge that is not a function':{purge:'tag'}})){
  const answer=await harness({settings}).call(good);
  assert.equal(answer.status,503,name);assert.equal(answer.code,'temporarily_unavailable',name);assertHeaders(answer,name);
 }
 const failing=await harness({purge:async()=>{throw new Error('host refused');}}).call(good);
 assert.equal(failing.status,503);assert.equal(failing.code,'temporarily_unavailable');
 const throwing=await harness({purge:()=>{throw new Error('at once');}}).call(good);
 assert.equal(throwing.status,503);
 // A replay inside the window only clears the cache again.
 assert.equal((await call(good)).status,200);assert.equal((await call(good)).status,200);
 assert.equal(purged.length,2);
 // A clock that cannot be read never clears.
 const noClock=await harness({settings:{now:()=>Number.NaN}}).call(good);
 assert.equal(noClock.status,401);
});

test('H3 the signature is HMAC-SHA-256 of site-purge|origin|timestamp|revision, and the engine\'s Python signer agrees',async()=>{
 const key='c'.repeat(20)+'-'+'D'.repeat(22)+'_e';
 const revision='0123456789abcdef'.repeat(4);
 const mine=await signSitePurge({origin:ORIGIN,key,revision,timestamp:SECONDS});
 assert.match(mine,/^[a-f0-9]{64}$/);
 assert.equal(mine,createHmac('sha256',Buffer.from(key,'utf8')).update(`site-purge|${ORIGIN}|${SECONDS}|${revision}`).digest('hex'));
 const engine=fileURLToPath(new URL('../engine/',import.meta.url));
 const python=process.env.BOOKING_PYTHON || 'python3';
 const run=spawnSync(python,['-I','-B','-c','import sys;sys.path.insert(0,sys.argv[1]);'
  +'from appointment_system.site_purge import SitePurge;'
  +'p=SitePurge(sys.argv[2]+"/site/clear-pages",sys.argv[3],sys.argv[2]);print(p.signature(sys.argv[4],int(sys.argv[5])))',
  engine,ORIGIN,key,revision,String(SECONDS)],{encoding:'utf8',timeout:30000,env:{PATH:process.env.PATH,PYTHONDONTWRITEBYTECODE:'1'}});
 assert.equal(run.status,0,'the Python signer ran');
 assert.equal(run.stdout.trim(),mine,'the engine and the website sign alike');
 const {purged,call}=harness({settings:{key}});
 const fromPython={body:JSON.stringify({revision,timestamp:SECONDS}),headers:{'x-site-purge-signature':run.stdout.trim()}};
 assert.equal((await call(fromPython)).status,200,'the website accepts the engine\'s call');
 assert.equal(purged.length,1);
 const fresh=randomBytes(32).toString('base64url');
 assert.equal(await signSitePurge({origin:ORIGIN,key:fresh,revision,timestamp:SECONDS}),
  createHmac('sha256',fresh).update(`site-purge|${ORIGIN}|${SECONDS}|${revision}`).digest('hex'));
});
