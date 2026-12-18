// The display-state object itself, run in node on node's own SQLite in place of the Durable Object's SQL storage (the
// same statements, one transaction per change). It complements worker-state.test.mjs, which drives the same object
// inside the Workers runtime: here every refusal and every route of the object and of its forwarding function is
// asserted directly (signed answers, conflicts, the restore barrier, damaged storage, a missing binding).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHmac,createHash,randomUUID} from 'node:crypto';
import {DatabaseSync} from 'node:sqlite';
import {BookingProductState,canonical,productObject,serviceState} from '../worker/service-state.mjs';

const keys={read:Buffer.alloc(32,21),publish:Buffer.alloc(32,22),reconcile:Buffer.alloc(32,23)};
const encoded=value=>value.toString('base64url')+'=';
const env={BOOKING_INSTALLATION_ID:'891d05ec-8ab2-4a87-b537-1c30f2b694b6',BOOKING_PROJECT_ID:'example-practice',
 BOOKING_ENVIRONMENT:'test',BOOKING_PUBLIC_ORIGIN:'https://practice.example.test',
 BOOKING_CONTROL_READ_KEY:encoded(keys.read),BOOKING_CONTROL_PUBLISH_KEY:encoded(keys.publish),BOOKING_CONTROL_RECONCILE_KEY:encoded(keys.reconcile)};
const declared={installation_id:env.BOOKING_INSTALLATION_ID,project:env.BOOKING_PROJECT_ID,environment:'test',origin:env.BOOKING_PUBLIC_ORIGIN};
const sign=(purpose,body,secret)=>createHmac('sha256',secret).update('booking-product:'+declared.installation_id+':test:v1:'+purpose+':'+canonical(body)).digest('hex');
const snapshot=change=>({version:1,...declared,enabled:false,restore_generation:first,generation_sequence:'1',revision:'1',activation_epoch:epoch,...change});
const first=randomUUID(),epoch=randomUUID(),nonce='a'.repeat(64);

function storage(){
 const db=new DatabaseSync(':memory:');
 return {db,sql:{exec(query,...bindings){const statement=db.prepare(query);
   if(/^\s*SELECT/i.test(query)){const rows=statement.all(...bindings).map(row=>({...row}));return {toArray:()=>rows};}
   statement.run(...bindings);return {toArray:()=>[]};}},
  transactionSync(work){db.exec('BEGIN');try{const result=work();db.exec('COMMIT');return result;}catch(error){db.exec('ROLLBACK');throw error;}}};
}
function object(environment=env){const store=storage();return {store,state:new BookingProductState({storage:store},environment)};}
const body=(purpose,value,extra={})=>({version:1,installation_id:declared.installation_id,project:declared.project,environment:'test',
 purpose,operation_id:randomUUID(),issued_at_ms:Date.now(),snapshot:value,...extra});
function post(target,purpose,payload,{secret=keys[purpose],headers={},raw=null}={}){
 return target.fetch(new Request('https://worker.example.test/service-control/'+purpose,{method:'POST',
  headers:{'content-type':'application/json','x-booking-control-signature':sign(purpose,payload,secret),...headers},body:raw??canonical(payload)}));
}
const initialize=(target,value=snapshot(),extra={})=>post(target,'reconcile',body('reconcile',value,{action:'initialize',expected_generation:null,...extra}));
const read=(target,value=nonce)=>target.fetch(new Request('https://worker.example.test/service-state',{headers:{'x-booking-state-nonce':value}}));
const recovery=target=>target.fetch(new Request('https://worker.example.test/internal/recovery-state'));
async function refused(response,status,code){assert.equal(response.status,status);assert.deepEqual(await response.json(),{code});
 assert.equal(response.headers.get('cache-control'),'no-store');}

test('nothing is served before the first OFF setup, and only the declared routes exist',async()=>{
 const {state}=object();
 await refused(await read(state),503,'state_reconciliation_required');await refused(await recovery(state),503,'state_reconciliation_required');
 await refused(await state.fetch(new Request('https://worker.example.test/service-state?x=1')),400,'state_request_invalid');
 await refused(await read(state,'A'.repeat(64)),400,'state_request_invalid');
 await refused(await state.fetch(new Request('https://worker.example.test/service-control/publish')),404,'not_found');
 await refused(await state.fetch(new Request('https://worker.example.test/other',{method:'POST'})),404,'not_found');
 await refused(await post(state,'publish',body('publish',snapshot())),503,'state_reconciliation_required');
});

