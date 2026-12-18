// Chunk 02 (G1): the chosen meeting kind in the format 3 browser module (docs/format-3-booking.md "Meeting kinds").
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {MEETING_KINDS,serviceMeetings,meetingChoice,checkedPromise,checkedReceipt3,createFormat3Booking,Format3Error,
 checkedCheckout,checkedLaunch}
 from '../browser/booking/format-3.mjs';

const vectors=JSON.parse(readFileSync(new URL('./fixtures/format-3-gains/meetings.json',import.meta.url),'utf8'));
const PROMISE={provider_id:'asha',service_id:'asha-first',payment:'online',amount_paise:60000,maximum_questions:1,
 pricing_kind:'fixed',duration_minutes:45,cancellation:{rule:'talk',hours:null}};

test('the kinds and a read service entry',()=>{
 assert.deepEqual(MEETING_KINDS,['google_meet','phone','in_person']);
 assert.ok(Object.isFrozen(MEETING_KINDS));
 assert.equal(serviceMeetings({id:'asha-first'}),null);
 assert.equal(serviceMeetings(null),null);
 const listed=serviceMeetings({id:'asha-first',meetings:[{kind:'google_meet',bookable:false},{kind:'phone',bookable:true}]});
 assert.deepEqual(listed,[{kind:'google_meet',bookable:false},{kind:'phone',bookable:true}]);
 assert.ok(Object.isFrozen(listed) && Object.isFrozen(listed[0]));
 assert.deepEqual(meetingChoice({meetings:[{kind:'google_meet',bookable:false},{kind:'phone',bookable:true}]}),{required:true,kinds:['phone']});
 assert.deepEqual(meetingChoice({meetings:[{kind:'phone',bookable:true}]}),{required:false,kinds:['phone']});
 assert.deepEqual(meetingChoice({id:'asha-first'}),{required:false,kinds:[]});
 for(const meetings of [[],[{kind:'internal',bookable:true}],[{kind:'phone',bookable:true},{kind:'phone',bookable:true}],
   [{kind:'phone'}],[{kind:'phone',bookable:1}],[{kind:'phone',bookable:true,extra:1}],'phone',
   [{kind:'phone',bookable:true},{kind:'google_meet',bookable:true},{kind:'in_person',bookable:true},{kind:'phone',bookable:true}]])
  assert.throws(()=>serviceMeetings({meetings}),error=>error instanceof Format3Error && error.code==='invalid_response',JSON.stringify(meetings));
});

test('a promise may carry the service kinds',()=>{
 assert.ok(checkedPromise(PROMISE));
 assert.ok(checkedPromise({...PROMISE,meetings:['google_meet','phone']}));
 for(const meetings of [[],['internal'],['phone','phone'],'phone',null])assert.ok(!checkedPromise({...PROMISE,meetings}));
});

function receipt(changes={}){
 return {request_id:'5b0f6a9e-1111-4222-8333-944455556666',appointment_state:'confirmed',order_state:'ready',payment_state:'captured',
  service_name:'First consultation',amount_paise:60000,currency:'INR',starts_at:'2030-01-07T04:30:00Z',ends_at:'2030-01-07T05:15:00Z',
  timezone:'Asia/Kolkata',server_now:'2030-01-01T00:00:00Z',hold_expires_at:'2030-01-01T00:10:00Z',captured_paise:60000,refunded_paise:0,
  payment_checked_at:null,payment_evidence_source:'unobserved',meeting_state:'not_created',meet_url:null,acknowledgement_state:'sent',
  meeting_email_state:'not_queued',booking_revision:1,meeting_mode:'phone',facts_version:2,resource_id:'asha',resource_name:'Asha ji',
  payment_method:'online',amount_due_paise:0,location:null,display_duration:true,booking_number:'48271953',receipt_number:null,
  seller:{legal_name:{en:'Asha Sharma'},address:null,phone:'+919800000001',email:'asha@example.test',gstin:null,receipt_prefix:'AS'},
  service_id:'asha-first',paid_at:null,payment_reference:null,cancelled_at:null,customer_message_code:'confirmed',next_actions:['check_status'],...changes};
}

