// G9 in the browser (docs/format-3-site-catalogue.md section 3): the booking policy carries the public read's booking part
// (ruling W-R1, narrowed by T-R in 069): never the website's switches and reviews, which only server-drawn pages show.
// format-3.mjs takes a policy answer as large as the transport allows (131,072 bytes; 069 keeps the read itself under
// 120,000), as protocol.mjs does; every other answer keeps its own limit. Invented data.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createFormat3Booking} from '../browser/booking/format-3.mjs';

const REVIEW={id:'first-visit',name:'Ritu S.',place:'Example town',stars:5,text:{hi:'बहुत अच्छी सलाह मिली।',en:'Clear advice.'}};
const SWITCHES={'gift-cards':{on:false,off_text:{hi:'बंद',en:'Paused this week.'}}};

function booking(size,{checkoutPadding=0,members={}}={}){
 const sent=[];const store=new Map();
 const storage={getItem:key=>store.get(key)??null,setItem:(key,value)=>store.set(key,value),removeItem:key=>store.delete(key)};
 const offers=[];
 const policy=offerList=>JSON.stringify({settings_version:3,server_now:'2030-01-01T00:00:00Z',schedule_browsing_open:true,
  booking_verification_policy_hash:'a'.repeat(64),required_contacts:['phone'],booking_verification:{email:false,sms:false},
  receipt_access:{version:1,key_id:'k1'},read:{contract:1,revision:'b'.repeat(64),site:{},providers:[],offers:offerList,...members}});
 // A large booking part: many offers with long names (the read's own size rules keep a real one under 120,000 bytes).
 for(let n=0;new TextEncoder().encode(policy(offers)).length<size;n+=1)
  offers.push({id:'course-'+n,names:{hi:'क'.repeat(300),en:'a'.repeat(300)},teachers:['asha']});
 const fetcher=async(path,init)=>{
  sent.push(path);
  if(path==='/api/booking-policy')return new Response(policy(offers),{status:200,headers:{'content-type':'application/json'}});
  return new Response(JSON.stringify({code:'service_unavailable',message:'x',padding:'p'.repeat(checkoutPadding)}),
   {status:409,headers:{'content-type':'application/json'}});
 };
 const instance=createFormat3Booking({installation_id:'891d05ec-8ab2-4a87-b537-1c30f2b694b6',environment:'test',storage,fetcher});
 return {instance,sent,bytes:new TextEncoder().encode(policy(offers)).length};
}

const FORM={full_name:'Synthetic Visitor',phone:'+919876543212',email:null,service_id:'asha-first',starts_at:'2030-01-07T04:30:00Z',
 questions:1,promise:'a'.repeat(64),booking_for:'self',language:'hi'};

test('a large policy is taken up to the transport limit, and the checkout goes on',async()=>{
 const large=booking(120000);
 assert.ok(large.bytes>65536 && large.bytes<=131072,String(large.bytes));
 await assert.rejects(large.instance.checkout(FORM),error=>error.code==='service_unavailable');
 assert.deepEqual(large.sent,['/api/booking-policy','/api/checkout']);
});

test('a policy past the transport limit is refused, and other answers keep their own limit',async()=>{
 const over=booking(131100);
 assert.ok(over.bytes>131072);
 await assert.rejects(over.instance.checkout(FORM),error=>error.code==='invalid_response');
 assert.deepEqual(over.sent,['/api/booking-policy']);
 const padded=booking(1000,{checkoutPadding:70000});
 await assert.rejects(padded.instance.checkout(FORM),error=>error.code==='invalid_response');
 assert.deepEqual(padded.sent,['/api/booking-policy','/api/checkout']);
});

test('a policy carrying the switches or the reviews is refused before the checkout (ruling T-R)',async()=>{
 for(const members of [{site_catalogue:SWITCHES},{reviews:[REVIEW]},{site_catalogue:SWITCHES,reviews:[]}]){
  const carrying=booking(1000,{members});
  await assert.rejects(carrying.instance.checkout(FORM),error=>error.code==='invalid_response');
  assert.deepEqual(carrying.sent,['/api/booking-policy']);
 }
 const plain=booking(1000);
 await assert.rejects(plain.instance.checkout(FORM),error=>error.code==='service_unavailable');
 assert.deepEqual(plain.sent,['/api/booking-policy','/api/checkout']);
});