test('the first OFF setup, reads and publications are signed with their own keys and never go backwards',async()=>{
 const {state}=object();
 const setup=await initialize(state);assert.equal(setup.status,200);const ack=await setup.json();
 assert.equal(ack.purpose,'reconcile-ack');assert.equal(ack.reconcile_pending,false);
 const {signature,...signed}=ack;assert.equal(signature,sign('reconcile-ack',signed,keys.reconcile));
 assert.equal(ack.snapshot_hash,createHash('sha256').update(canonical(snapshot())).digest('hex'));
 assert.deepEqual((({idle,pending})=>({idle,pending}))(await (await recovery(state)).json()),{idle:true,pending:false});
 const reading=await (await read(state)).json();assert.equal(reading.nonce,nonce);assert.deepEqual(reading.snapshot,snapshot());
 const {signature:readSignature,...readSigned}=reading;assert.equal(readSignature,sign('read',readSigned,keys.read));
 assert.equal((await post(state,'publish',body('publish',snapshot({enabled:true,revision:'2'})))).status,200);
 assert.equal((await (await recovery(state)).json()).idle,false);
 await refused(await post(state,'publish',body('publish',snapshot({revision:'1'}))),409,'state_revision_conflict');
 await refused(await post(state,'publish',body('publish',snapshot({revision:'2'}))),409,'state_revision_conflict');
 await refused(await post(state,'publish',body('publish',snapshot({revision:'3',generation_sequence:'2'}))),409,'state_generation_conflict');
 assert.equal((await post(state,'publish',body('publish',snapshot({enabled:true,revision:'2'})))).status,200);
 await refused(await initialize(state),409,'state_generation_conflict');
 assert.equal((await (await read(state)).json()).snapshot.revision,'2');
});

test('a maintenance operation replays exactly, and its identifier cannot carry another change',async()=>{
 const {state}=object(),operation=randomUUID(),payload=body('reconcile',snapshot(),{operation_id:operation,action:'initialize',expected_generation:null});
 assert.equal((await post(state,'reconcile',payload)).status,200);
 const replay=await post(state,'reconcile',{...payload,issued_at_ms:Date.now()});assert.equal(replay.status,200);
 assert.deepEqual((await replay.json()).snapshot,snapshot());
 await refused(await post(state,'reconcile',{...payload,snapshot:snapshot({revision:'5'})}),409,'state_operation_conflict');
 await refused(await post(state,'reconcile',body('reconcile',snapshot(),{action:'reset',expected_generation:null})),400,'state_request_invalid');
});

test('the restore barrier holds reads and ON until the new generation is published OFF',async()=>{
 const {state}=object();assert.equal((await initialize(state)).status,200);
 const second=randomUUID(),barrier=snapshot({restore_generation:second,generation_sequence:'2',revision:'0'});
 const advance=extra=>post(state,'reconcile',body('reconcile',barrier,{action:'advance_generation',expected_generation:first,...extra}));
 await refused(await advance({expected_generation:randomUUID()}),409,'state_generation_conflict');
 const accepted=await advance();assert.equal(accepted.status,200);assert.equal((await accepted.json()).reconcile_pending,true);
 assert.equal((await (await recovery(state)).json()).pending,true);
 await refused(await read(state),503,'state_reconciliation_required');
 await refused(await post(state,'publish',body('publish',snapshot({restore_generation:second,generation_sequence:'2',revision:'1',enabled:true}))),
  503,'state_reconciliation_required');
 assert.equal((await post(state,'publish',body('publish',snapshot({restore_generation:second,generation_sequence:'2',revision:'1'})))).status,200);
 const reading=await (await read(state)).json();assert.equal(reading.reconcile_pending,false);assert.equal(reading.snapshot.restore_generation,second);
 await refused(await post(state,'reconcile',body('reconcile',snapshot({restore_generation:randomUUID(),generation_sequence:'4',revision:'0'}),
  {action:'advance_generation',expected_generation:second})),409,'state_generation_conflict');
});

