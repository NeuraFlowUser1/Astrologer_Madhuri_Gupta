// "View my booking" under settings format 3 through the version 1/2-shaped lookup (plan chunk 02 section 7): format 3
// rows and receipt facts are read and drawn; version 1/2 answers keep their exact key sets.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingDetails} from '../browser/booking/booking-details.mjs';
import {createBookingDetailsFields} from '../browser/booking/booking-details-fields.mjs';
import {epoch,paid,direct} from './booking-browser-format-3-fixture.mjs';
const id='5d0b8b52-6d1a-4f0e-9c38-0d8f2b4f7a11';
const product={getSnapshot:()=>({enabled:true,verified:true,checking:false,activation_epoch:epoch}),subscribe:()=>()=>{}};
const facts=receipt=>{const value={...receipt};delete value.next_actions;delete value.customer_message_code;return value;};
const row=(receipt,changes={})=>({...Object.fromEntries(['request_id','booking_revision','service_name','starts_at','ends_at','timezone',
 'appointment_state','facts_version','resource_id','resource_name','display_duration','booking_number','service_id'].map(key=>[key,receipt[key]])),...changes});

async function lookup(list,detail){
 let calls=0;
 const fetcher=async()=>new Response(JSON.stringify(++calls===1?list:detail),{headers:{'content-type':'application/json'}});
 const controller=createBookingDetails({product,fetcher});const stop=controller.start(null);
 controller.edit('full_name','Synthetic Visitor');controller.edit('phone','9876543210');await controller.search();
 return {controller,stop};
}
const list=receipt=>({version:1,kind:'list',server_now:receipt.server_now,items:[row(receipt)],next_cursor:null});
const detail=(receipt,capabilities={refresh:true,download_pdf:true})=>({version:1,kind:'detail',receipt:facts(receipt),capabilities});

test('a format 3 row and its detail are read with their numbers',async()=>{
 for(const receipt of [paid(id),direct(id)]){
  const {controller,stop}=await lookup(list(receipt),detail(receipt));
  try{const r=controller.getSnapshot().receipt;assert.equal(r?.booking_number,'40000001',controller.getSnapshot().error);
   assert.equal(r.receipt_number,receipt.receipt_number);}finally{stop();}
 }
 // A phone kind answers download_pdf false; any boolean is taken.
 const {controller,stop}=await lookup(list(paid(id)),detail(paid(id),{refresh:true,download_pdf:false}));
 try{assert.ok(controller.getSnapshot().receipt);}finally{stop();}
});

test('format 3 lookup answers that break their own rules are refused',async()=>{
 for(const [l,d] of [[{...list(paid(id)),items:[row(paid(id),{booking_number:'1'})]},detail(paid(id))],
  [{...list(paid(id)),items:[row(paid(id),{service_id:'Bad id'})]},detail(paid(id))],
  [{...list(paid(id)),items:[row(paid(id),{facts_version:undefined})]},detail(paid(id))],
  [{...list(paid(id)),items:[{...row(paid(id)),extra:1}]},detail(paid(id))],
  [list(paid(id)),{...detail(paid(id)),extra:1}],
  [list(paid(id)),detail(paid(id),{refresh:false,download_pdf:true})],
  [list(paid(id)),detail(paid(id),{refresh:true,download_pdf:'yes'})],
  [list(paid(id)),detail(paid(id,{receipt_number:'ZZ/26-27/0001'}))]]){
  const {controller,stop}=await lookup(l,d);
  try{assert.equal(controller.getSnapshot().receipt,null);assert.ok(controller.getSnapshot().error);}finally{stop();}
 }
});

test('the lookup fields draw a format 3 booking without the PDF button',async()=>{
 const refs=[];let index=0;
 const React={useRef:value=>{const slot=index++;refs[slot]??={current:value};return refs[slot];},useEffect:()=>{},
  useSyncExternalStore:(_s,get)=>get(),useId:()=>'id',Fragment:'fragment',
  createElement:(tag,props,...children)=>typeof tag==='function'?tag({...props,children}):({tag,props,children})};
 const Fields=createBookingDetailsFields(React,{browser:{product},brand:{},loadPDF:async()=>{}});
 const saved=globalThis.fetch;let calls=0;
 globalThis.fetch=async()=>new Response(JSON.stringify(++calls===1?list(paid(id)):detail(paid(id))),{headers:{'content-type':'application/json'}});
 try{
  const render=()=>{index=0;return JSON.stringify(Fields({active:true}));};
  render();const controller=refs[0].current;controller.start(null);
  controller.edit('full_name','Synthetic Visitor');controller.edit('phone','9876543210');await controller.search();
  const tree=render();
  for(const value of ['Your appointment details','40000001','KR/26-27/0001','Refresh details'])assert.ok(tree.includes(value),value);
  assert.ok(!tree.includes('Download appointment PDF'));
 }finally{globalThis.fetch=saved;}
});
