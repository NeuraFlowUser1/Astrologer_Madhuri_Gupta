/** Test-only JSON-line bridge: the version 1/2-shaped booking interface (createBookingAPI and the controller, unchanged
 * for the page) over an actual isolated format 3 Python/SQL application (plan chunk 02 section 7). The parent owns every
 * answer (the policy answer with the read it carries included); no network adapter or real provider is used.
 */
import {createInterface} from 'node:readline';
import assert from 'node:assert/strict';
import {createBookingAPI} from '../browser/booking/protocol.mjs';
import {createBookingController} from '../browser/booking/controller.mjs';
import {createReceiptStore} from '../browser/booking/credentials.mjs';
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
const pending=new Map();let sequence=0;
lines.on('line',line=>{const value=JSON.parse(line),resolve=pending.get(value.id);pending.delete(value.id);resolve(value);});
const bridge=(path,options={})=>new Promise(resolve=>{
 const id=++sequence;pending.set(id,resolve);process.stdout.write(JSON.stringify({id,path,...options})+'\n');
});
// The page's own fetch, answered by the real application through the parent.
const fetcher=async(path,init={})=>{
 const reply=await bridge(path,{...(init.body===undefined?{}:{body:JSON.parse(init.body)}),
  receipt:init.headers?.['X-Booking-Receipt'] ?? null});
 return new Response(JSON.stringify(reply.body),{status:reply.status,headers:{'content-type':'application/json'}});
};
const settings=(await bridge('test:settings')).body,values=new Map();
const storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
let paymentOptions,opened=0;
const api=createBookingAPI({fetcher,language:'en'});
const payment={load:async()=>{},open:(value,options)=>{opened++;paymentOptions={value,options};return()=>{};},
 rememberAndSubmit:async(c,signed)=>api('/api/checkout/verify-payment',{body:{request_id:c.request_id,...signed},credential:c})};
let enabled=true,changed;
const product={getSnapshot:()=>({enabled,verified:true,checking:false,activation_epoch:settings.installation_id}),subscribe:fn=>{changed=fn;return()=>{};}};
const controller=createBookingController({api,receipts:createReceiptStore(settings),storage:()=>storage,payment,product,
 environment:settings.environment,interval:()=>1,clearInterval:()=>{},documentObject:{visibilityState:'visible'}});
const until=async(predicate,label)=>{const started=Date.now();while(!predicate()){
 if(Date.now()-started>20000)throw Error('Timed out: '+label+'; '+controller.getSnapshot().error);await new Promise(resolve=>setTimeout(resolve,10));}};
controller.start();await until(()=>!controller.getSnapshot().loadingPolicy,'policy');
const policy=controller.getSnapshot().policy;
assert.equal(policy.policy.version,3,controller.getSnapshot().error);assert.equal(policy.settings_version,3);
assert.equal(controller.getSnapshot().payment_method,settings.shape);
assert.ok(policy.policy.services.find(service=>service.id===controller.getSnapshot().service).pricing.amount_paise>0);
const date=(await bridge('test:date')).body;controller.edit('day',date.value);await until(()=>controller.getSnapshot().slotsStatus==='ready','slots');
assert.ok(controller.getSnapshot().slots.length);assert.match(controller.getSnapshot().quote.quote_version,/^[a-f0-9]{64}$/);
// A website that asks no birth details (settings.details false) gets only the name and the mobile number.
for(const [name,value] of [['full_name','Synthetic Visitor'],['phone',settings.phone??'9876543210'],
 ...(settings.details===false?[]:[['birth_date','1990-04-12'],['birth_time','06:30'],['birth_place','Synthetic town']])])controller.details(name,value);
if(settings.email)controller.details('email',settings.email);
controller.edit('slot',controller.getSnapshot().slots[0]);
if(policy.policy.booking_verification?.email){
 // The website asks for the emailed code first; the parent reads it from the email the engine sent.
 await controller.startVerification();assert.ok(controller.getSnapshot().challenge,controller.getSnapshot().error);
 const code=await bridge('test:verification-code');await controller.verifyCode(code.body.value);
 assert.ok(controller.getSnapshot().verification,controller.getSnapshot().error);
}
controller.acknowledge(true);
if(settings.shape==='direct'){
 // Cloudflare's token is asked for before anything is sent.
 await controller.checkout();assert.equal(controller.getSnapshot().credential,null);assert.ok(controller.getSnapshot().error);
 controller.details('turnstile_token','synthetic-token');
}
await controller.checkout();
let receipt=controller.getSnapshot().receipt;
assert.ok(receipt,controller.getSnapshot().error);assert.match(receipt.booking_number,/^[1-9][0-9]{7}$/);
if(settings.shape==='online'){
 assert.equal(opened,1,controller.getSnapshot().error);assert.equal(receipt.appointment_state,'held');assert.equal(paymentOptions.value.mode,'test');
 const signed=(await bridge('test:payment-capture',{order:paymentOptions.value.order_id})).body;
 await paymentOptions.options.onSuccess(signed);receipt=controller.getSnapshot().receipt;
 assert.equal(receipt.appointment_state,'confirmed',controller.getSnapshot().error);assert.equal(receipt.captured_paise,receipt.amount_paise);
 assert.match(receipt.receipt_number,new RegExp('^'+(settings.receipt_prefix??'AS')+'/[0-9]{2}-[0-9]{2}/[0-9]{4,6}$'));
}else{
 assert.equal(opened,0);assert.deepEqual([receipt.appointment_state,receipt.payment_method,receipt.payment_state,receipt.receipt_number],
  ['confirmed','direct','due_to_provider',null]);
}
await controller.check();assert.equal(controller.getSnapshot().receipt.appointment_state,'confirmed');
enabled=false;changed();await controller.checkout();assert.equal(opened,settings.shape==='online'?1:0);
controller.stop();await bridge('test:finished',{receipt:controller.getSnapshot().receipt});lines.close();