test('a phone booking s receipt',()=>{
 const checked=checkedReceipt3(receipt(),'5b0f6a9e-1111-4222-8333-944455556666');
 assert.equal(checked.meeting_mode,'phone');
 assert.throws(()=>checkedReceipt3(receipt({meeting_mode:'video'}),'5b0f6a9e-1111-4222-8333-944455556666'));
 assert.throws(()=>checkedReceipt3(receipt({location:{name:'Rooms',address:'1 road',maps_url:'https://maps.example.test/x'}}),
  '5b0f6a9e-1111-4222-8333-944455556666'));
});

function booking(answer){
 const sent=[];const store=new Map();
 const storage={getItem:key=>store.get(key)??null,setItem:(key,value)=>store.set(key,value),removeItem:key=>store.delete(key)};
 const fetcher=async(path,init)=>{
  sent.push({path,body:init.body?JSON.parse(init.body):null});
  if(path==='/api/booking-policy')return new Response(JSON.stringify({settings_version:3,server_now:'2030-01-01T00:00:00Z',
   schedule_browsing_open:true,booking_verification_policy_hash:'a'.repeat(64),required_contacts:['phone'],
   booking_verification:{email:false,sms:false},receipt_access:{version:1,key_id:'k1'},read:{contract:1,revision:'b'.repeat(64),site:{},
   providers:[],offers:[]}}),{status:200,headers:{'content-type':'application/json'}});
  return new Response(JSON.stringify(answer),{status:answer.status||409,headers:{'content-type':'application/json'}});
 };
 const instance=createFormat3Booking({installation_id:'891d05ec-8ab2-4a87-b537-1c30f2b694b6',environment:'test',storage,fetcher});
 return {instance,sent,store};
}

const FORM={full_name:'Synthetic Visitor',phone:'+919876543212',email:null,service_id:'asha-first',starts_at:'2030-01-07T04:30:00Z',
 questions:1,promise:'a'.repeat(64),booking_for:'self',language:'hi'};

test('the chosen kind travels with the checkout and its refusals clear the credential',async()=>{
 for(const code of ['meeting_required','meeting_unavailable']){
  const {instance,sent,store}=booking({code,message:'x',status:code==='meeting_required'?422:409});
  await assert.rejects(instance.checkout({...FORM,meeting:'phone'}),error=>error.code===code);
  assert.equal(sent.at(-1).body.meeting,'phone');
  assert.equal(store.size,0,'a definite refusal leaves no in-flight credential');
 }
 const {instance}=booking({code:'meeting_required'});
 for(const meeting of ['internal','video',null,1])
  await assert.rejects(instance.checkout({...FORM,meeting}),error=>error.code==='invalid_request' && error.fields.includes('meeting'));
 const plain=booking({code:'service_unavailable',message:'x'});
 await assert.rejects(plain.instance.checkout(FORM),error=>error.code==='service_unavailable');
 assert.ok(!('meeting' in plain.sent.at(-1).body),'no kind is sent unless the visitor chose one');
});

test('the request model vectors the browser shares',()=>{
 for(const item of vectors.checkouts){
  const meeting=item.body.meeting;
  const accepted=meeting===undefined || MEETING_KINDS.includes(meeting);
  assert.equal(accepted?'accepted':'refused',item.model,item.name);
 }
});

test('the checkout checks are exported and the policy must carry the read',async()=>{
 assert.equal(typeof checkedCheckout,'function');assert.equal(typeof checkedLaunch,'function');
 const store=new Map();
 const storage={getItem:key=>store.get(key)??null,setItem:(key,value)=>store.set(key,value),removeItem:key=>store.delete(key)};
 const fetcher=async()=>new Response(JSON.stringify({settings_version:3,server_now:'2030-01-01T00:00:00Z',schedule_browsing_open:true,
  booking_verification_policy_hash:'a'.repeat(64),required_contacts:['phone'],booking_verification:{email:false,sms:false},
  receipt_access:{version:1,key_id:'k1'}}),{status:200,headers:{'content-type':'application/json'}});
 const instance=createFormat3Booking({installation_id:'891d05ec-8ab2-4a87-b537-1c30f2b694b6',environment:'test',storage,fetcher});
 await assert.rejects(instance.checkout(FORM),error=>error.code==='invalid_response');
});
