// A scripted settings format 3 engine for the version 1/2-shaped booking interface (docs/format-3-browser.md, "The
// version 1/2-shaped interface"): the narrowed policy answer, the public read, the day answer, checkout and receipts in
// exactly the engine's format 3 shapes. Every person, fee and account is invented.
export const installation_id='991c0e85-4f14-4b18-850b-acab0d4d6da4';
export const epoch='06960bb4-57a1-4af4-8265-f3da129c4af7';
export const now=Date.parse('2026-10-03T05:00:00Z');
export const starts='2026-10-03T06:00:00+00:00';
export const ends='2026-10-03T06:30:00+00:00';
export const PROMISE='c'.repeat(64),REVISION='d'.repeat(64);
export const location={name:'Synthetic clinic',address:'1 Test Road',maps_url:'https://maps.example.test/clinic'};
const channels={booking_confirmation:['email'],booking_changed:['email'],enquiry_received:['email']};

export const answer=()=>({settings_version:3,server_now:new Date(now).toISOString(),schedule_browsing_open:true,
 booking_verification_policy_hash:'b'.repeat(64),required_contacts:['phone'],booking_verification:{email:false,sms:false},
 receipt_access:{version:1,key_id:'current'}});

export function service(id='consultation',changes={}){
 return {id,names:{en:'Consultation',hi:'परामर्श'},duration_minutes:30,pricing:{kind:'fixed',amount_paise:210000,maximum_questions:1},
  preparation:[],promise:PROMISE,...changes};
}
export function provider(id='kavya',changes={}){
 return {id,names:{en:'Kavya Rao'},booking:true,timing:{notice_minutes:60,horizon_days:10},
  hours:[{weekday:0,start:'10:00',end:'12:00'}],payment:'online',direct_note:null,cancellation:{rule:'talk',hours:null},
  services:[service()],contact:{whatsapp:null,phone:null,phone_2:null,email:null,map:null},contact_hours:[],answering_phone:false,offers:[],
  ...changes};
}
/** One provider paid online with Google Meet: the one-provider websites' shape. */
export function read(changes={}){
 return {contract:1,revision:REVISION,site:{booking:true,online_payment:true,offers:false,enquiry:true,booking_for_someone_else:false,
  birth_details:true,languages:['en','hi'],provider_word:{en:'Astrologer'},offer_word:{en:'Course'},timezone:'Asia/Kolkata',
  horizon_days:10,notice_minutes:60,meeting:'google_meet',location:null,display_duration:true,phone_code:false,channels,
  message_channels:channels,...changes.site},providers:changes.providers || [provider()],offers:[]};
}
/** Two doctors paid at the consultation, in person, with the code switch off (Turnstile): the clinic's shape. */
export function clinicRead(changes={}){
 const direct={payment:'direct',direct_note:{en:'Pay at the clinic desk.'}};
 return read({site:{meeting:'in_person',location,display_duration:false,online_payment:false,languages:['en'],...changes.site},
  providers:changes.providers || [provider('doctor-a',{names:{en:'Doctor A'},...direct,services:[service('first-visit')]}),
   provider('doctor-b',{names:{en:'Doctor B'},...direct,services:[service('second-visit',{promise:'e'.repeat(64)})]})]});
}

export function day(asked,{provider:owner='kavya',amount=210000,promise=PROMISE,slots=[{starts_at:starts,ends_at:ends}]}={}){
 return {settings_version:3,service:{id:asked.service_id,provider_id:owner,duration_minutes:30,questions:asked.questions,
  amount_paise:amount*asked.questions,timezone:'Asia/Kolkata'},promise,date:asked.day,server_now:new Date(now).toISOString(),
  slots:structuredClone(slots),taken:[],day:slots.length?'open':'full'};
}

const seller={legal_name:{en:'Kavya Rao'},address:null,phone:'+919800000001',email:'kavya@example.test',gstin:null,receipt_prefix:'KR'};
/** A held online booking's receipt (the checkout and status answers carry the message code and the next actions). */
export function receipt(id,changes={}){
 return {request_id:id,appointment_state:'held',order_state:'ready',payment_state:'unobserved',service_name:'Consultation',
  amount_paise:210000,currency:'INR',starts_at:starts,ends_at:ends,timezone:'Asia/Kolkata',server_now:new Date(now).toISOString(),
  hold_expires_at:new Date(now+900000).toISOString(),captured_paise:0,refunded_paise:0,payment_checked_at:null,
  payment_evidence_source:'unobserved',meeting_state:'not_created',meet_url:null,acknowledgement_state:'not_queued',
  meeting_email_state:'not_queued',booking_revision:1,meeting_mode:'google_meet',facts_version:2,resource_id:'kavya',
  resource_name:'Kavya Rao',payment_method:'online',amount_due_paise:210000,location:null,display_duration:true,
  booking_number:'40000001',receipt_number:null,seller,service_id:'consultation',paid_at:null,payment_reference:null,
  cancelled_at:null,customer_message_code:'held',next_actions:['check_status','check_payment'],...changes};
}
export const paid=(id,changes={})=>receipt(id,{appointment_state:'confirmed',payment_state:'captured',captured_paise:210000,
 amount_due_paise:0,paid_at:new Date(now+60000).toISOString(),payment_reference:'pay_fixture',receipt_number:'KR/26-27/0001',
 customer_message_code:'confirmed',next_actions:['check_status'],...changes});
export const direct=(id,changes={})=>receipt(id,{appointment_state:'confirmed',order_state:'not_required',payment_state:'due_to_provider',
 hold_expires_at:null,payment_method:'direct',direct_note:{en:'Pay at the clinic desk.'},meeting_mode:'in_person',location,
 display_duration:false,resource_id:'doctor-a',resource_name:'Doctor A',service_id:'first-visit',customer_message_code:'confirmed',
 next_actions:['check_status'],...changes});
export const launch=(id,changes={})=>({receipt:receipt(id,{next_actions:['resume_payment','check_status']}),
 checkout:{key_id:'rzp_test_fake',order_id:'order_fixture',amount_paise:210000,currency:'INR',mode:'test',...changes}});

/** A same-origin fetch double: each path answers from `routes` (a value, or {status, body, headers} for a refusal). */
export function engine(routes){
 const calls=[];
 const fetcher=async(path,init={})=>{
  const body=init.body===undefined?undefined:JSON.parse(init.body);
  calls.push({path,body,headers:{...init.headers}});
  const route=routes[path] ?? routes[path.split('?')[0]];
  if(!route)throw Error('Unimplemented fixture path '+path);
  let value=await route({path,body,headers:init.headers});
  const refusal=value && value.status>=400 && value.body;
  return new Response(JSON.stringify(refusal?value.body:value),{status:refusal?value.status:200,
   headers:{'content-type':'application/json',...(refusal?value.headers:{})}});
 };
 return {fetcher,calls};
}
export const refuse=(status,code,headers={})=>({status,body:{code,message:'Synthetic refusal.'},headers});
