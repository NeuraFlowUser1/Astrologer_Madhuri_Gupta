// Finding F-N1 (chunk 07, part B5): a day's free times that come back while the display check closes admission (every
// periodic check sets `checking`, and a failed one leaves booking unverified until the next) were dropped and never read
// again, so the form stayed on "Finding free times…" for good. The controller now owes that read and makes it once, when
// admission returns (browser/booking/controller.mjs, `slotsOwed`). The same holds for a day chosen during a check: its
// times are owed, never left showing the previous day's. Run from the release folder:
//   node --test tests/booking-controller-owed-times.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingController} from '../browser/booking/controller.mjs';
import {createReceiptStore} from '../browser/booking/credentials.mjs';
import {format3Policy} from '../browser/booking/protocol.mjs';
import {installation_id,epoch,now,answer,read,day} from './booking-browser-format-3-fixture.mjs';
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const settle=async()=>{for(let i=0;i<6;i++)await tick();};
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const askedDay=path=>new URL(path,'https://fixture.invalid').searchParams.get('day');
const times=date=>[{starts_at:date+'T06:00:00+00:00',ends_at:date+'T06:30:00+00:00'}];

async function fixture(){
 const values=new Map(),storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
 const body=read(),policy=()=>format3Policy(answer(),structuredClone(body)),reads=[],held=new Map();
 let product={enabled:true,verified:true,checking:false,retained_on_epoch:epoch,foreground_revision:0,activation_epoch:epoch},notifyProduct;
 const api=async(path)=>{
  if(path==='/api/booking-policy'){reads.push('policy');return policy();}
  if(path.startsWith('/api/availability')){
   const date=askedDay(path);reads.push(date);
   const value=day({service_id:'consultation',day:date,questions:1},{slots:times(date)});
   const wait=held.get(date);if(wait){held.delete(date);await wait.promise;}
   return value;
  }
  throw Error('Unimplemented fixture path '+path);
 };
 const controller=createBookingController({api,receipts:createReceiptStore({installation_id,environment:'test'}),storage:()=>storage,
  payment:{load:async()=>{},open:()=>()=>{},rememberAndSubmit:async()=>({})},environment:'test',clock:()=>now,
  product:{getSnapshot:()=>product,subscribe:fn=>{notifyProduct=fn;return()=>{};}},interval:()=>1,clearInterval:()=>{},
  documentObject:{visibilityState:'visible'}});
 controller.start();await settle();
 const set=changes=>{product={...product,...changes};notifyProduct();};
 return {controller,reads,
  // The next read of `date` answers only when the returned gate opens.
  hold:date=>{const gate=deferred();held.set(date,gate);return gate;},
  // A periodic display check: it closes admission but announces no foreground return.
  checking:()=>set({checking:true,verified:false}),
  failed:()=>set({enabled:false,verified:false,checking:false}),
  verified:()=>set({enabled:true,verified:true,checking:false}),
  newEpoch:()=>set({enabled:true,verified:true,checking:false,activation_epoch:'5c0f4d3e-2b1a-4c9d-8e7f-6a5b4c3d2e1f',retained_on_epoch:null}),
  shown:()=>{const s=controller.getSnapshot();return {day:s.day,status:s.slotsStatus,fresh:s.slotsFresh,times:s.slots.map(slot=>slot.starts_at)};}};
}

test('free times answered during a periodic display check are read again once it ends',async()=>{
 const f=await fixture();assert.deepEqual(f.shown(),{day:'2026-10-03',status:'ready',fresh:true,times:times('2026-10-03').map(t=>t.starts_at)});
 const gate=f.hold('2026-10-04');f.controller.edit('day','2026-10-04');await tick();
 assert.deepEqual(f.shown(),{day:'2026-10-04',status:'loading',fresh:false,times:[]});
 f.checking();gate.resolve();await settle();
 assert.deepEqual(f.shown(),{day:'2026-10-04',status:'loading',fresh:false,times:[]},'An answer that arrives while admission is closed is not shown');
 f.verified();await settle();
 assert.deepEqual(f.shown(),{day:'2026-10-04',status:'ready',fresh:true,times:times('2026-10-04').map(t=>t.starts_at)});
 assert.deepEqual(f.reads.filter(r=>r==='2026-10-04'),['2026-10-04','2026-10-04'],'The dropped read is made again exactly once');
 assert.equal(f.reads.filter(r=>r==='policy').length,1,'A periodic check with a fresh policy reads no policy');
 f.checking();f.verified();await settle();
 assert.equal(f.reads.length,4,'Nothing is owed any more: the next periodic check reads nothing');f.controller.stop();
});

test('free times answered after a failed display check are read again when booking is verified ON',async()=>{
 const f=await fixture(),gate=f.hold('2026-10-05');f.controller.edit('day','2026-10-05');await tick();
 f.checking();f.failed();gate.resolve();await settle();
 assert.equal(f.shown().status,'loading');
 f.checking();await settle();assert.equal(f.shown().status,'loading','Nothing is read while the next check runs');
 assert.deepEqual(f.reads.filter(r=>r==='2026-10-05'),['2026-10-05']);
 f.verified();await settle();
 assert.deepEqual(f.shown(),{day:'2026-10-05',status:'ready',fresh:true,times:times('2026-10-05').map(t=>t.starts_at)});
 assert.deepEqual(f.reads.filter(r=>r==='2026-10-05'),['2026-10-05','2026-10-05']);f.controller.stop();
});

test('a day chosen during a display check never keeps the previous day\'s times; its own are read when admission returns',async()=>{
 const f=await fixture();f.checking();f.controller.edit('day','2026-10-06');await tick();
 assert.deepEqual(f.shown(),{day:'2026-10-06',status:'loading',fresh:false,times:[]});
 assert.equal(f.controller.getSnapshot().slot,null);assert.equal(f.reads.includes('2026-10-06'),false,'No read starts while admission is closed');
 f.verified();await settle();
 assert.deepEqual(f.shown(),{day:'2026-10-06',status:'ready',fresh:true,times:times('2026-10-06').map(t=>t.starts_at)});
 assert.deepEqual(f.reads.filter(r=>r==='2026-10-06'),['2026-10-06']);f.controller.stop();
});

test('an owed read is made once with the new policy after a new activation, and never after the page stops',async()=>{
 const f=await fixture();f.checking();f.controller.edit('day','2026-10-07');await tick();
 f.newEpoch();await settle();
 assert.deepEqual(f.reads.slice(-2),['policy','2026-10-07'],'The reset reads the policy, then the owed day once');
 assert.deepEqual(f.reads.filter(r=>r==='2026-10-07'),['2026-10-07']);
 assert.equal(f.shown().status,'ready');
 f.checking();f.controller.edit('day','2026-10-08');await tick();const count=f.reads.length;
 f.controller.stop();f.verified();await settle();
 assert.equal(f.reads.length,count,'A stopped page reads nothing it owed');
});
