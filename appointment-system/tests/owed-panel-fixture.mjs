// A scripted settings format 3 engine for the four format 3 browser modules (docs/format-3-browser.md): the narrowed
// booking policy, both free-times forms, the checkout context, checkout and status, the phone code, the lookup and the
// course interest, each in the engine's own shapes. Every person, fee, number and address here is invented.
export const INSTALLATION='5d7c2e41-9a3b-4c6d-8e1f-0a2b3c4d5e6f';
export const ENVIRONMENT='test';
export const PROMISE='1'.repeat(64);
export const NEW_PROMISE='2'.repeat(64);
export const REVISION='3'.repeat(64);
export const TZ='Asia/Kolkata';
/** The engine's clock: 08:30 in her time zone on 4 March 2030. */
export const SERVER_NOW='2030-03-04T03:00:00+00:00';
export const TODAY='2030-03-04';
export const SERVICE_ID='tara-first';

export const json=(status,body,headers={})=>new Response(typeof body==='string'?body:JSON.stringify(body),
 {status,headers:{'content-type':'application/json',...headers}});
export const refusal=(status,code,{fields,headers={},...extra}={})=>json(status,{code,message:'Synthetic refusal.',
 ...(fields?{fields}:{}),...extra},headers);

export function memoryStorage(){
 const map=new Map();
 return {map,getItem:key=>map.has(key)?map.get(key):null,setItem:(key,value)=>{map.set(key,String(value));},removeItem:key=>{map.delete(key);}};
}

export const addDays=(date,offset)=>{const day=new Date(date+'T00:00:00Z');day.setUTCDate(day.getUTCDate()+offset);return day.toISOString().slice(0,10);};
const at=(date,time)=>`${date}T${time}:00+05:30`;
const plus=(instant,minutes)=>new Date(Date.parse(instant)+minutes*60000).toISOString().replace('.000Z','+00:00');

export const policyAnswer=(changes={})=>({settings_version:3,server_now:SERVER_NOW,schedule_browsing_open:true,
 booking_verification_policy_hash:'4'.repeat(64),required_contacts:['phone'],booking_verification:{email:false,sms:true},
 receipt_access:{version:1,key_id:'k2030'},read:{contract:1,revision:REVISION,site:{},providers:[],offers:[]},...changes});

export const service=(questions=1,changes={})=>({id:SERVICE_ID,provider_id:'tara',duration_minutes:30,questions,
 amount_paise:150000*questions,timezone:TZ,...changes});

/** One day of her hours (10:00 to 12:00, 30 minutes): open with `free` slots and `taken` starts (times as HH:MM). */
export function dayEntry(date,{day,free=['10:00','10:30','11:30'],taken=['11:00']}={}){
 const slots=free.map(time=>({starts_at:at(date,time),ends_at:plus(at(date,time),30)}));
 const state=day || (slots.length?'open':taken.length?'full':'off');
 return {date,day:state,slots:state==='open'?slots:[],taken:['open','full'].includes(state)?taken.map(time=>at(date,time)):[]};
}
export const rangeAnswer=({from=TODAY,days=3,questions=1}={},change=null)=>{
 const data={settings_version:3,service:service(questions),promise:PROMISE,server_now:SERVER_NOW,from,
  days:Array.from({length:days},(_,index)=>dayEntry(addDays(from,index)))};
 if(change)change(data);
 return data;
};
export const dayAnswer=({day=TODAY,questions=1}={},change=null)=>{
 const entry=dayEntry(day);
 const data={settings_version:3,service:service(questions),promise:PROMISE,date:day,server_now:SERVER_NOW,slots:entry.slots,
  taken:entry.taken,day:entry.day};
 if(change)change(data);
 return data;
};

export const SELLER={legal_name:{en:'Tara Mehra'},address:null,phone:'+919800000123',email:'tara@example.test',gstin:null,receipt_prefix:'TM'};
const STARTS='2030-03-07T10:00:00+05:30',ENDS='2030-03-07T10:30:00+05:30';
/** A held online booking's receipt facts as checkout and status answer them (with the message code and next actions). */
export function receipt(request_id,changes={},{actions=true}={}){
 const facts={request_id,appointment_state:'held',order_state:'ready',payment_state:'unobserved',service_name:'First consultation',
  amount_paise:150000,currency:'INR',starts_at:STARTS,ends_at:ENDS,timezone:TZ,server_now:SERVER_NOW,hold_expires_at:plus(SERVER_NOW,15),
  captured_paise:0,refunded_paise:0,payment_checked_at:null,payment_evidence_source:'unobserved',meeting_state:'not_created',meet_url:null,
  acknowledgement_state:'not_queued',meeting_email_state:'not_queued',booking_revision:1,meeting_mode:'google_meet',facts_version:2,
  resource_id:'tara',resource_name:'Tara Mehra',payment_method:'online',amount_due_paise:150000,location:null,display_duration:true,
  booking_number:'40213307',receipt_number:null,seller:structuredClone(SELLER),service_id:SERVICE_ID,paid_at:null,payment_reference:null,
  cancelled_at:null,...(actions?{customer_message_code:'time_reserved',next_actions:['resume_payment','check_status']}:{}),...changes};
 return facts;
}
export const paidReceipt=(request_id,changes={},options)=>receipt(request_id,{appointment_state:'confirmed',payment_state:'captured',
 captured_paise:150000,amount_due_paise:0,payment_checked_at:SERVER_NOW,payment_evidence_source:'provider_observation',
 meeting_state:'preparing',paid_at:SERVER_NOW,payment_reference:'pay_Synthetic01',receipt_number:'TM/29-30/0042',
 ...(options?.actions===false?{}:{customer_message_code:'appointment_confirmed',next_actions:['check_status']}),...changes},options);
