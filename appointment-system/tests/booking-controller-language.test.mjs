// The booking controller's language (browser/booking/controller.mjs `bookingLanguage`): the checkout names the page's
// language when it is a booking language, else the document's first booking language, else English. Chunk 04 (B1,
// RD-95; request W-6): Hinglish (`hi-Latn`, Hindi in Latin letters) is a booking language beside `en` and `hi`. The
// policy's `language` and `languages` are set here on the folded policy itself, so this checks the controller alone.
// Run from the release folder: node --test tests/booking-controller-language.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingController} from '../browser/booking/controller.mjs';
import {createReceiptStore} from '../browser/booking/credentials.mjs';
import {createBookingAPI} from '../browser/booking/protocol.mjs';
import {installation_id,epoch,now,answer,read,day,direct,engine} from './booking-browser-format-3-fixture.mjs';
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const settle=async()=>{for(let i=0;i<6;i++)await tick();};

async function checkoutLanguage({language,languages}){
 const values=new Map(),storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};
 const body=read();
 const scripted=engine({'/api/booking-policy':()=>structuredClone({...answer(),read:body}),
  '/api/availability':({path})=>{const url=new URL(path,'https://fixture.invalid'),asked={service_id:url.searchParams.get('service_id'),
   day:url.searchParams.get('day'),questions:Number(url.searchParams.get('questions'))};
   const owner=body.providers.find(item=>item.services.some(row=>row.id===asked.service_id));
   return day(asked,{provider:owner.id,promise:owner.services.find(row=>row.id===asked.service_id).promise});},
  '/api/checkout-context':()=>({ready:true}),
  '/api/checkout':({body:sent})=>({receipt:direct(sent.request_id,{resource_id:body.providers[0].id,resource_name:body.providers[0].names.en,
   service_id:sent.service_id}),checkout:null})});
 const folded=createBookingAPI({fetcher:scripted.fetcher});
 const api=async(path,options)=>{
  const value=await folded(path,options);
  return path==='/api/booking-policy'?{...value,policy:{...value.policy,language,languages}}:value;
 };
 const product={enabled:true,verified:true,checking:false,retained_on_epoch:epoch,foreground_revision:0,activation_epoch:epoch};
 const controller=createBookingController({api,receipts:createReceiptStore({installation_id,environment:'test'}),storage:()=>storage,
  payment:{load:async()=>{},open:()=>()=>{},rememberAndSubmit:async()=>({})},environment:'test',clock:()=>now,
  product:{getSnapshot:()=>product,subscribe:()=>()=>{}},interval:()=>1,clearInterval:()=>{},documentObject:{visibilityState:'visible'}});
 controller.start();await settle();
 try{
  controller.details('full_name','Synthetic Visitor');controller.details('phone','9876543210');
  controller.edit('slot',controller.getSnapshot().slots[0]);controller.acknowledge(true);
  await controller.checkout();
  const sent=scripted.calls.filter(call=>call.path==='/api/checkout');
  assert.equal(sent.length,1);
  return sent[0].body.language;
 }finally{controller.stop();}
}

test('a Hinglish page books in Hinglish; Hindi and English pages keep theirs',async()=>{
 assert.equal(await checkoutLanguage({language:'hi-Latn',languages:['hi-Latn','en']}),'hi-Latn');
 assert.equal(await checkoutLanguage({language:'hi',languages:['hi','hi-Latn']}),'hi');
 assert.equal(await checkoutLanguage({language:'en',languages:['hi-Latn','en']}),'en');
});

test('a page language that is no booking language takes the document\'s first booking language, Hinglish included',async()=>{
 assert.equal(await checkoutLanguage({language:'ta',languages:['ta','hi-Latn','en']}),'hi-Latn');
 assert.equal(await checkoutLanguage({language:'ta',languages:['ta','hi-latn']}),'en');
 assert.equal(await checkoutLanguage({language:'ta',languages:['ta']}),'en');
});