test('unsigned, stale, foreign, ambiguous or oversized requests change nothing',async()=>{
 const {state}=object();assert.equal((await initialize(state)).status,200);
 const valid=body('publish',snapshot({enabled:true,revision:'2'}));
 await refused(await post(state,'publish',valid,{secret:keys.reconcile}),401,'state_unauthorized');
 await refused(await post(state,'publish',valid,{headers:{'x-booking-control-signature':'not-hex'}}),401,'state_unauthorized');
 await refused(await post(state,'publish',{...valid,issued_at_ms:Date.now()-60_001}),400,'state_request_invalid');
 await refused(await post(state,'publish',{...valid,environment:'production'}),400,'state_request_invalid');
 await refused(await post(state,'publish',{...valid,extra:1}),400,'state_request_invalid');
 await refused(await post(state,'publish',valid,{headers:{'content-type':'text/plain'}}),400,'state_invalid');
 await refused(await post(state,'publish',valid,{headers:{'content-encoding':'gzip'}}),400,'state_invalid');
 await refused(await post(state,'publish',valid,{raw:canonical(valid).replace('{','{ ')}),400,'state_invalid');
 await refused(await post(state,'publish',valid,{raw:'{"pad":"'+'x'.repeat(4100)+'"}'}),400,'state_invalid');
 await refused(await post(state,'publish',body('publish',snapshot({revision:'2',enabled:'yes'}))),400,'state_invalid');
 assert.equal((await (await read(state)).json()).snapshot.enabled,false);
});

test('damaged storage and a broken key are refused, never served as a state',async()=>{
 const {store,state}=object();assert.equal((await initialize(state)).status,200);
 store.db.prepare('UPDATE product_state SET snapshot=? WHERE singleton=1').run('{"version":2}');
 await refused(await recovery(state),503,'state_unavailable');
 // A damaged stored row is this object's fault, never the caller's: the public read answers it as unavailable, as the
 // recovery read does (lane F11: it was a 400 `state_invalid`, the code of an invalid request; E7/removed-tests.md).
 await refused(await read(state),503,'state_unavailable');
 // The room's publication and reconciliation meet it the same way, and the damaged row is not replaced.
 await refused(await post(state,'publish',body('publish',snapshot({revision:'2'}))),503,'state_unavailable');
 await refused(await initialize(state),503,'state_unavailable');
 assert.equal(store.db.prepare('SELECT snapshot FROM product_state WHERE singleton=1').get().snapshot,'{"version":2}');
 // Read under a misconfigured installation, a stored row keeps the configuration's own code.
 await refused(await read(new BookingProductState({storage:store},{...env,BOOKING_PUBLIC_ORIGIN:'not an origin'})),503,'state_configuration');
 const misconfigured=object({...env,BOOKING_CONTROL_READ_KEY:'short'}).state;
 assert.equal((await initialize(misconfigured)).status,200);await refused(await read(misconfigured),503,'state_configuration');
 const padded=object({...env,BOOKING_CONTROL_READ_KEY:'A'.repeat(42)+'B='}).state;
 assert.equal((await initialize(padded)).status,200);await refused(await read(padded),503,'state_configuration');
});

test('the forwarding function serves only the public state paths of this installation\'s one object',async()=>{
 assert.equal(await serviceState(new Request('https://worker.example.test/internal/recovery-state'),env),null);
 assert.equal(await serviceState(new Request('https://worker.example.test/wake'),env),null);
 await refused(await serviceState(new Request('https://worker.example.test/service-state'),env),503,'state_configuration');
 assert.throws(()=>productObject(env),/state_configuration/);
 const names=[],{state}=object();
 const binding={idFromName:name=>{names.push(name);return 'object-id';},get:id=>{assert.equal(id,'object-id');return state;}};
 await refused(await serviceState(new Request('https://worker.example.test/service-state',{headers:{'x-booking-state-nonce':nonce}}),
  {...env,BOOKING_PRODUCT_STATE:binding}),503,'state_reconciliation_required');
 assert.deepEqual(names,['booking-product:'+declared.installation_id+':test']);
 const broken={idFromName:()=>{throw Error('Synthetic binding failure');},get(){}};
 await refused(await serviceState(new Request('https://worker.example.test/service-control/publish',{method:'POST'}),
  {...env,BOOKING_PRODUCT_STATE:broken}),503,'state_unavailable');
});