export const directReceipt=(request_id,changes={},options)=>receipt(request_id,{appointment_state:'confirmed',order_state:'not_required',
 payment_state:'due_to_provider',hold_expires_at:null,payment_method:'direct',direct_note:{en:'Pay at the consultation.'},
 meeting_mode:'phone',...(options?.actions===false?{}:{customer_message_code:'appointment_confirmed',next_actions:['check_status']}),
 ...changes},options);
export const launchAnswer=(request_id,changes={})=>({receipt:receipt(request_id),
 checkout:{key_id:'rzp_test_A1',order_id:'order_Synthetic01',amount_paise:150000,currency:'INR',mode:'test',...changes}});

export const FORM=Object.freeze({full_name:'Nila Varma',phone:'+919800000456',email:null,service_id:SERVICE_ID,
 starts_at:STARTS,questions:1,promise:PROMISE,booking_for:'self',language:'en'});
export const promiseObject=(payment='direct',changes={})=>({provider_id:'tara',service_id:SERVICE_ID,payment,amount_paise:170000,
 maximum_questions:1,pricing_kind:'fixed',duration_minutes:30,cancellation:{rule:'talk',hours:null},
 ...(payment==='direct'?{phone_code:true}:{}),...changes});
export const promiseChanged=(payment='direct')=>refusal(409,'promise_changed',{promise:promiseObject(payment),promise_digest:NEW_PROMISE});

export const listRow=(request_id,changes={})=>({request_id,booking_revision:1,service_name:'First consultation',starts_at:STARTS,
 ends_at:ENDS,timezone:TZ,appointment_state:'confirmed',facts_version:2,resource_id:'tara',resource_name:'Tara Mehra',
 display_duration:true,booking_number:'40213307',service_id:SERVICE_ID,...changes});

/**
 * A same-origin fetch double. Each path answers from its queue (`next(path, ...answers)`) or its default. An answer is a
 * Response, a function of the request, 'network' (fetch throws, as a lost connection) or 'hang' (until the signal aborts).
 */
export function createEngine(){
 const queues=new Map(),requests=[];
 const next=(route,...answers)=>{if(!queues.has(route))queues.set(route,[]);queues.get(route).push(...answers);};
 async function fetcher(path,init={}){
  const url=new URL(path,'https://booking.example.test');
  const headers=Object.fromEntries(Object.entries(init.headers || {}).map(([key,value])=>[key.toLowerCase(),value]));
  const request={path,route:url.pathname,method:init.method,headers,bodyText:init.body,
   body:init.body===undefined?undefined:JSON.parse(init.body),query:Object.fromEntries(url.searchParams),init};
  requests.push(request);
  const queue=queues.get(url.pathname);
  if(queue?.length){
   let answer=queue.shift();
   if(typeof answer==='function')answer=await answer(request);
   if(answer==='network')throw new TypeError('fetch failed');
   if(answer==='hang')return new Promise((_,reject)=>init.signal?.addEventListener('abort',
    ()=>reject(new DOMException('aborted','AbortError')),{once:true}));
   return answer;
  }
  const body=request.body;
  switch(url.pathname){
   case '/api/booking-policy':return json(200,policyAnswer());
   case '/api/availability':
    return json(200,request.query.from?rangeAnswer({from:request.query.from,days:Number(request.query.days),
     questions:Number(request.query.questions)}):dayAnswer({day:request.query.day,questions:Number(request.query.questions)}));
   case '/api/checkout-context':return json(200,{ready:true});
   case '/api/checkout':return json(200,{receipt:directReceipt(body.request_id),checkout:null});
   case '/api/checkout/status':return json(200,directReceipt(body.request_id));
   case '/api/phone-code/start':case '/api/phone-code/resend':
    return json(200,{code:'code_sent',challenge:'6f1e2d3c-4b5a-4968-8776-655443322110',expires_at:plus(SERVER_NOW,10),
     resend_at:plus(SERVER_NOW,1),sends_left:2,tries_left:5});
   case '/api/phone-code/check':return json(200,{code:'verified',grant:'5'.repeat(64),expires_at:plus(SERVER_NOW,30)});
   case '/api/booking/details':
    if(body.request_id)return json(200,{version:1,kind:'detail',receipt:directReceipt(body.request_id,{},{actions:false}),
     capabilities:{refresh:true,download_pdf:true}});
    return json(200,{version:1,kind:'list',server_now:SERVER_NOW,items:[listRow('7a6b5c4d-3e2f-4a1b-8c9d-0e1f2a3b4c5d')],next_cursor:null});
   case '/api/contact/policy':return json(200,{version:1,receipt_key_id:'kq1'});
   case '/api/interest/start':return json(200,{code:'ok',request_id:body.request_id,state:'received'});
   default:return json(404,{code:'not_found'});
  }
 }
 const sent=route=>requests.filter(request=>request.route===route);
 return {fetcher,next,requests,sent};
}

/** Rejects with the error a call rejects with (or fails when it resolves). */
export async function failure(promise){
 try{await promise;}catch(error){return error;}
 throw new Error('The call resolved; a refusal was expected.');
}
