/** Test-only JSON-line bridge (chunk 03, lane T2; BP B8 and BP K3's engine contract): the format 3 browser modules,
 * unchanged, over the real Python application and a real database run by the parent
 * (tests/test_sql_owed_panel_contract.py). Every answer the modules read here is the engine's own; the modules' strict
 * checks decide whether each one is accepted. Nothing reaches a network or a real provider.
 */
import {createInterface} from 'node:readline';
import assert from 'node:assert/strict';
import {createFormat3Booking} from '../browser/booking/format-3.mjs';
import {createLookup} from '../browser/booking/format-3-lookup.mjs';

const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
const pending=new Map();let sequence=0;
lines.on('line',line=>{const value=JSON.parse(line),resolve=pending.get(value.id);pending.delete(value.id);resolve(value);});
const bridge=(path,options={})=>new Promise(resolve=>{
 const id=++sequence;pending.set(id,resolve);process.stdout.write(JSON.stringify({id,path,...options})+'\n');
});
// The page's own fetch, answered by the real application through the parent; a lost answer is a failed fetch.
const fetcher=async(path,init={})=>{
 const reply=await bridge(path,{...(init.body===undefined?{}:{body:JSON.parse(init.body)}),
  receipt:init.headers?.['X-Booking-Receipt'] ?? null});
 if(reply.lost)throw new TypeError('fetch failed');
 const headers={'content-type':'application/json',...(reply.retry_after?{'retry-after':reply.retry_after}:{})};
 return new Response(JSON.stringify(reply.body),{status:reply.status,headers});
};
const settings=(await bridge('test:settings')).body,values=new Map();
const storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
const booking=createFormat3Booking({installation_id:settings.installation_id,environment:settings.environment,storage,fetcher});
const lookup=createLookup({fetcher});
const report={};

// B8: the range form (056) as the engine answers it.
const range=await booking.times({service_id:settings.service_id,from:settings.from,days:3});
const slots=range.days.flatMap(day=>day.slots);
// The second booking takes another day's time, so the first one's hold never touches it.
const later=range.days.slice(1).find(day=>day.slots.length)?.slots[0];
assert.ok(slots.length && later,'free times on two days');
report.range={days:range.days.map(day=>day.date),slots:slots.length,promise:range.promise};

// B8: the launch's `mode` and the 056 receipt keys, through the real checkout.
await booking.context();
const identity={full_name:'Synthetic Visitor',phone:settings.phone};
const form={...identity,email:'',service_id:settings.service_id,starts_at:slots[0].starts_at,questions:1,birth_date:'1990-04-12',
 birth_time:'06:30',birth_place:'Synthetic town',notes:'',promise:range.promise,booking_for:'self',language:'hi'};
const first=await booking.checkout(form);
assert.equal(first.kind,'online');assert.equal(first.launch.mode,'test');
report.checkout={request_id:first.credential.request_id,booking_number:first.receipt.booking_number,launch:first.launch,
 receipt_keys:Object.keys(first.receipt).sort()};

// B8: POST /api/checkout/status with the receipt key.
const status=await booking.status(first.credential);
report.status={request_id:status.request_id,booking_number:status.booking_number,state:status.appointment_state,
 receipt_keys:Object.keys(status).sort()};
booking.settle(first.credential);

// B8: the lookup's rows carry `service_id`; the detail opens the same booking.
const listed=await lookup.list(identity);
const opened=await lookup.detail(identity,first.credential.request_id);
report.lookup={items:listed.items.map(row=>({request_id:row.request_id,service_id:row.service_id,booking_number:row.booking_number})),
 detail:{request_id:opened.booking.request_id,booking_number:opened.booking.booking_number}};

// K3: a lost checkout answer whose resend meets the address limit keeps the credential; the same form then answers
// the same booking.
await bridge('test:new-context');await booking.context();
const second={...form,starts_at:later.starts_at};
let refused=null;
try{await booking.checkout(second);}catch(error){refused={code:error.code,status:error.status};}
const kept=booking.inFlight();
assert.ok(kept,'the credential is kept');
const again=await booking.checkout(second);
assert.equal(again.credential.request_id,kept.request_id);
report.lost={refused,kept:kept.request_id,again:{request_id:again.credential.request_id,booking_number:again.receipt.booking_number,
 state:again.receipt.appointment_state}};
booking.settle(again.credential);

await bridge('test:finished',{report});lines.close();
