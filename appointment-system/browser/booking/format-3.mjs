/** Settings format 3: the calls a website makes when it draws its own booking panel (docs/format-3-browser.md).
 * No window, no storage except the one the caller passes, no build step. The version 1/2-shaped interface beside this
 * file (`index.mjs`, `controller.mjs`, `protocol.mjs`; format 3 only since 073) is not used here; `../transport.mjs`
 * and `./credentials.mjs` are reused as they are. */
import {createTransport,RequestError} from '../transport.mjs';
import {createReceiptStore} from './credentials.mjs';
import {localDate} from '../display-formatting.mjs';

/** The one error every format 3 call rejects with. `code`, `status` (0: no answer), `retryAfter` (seconds, 0: none)
 * and `fields` as RequestError; `triesLeft` only for `code_wrong`; `promise` and `promiseDigest` only for
 * `promise_changed`. It never carries what the visitor typed. */
export class Format3Error extends RequestError{
 constructor(code='temporarily_unavailable',{status=0,retryAfter=0,fields=[],triesLeft=null,promise=null,promiseDigest=null}={}){
  super(code,{status:Number.isSafeInteger(status)?status:0,retryAfter:Number.isSafeInteger(retryAfter)&&retryAfter>0?Math.min(3600,retryAfter):0,fields});
  this.name='Format3Error';
  this.triesLeft=Number.isSafeInteger(triesLeft)&&triesLeft>=0&&triesLeft<=5?triesLeft:null;
  this.promise=checkedPromise(promise)&&HEX64.test(promiseDigest||'')?promise:null;
  this.promiseDigest=this.promise?promiseDigest:null;
 }
}

// ---- Shared checks (also used by format-3-phone-code.mjs, format-3-lookup.mjs and ../enquiry/interest.mjs) ----
export const HEX64=/^[a-f0-9]{64}$/;
export const ID=/^[a-z0-9][a-z0-9-]{0,79}$/;
/** An id: a string matching `ID` (a regular expression's `test` turns `null`, `123` or `true` into text first). */
export const isId=value=>typeof value==='string' && ID.test(value);
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
export const uuid=value=>typeof value==='string' && UUID.test(value) && value!=='00000000-0000-0000-0000-000000000000';
export const integer=(value,min=0,max=2147483647)=>Number.isSafeInteger(value) && value>=min && value<=max;
export const text=(value,max=200,min=1)=>typeof value==='string' && value.length>=min && value.length<=max;
export const instant=value=>typeof value==='string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value)
 && Number.isFinite(Date.parse(value));
export const isDate=value=>typeof value==='string' && /^\d{4}-\d\d-\d\d$/.test(value) && Number.isFinite(Date.parse(value+'T00:00:00Z'))
 && new Date(value+'T00:00:00Z').toISOString().slice(0,10)===value;
export const phone=value=>typeof value==='string' && /^\+[1-9][0-9]{6,14}$/.test(value);
/** Own-property test without Object.hasOwn (older Safari). */
export const has=(value,key)=>Object.prototype.hasOwnProperty.call(value,key);
export const plain=value=>value!==null && typeof value==='object' && !Array.isArray(value)
 && [Object.prototype,null].includes(Object.getPrototypeOf(value));
export const exactly=(value,keys)=>plain(value) && Object.keys(value).length===keys.length && keys.every(key=>has(value,key));
const zone=value=>{try{return text(value,100) && !!new Intl.DateTimeFormat('en',{timeZone:value});}catch{return false;}};
const ascending=values=>values.every((value,index)=>index===0 || Date.parse(values[index-1])<Date.parse(value));
// A document's languages (chunk 04, B1: Hinglish is `hi-Latn`, RD-95).
export const LANGUAGES=Object.freeze(['en','hi','hi-Latn']);
const languageKey=key=>/^[a-z]{2}$/.test(key) || key==='hi-Latn';
const words=(value,max)=>plain(value) && Object.keys(value).length>0 && Object.entries(value).every(([key,item])=>languageKey(key) && text(item,max));
export const need=valid=>{if(!valid)throw new Format3Error('invalid_response');};
/** Sorted-key JSON: the same values always give the same text (a form's identity across retries). */
export const canonical=value=>JSON.stringify(value,(key,item)=>plain(item)?Object.fromEntries(Object.keys(item).sort().map(name=>[name,item[name]])):item);
export const frozen=value=>{if(value && typeof value==='object'){Object.values(value).forEach(frozen);Object.freeze(value);}return value;};

/** A RequestError (or anything else) as a Format3Error, keeping its code, status, wait and field names. */
export function format3Error(error,facts={}){
 if(error instanceof Format3Error)return error;
 if(error instanceof RequestError)return new Format3Error(error.code,{status:error.status,retryAfter:error.retryAfter,fields:error.fields,
  ...(error.code==='code_wrong'?{triesLeft:facts.triesLeft}:{}),
  ...(error.code==='promise_changed'?{promise:facts.promise,promiseDigest:facts.promiseDigest}:{})});
 return new Format3Error('temporarily_unavailable');
}

/** The caller's fetch, wrapped so the transport stays byte-identical (interfaces §3.1): a 409 or 422 JSON answer is
 * read once (bounded), the facts the transport drops are kept for this one call, and an equivalent answer is handed
 * on, so the transport judges exactly what it would have judged. */
function keepingFacts(fetcher,facts,maximum){
 return async(path,init)=>{
  const response=await fetcher(path,init);
  if(!(response?.status===409 || response?.status===422) || !response.body
    || response.headers.get('content-type')?.split(';')[0].trim()!=='application/json')return response;
  const reader=response.body.getReader(),parts=[];let length=0;
  try{while(length<=maximum){const {done,value}=await reader.read();if(done)break;parts.push(value);length+=value.byteLength;}}
  finally{void reader.cancel().catch(()=>{});}
  const bytes=new Uint8Array(length);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.byteLength;}
  if(length<=8192){
   try{
    const data=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
    if(data?.code==='promise_changed' && checkedPromise(data.promise) && HEX64.test(data.promise_digest || '')){
     facts.promise=data.promise;facts.promiseDigest=data.promise_digest;}
    if(data?.code==='code_wrong' && integer(data.tries_left,0,5))facts.triesLeft=data.tries_left;
   }catch{/* Not a fact-bearing answer: the transport judges the same bytes. */}
  }
  return new Response(bytes,{status:response.status,statusText:response.statusText,headers:response.headers});
 };
}

/** One bounded call through `transport.mjs` with this module's own allowed paths; every failure a Format3Error. */
export function format3Caller({fetcher,allowed,timeout,maximum=65536}){
 if(typeof fetcher!=='function')throw new Format3Error('invalid_configuration');
 return async(path,options={})=>{
  const facts={};
  const request=createTransport({allowed,fetcher:keepingFacts(fetcher,facts,maximum),timeout,maximum});
  try{return await request(path,options);}catch(error){throw format3Error(error,facts);}
 };
}

// ---- Meeting kinds per service (chunk 02, G1; docs/format-3-booking.md "Meeting kinds") ----
/** The kinds a service may offer, in the engine's words. The website's own `meeting` may also be `internal`. */
export const MEETING_KINDS=Object.freeze(['google_meet','phone','in_person']);
const kindList=value=>Array.isArray(value) && value.length>=1 && value.length<=3 && new Set(value).size===value.length
 && value.every(kind=>MEETING_KINDS.includes(kind));

/** A public read service's `meetings` ([{kind, bookable}], the document's order) checked and copied, or null when the
 * service carries none (it then offers the website's `meeting` and the checkout names no kind). */
export function serviceMeetings(service){
 if(!plain(service) || !has(service,'meetings'))return null;
 const list=service.meetings;
 need(Array.isArray(list) && list.every(item=>exactly(item,['kind','bookable']) && typeof item.bookable==='boolean')
  && kindList(list.map(item=>item.kind)));
 return frozen(list.map(item=>({kind:item.kind,bookable:item.bookable})));
}

/** Whether the visitor must choose a kind (the service offers more than one), and which kinds can be chosen now. */
export function meetingChoice(service){
 const list=serviceMeetings(service);
 return frozen({required:!!list && list.length>1,kinds:list?list.filter(item=>item.bookable).map(item=>item.kind):[]});
}

/** The promise object of a `promise_changed` answer (public_read_promise, 054): an online one has no `phone_code`; a
 * service carrying `meetings` promises its kinds (065). */
export function checkedPromise(value){
 return plain(value) && exactly(value,['provider_id','service_id','payment','amount_paise','maximum_questions','pricing_kind',
   'duration_minutes','cancellation',...(value.payment==='direct'?['phone_code']:[]),...(has(value,'meetings')?['meetings']:[])])
  && (!has(value,'meetings') || kindList(value.meetings))
  && isId(value.provider_id) && isId(value.service_id) && ['online','direct'].includes(value.payment)
  && integer(value.amount_paise,1) && integer(value.maximum_questions,1,10) && ['fixed','per_question'].includes(value.pricing_kind)
  && integer(value.duration_minutes,5,480) && exactly(value.cancellation,['rule','hours']) && text(value.cancellation.rule,40)
  && (value.cancellation.hours===null || integer(value.cancellation.hours,0,10080))
  && (value.payment!=='direct' || typeof value.phone_code==='boolean');
}

// ---- Paying: one route, or the visitor's choice of two (chunk 04, A1, RD-88; docs/format-3-booking.md "Paying") ----
export const ROUTES=Object.freeze(['online','direct']);
/** The routes a visitor may pay by: a provider offering both carries `payments` (the default, `payment`, first) and
 * the checkout then names the chosen one (`required`); one offering one route carries only `payment` and the checkout
 * names none, so the page adds no step. `payment` null: she cannot be booked now. */
export function paymentChoice(provider){
 need(plain(provider) && (provider.payment===null || ROUTES.includes(provider.payment)));
 if(!has(provider,'payments'))return frozen({required:false,routes:provider.payment===null?[]:[provider.payment]});
 const list=provider.payments;
 need(Array.isArray(list) && list.length===2 && new Set(list).size===2 && list.every(route=>ROUTES.includes(route)) && list[0]===provider.payment);
 return frozen({required:true,routes:[...list]});
}
/** The promise a checkout echoes for `route`: the service's `promises[route]` when its provider offers both routes,
 * else its one `promise` (whose route is the provider's `payment`). */
export function routePromise(service,route){
 need(plain(service) && ROUTES.includes(route) && HEX64.test(service.promise || ''));
 if(!has(service,'promises'))return service.promise;
 need(exactly(service.promises,ROUTES) && ROUTES.every(item=>HEX64.test(service.promises[item] || '')));
 return service.promises[route];
}

// ---- Who books, and a child's age (chunk 04, B4, RD-79; docs/format-3-booking.md "Booking for someone else") ----
/** How the person booking is related to the patient (the engine's seven codes; each website words them). */
export const RELATIONS=Object.freeze(['parent','child','spouse','sibling','other_family','friend','ward']);
const CONTROL=/[\u0000-\u001f\u007f-\u009f]/;

// ---- Free times ----
function checkedService(value,{service_id,questions}){
 need(exactly(value,['id','provider_id','duration_minutes','questions','amount_paise','timezone']) && value.id===service_id
  && isId(value.provider_id) && integer(value.duration_minutes,5,480) && value.duration_minutes%5===0
  && value.questions===questions && integer(value.amount_paise,1) && zone(value.timezone));
}

/** One day of her times: `slots`, `taken` and `day` agree (048; C11 of session 3.1: `full` may have no `taken`). */
function checkedDay(entry,{date,service,now}){
 const {timezone,duration_minutes}=service;
 need(['open','off','passed','full'].includes(entry.day) && Array.isArray(entry.slots) && entry.slots.length<=288
  && Array.isArray(entry.taken) && entry.taken.length<=288);
 for(const slot of entry.slots)need(exactly(slot,['starts_at','ends_at']) && instant(slot.starts_at) && instant(slot.ends_at)
  && Date.parse(slot.ends_at)-Date.parse(slot.starts_at)===duration_minutes*60000 && Date.parse(slot.starts_at)>=Date.parse(now)
  && localDate(slot.starts_at,timezone)===date);
 const free=new Set(entry.slots.map(slot=>Date.parse(slot.starts_at)));
 for(const start of entry.taken)need(instant(start) && Date.parse(start)>=Date.parse(now) && localDate(start,timezone)===date
  && !free.has(Date.parse(start)));
 need(ascending(entry.slots.map(slot=>slot.starts_at)) && ascending(entry.taken)
  && (entry.day==='open')===(entry.slots.length>0)
  && (!['off','passed'].includes(entry.day) || entry.taken.length===0)
  && (date>=localDate(now,timezone) || entry.day==='off'));
}

const nextDate=(value,offset)=>{const result=new Date(value+'T00:00:00Z');result.setUTCDate(result.getUTCDate()+offset);return result.toISOString().slice(0,10);};

export function checkedRange(data,asked){
 need(exactly(data,['settings_version','service','promise','server_now','from','days']) && data.settings_version===3
  && HEX64.test(data.promise) && instant(data.server_now) && data.from===asked.from && Array.isArray(data.days)
  && data.days.length===asked.days);
 checkedService(data.service,asked);
 data.days.forEach((entry,index)=>{
  need(exactly(entry,['date','day','slots','taken']) && entry.date===nextDate(asked.from,index));
  checkedDay(entry,{date:entry.date,service:data.service,now:data.server_now});
 });
 return frozen(data);
}

export function checkedDayAnswer(data,asked){
 need(exactly(data,['settings_version','service','promise','date','server_now','slots','taken','day']) && data.settings_version===3
  && HEX64.test(data.promise) && instant(data.server_now) && data.date===asked.day);
 checkedService(data.service,asked);
 checkedDay(data,{date:data.date,service:data.service,now:data.server_now});
 return frozen(data);
}

// ---- Receipts (booking_receipt_facts 052 + 056, receipt_facts / receipt_view in Python) ----
const RECEIPT_NUMBER=/^([A-Z]{1,4})\/[0-9]{2}-[0-9]{2}\/(?:[0-9]{4}|[1-9][0-9]{4,5})$/;
const ACTIONS=['check_status','check_payment','resume_payment','contact_support','choose_new_time'];
const FACTS=['request_id','appointment_state','order_state','payment_state','service_name','amount_paise','currency','starts_at','ends_at',
 'timezone','server_now','hold_expires_at','captured_paise','refunded_paise','payment_checked_at','payment_evidence_source','meeting_state',
 'meet_url','acknowledgement_state','meeting_email_state','booking_revision','meeting_mode','facts_version','resource_id','resource_name',
 'payment_method','amount_due_paise','location','display_duration','booking_number','receipt_number','seller',
 'service_id','paid_at','payment_reference','cancelled_at'];

function checkedSeller(value){
 return exactly(value,['legal_name','address','phone','email','gstin','receipt_prefix']) && words(value.legal_name,150)
  && (value.address===null || words(value.address,300)) && phone(value.phone) && text(value.email,254) && value.email.includes('@')
  && (value.gstin===null || /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/.test(value.gstin)) && /^[A-Z]{1,4}$/.test(value.receipt_prefix);
}

/** A format 3 booking's receipt facts, checked and copied key by key (nothing the contract does not name passes).
 * `actions`: the answer comes from receipt_view (checkout, status), which adds `customer_message_code` and
 * `next_actions`; the lookup's detail does not. */
export function checkedReceipt3(data,request_id,{actions=true}={}){
 need(plain(data) && FACTS.every(key=>has(data,key)) && data.request_id===request_id && uuid(request_id));
 const direct=data.payment_method==='direct';
 need(['held','expired','confirmed','cancelled','payment_review'].includes(data.appointment_state)
  && ['not_attempted','creating','creation_unknown','ready','failed','not_required'].includes(data.order_state)
  && ['unobserved','pending','captured','failed_observed','refunded','partially_refunded','needs_attention','due_to_provider'].includes(data.payment_state)
  && text(data.service_name,150) && integer(data.amount_paise,1) && data.currency==='INR' && instant(data.starts_at) && instant(data.ends_at)
  && Date.parse(data.ends_at)>Date.parse(data.starts_at) && zone(data.timezone) && instant(data.server_now)
  && integer(data.captured_paise) && integer(data.refunded_paise) && data.refunded_paise<=data.captured_paise
  && (data.payment_checked_at===null || instant(data.payment_checked_at))
  && ['provider_observation','unobserved'].includes(data.payment_evidence_source)
  && ['not_created','preparing','ready','needs_attention','cancelled'].includes(data.meeting_state)
  && (data.meet_url===null || (typeof data.meet_url==='string' && /^https:\/\/meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}$/.test(data.meet_url)))
  && /^[a-z_]{1,40}$/.test(data.acknowledgement_state || '') && /^[a-z_]{1,40}$/.test(data.meeting_email_state || '')
  && integer(data.booking_revision,1) && ['google_meet','internal','in_person','phone'].includes(data.meeting_mode)
  && data.facts_version===2 && isId(data.resource_id) && text(data.resource_name,150) && typeof data.display_duration==='boolean'
  && ['online','direct'].includes(data.payment_method) && integer(data.amount_due_paise,0,data.amount_paise)
  && (data.location===null || (exactly(data.location,['name','address','maps_url']) && text(data.location.name,150)
   && text(data.location.address,500) && /^https:\/\//.test(data.location.maps_url) && text(data.location.maps_url,2048)))
  && (data.meeting_mode==='in_person')===(data.location!==null)
  && typeof data.booking_number==='string' && /^[1-9][0-9]{7}$/.test(data.booking_number) && checkedSeller(data.seller)
  && isId(data.service_id) && (data.paid_at===null || instant(data.paid_at))
  && (data.payment_reference===null || (typeof data.payment_reference==='string' && /^[A-Za-z0-9_]{1,64}$/.test(data.payment_reference)))
  && (data.paid_at===null)===(data.payment_reference===null)
  && (data.cancelled_at===null || (instant(data.cancelled_at) && data.appointment_state==='cancelled')));
 // Her receipt number exists only for an online booking whose payment was accepted, with her own prefix.
 need(data.receipt_number===null || (typeof data.receipt_number==='string' && !direct
  && RECEIPT_NUMBER.exec(data.receipt_number)?.[1]===data.seller.receipt_prefix));
 if(direct)need(has(data,'direct_note') && words(data.direct_note,80) && data.order_state==='not_required'
  && data.payment_state==='due_to_provider' && data.hold_expires_at===null && data.captured_paise===0 && data.refunded_paise===0
  && ['confirmed','cancelled'].includes(data.appointment_state) && data.paid_at===null
  && data.amount_due_paise===(data.appointment_state==='cancelled'?0:data.amount_paise));
 else need(!has(data,'direct_note') && data.order_state!=='not_required' && data.payment_state!=='due_to_provider'
  && instant(data.hold_expires_at));
 if(actions)need(/^[a-z_]{1,64}$/.test(data.customer_message_code || '') && Array.isArray(data.next_actions)
  && new Set(data.next_actions).size===data.next_actions.length && data.next_actions.every(action=>ACTIONS.includes(action)));
 const copy=Object.fromEntries(FACTS.map(key=>[key,data[key]]));
 if(direct)copy.direct_note={...data.direct_note};
 if(actions){copy.customer_message_code=data.customer_message_code;copy.next_actions=[...data.next_actions];}
 return frozen(JSON.parse(JSON.stringify(copy)));
}

// ---- Checkout ----
const FORM=['full_name','phone','email','service_id','starts_at','questions','birth_date','birth_time','birth_place','notes','promise',
 'booking_for','declaration','language','person2','meeting','payment','booker_name','relation','age_years','guardian'];
const PERSON2=['name','birth_date','birth_time','birth_place'];
const birthTime=value=>value==='' || (typeof value==='string' && /^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(value));
const birthDate=value=>value===null || isDate(value);
// Refusals the engine gives only after its repeat check (`admit_checkout` found no admission under this request id, or the
// reservation refused it): nothing is booked under the request id, so the in-flight credential is cleared and the next attempt
// gets a new request id.
const DEFINITE=new Set(['intake_closed','service_unavailable','promise_changed','time_unavailable','invalid_time','invalid_details',
 'preparation_required','option_unavailable','phone_code_required','turnstile_required','turnstile_unavailable',
 'rate_limited','checkout_in_progress','request_rejected','payment_not_configured','payment_method_unavailable','upgrade_required',
 'quote_changed','verification_required','meeting_required','meeting_unavailable','payment_choice_required','guardian_required']);
// Refusals given before the engine's repeat check (the visitor-address limit, the booking switch and its guard, the context, the
// request's shape, a request id met under another context): they prove nothing was booked only while this request id has never
// had an unknown outcome. After one, the credential is kept (the same form replays it; another form meets checkout_in_progress and
// the status() recovery), so a lost answer can never lead to a second booking (review (a) I1; checkout.py:159, 001 admit_checkout).
const BEFORE=new Set(['booking_disabled','booking_unavailable','booking_activation_changed','please_wait','context_expired',
 'request_conflict','invalid_request','json_required','request_too_large','website_address_required']);
// Outcomes that may hide a committed booking and are worth one immediate resend of the same request.
const RETRIED=new Set(['temporarily_unavailable','request_pending']);

/** The request body from the panel's form (docs/format-3-browser.md, "Checkout"); throws invalid_request. */
function checkoutBody(form,proof){
 const bad=[];const check=(name,valid)=>{if(!valid)bad.push(name);};
 if(!plain(form))throw new Format3Error('invalid_request');
 for(const key of Object.keys(form))check(key,FORM.includes(key));
 check('full_name',text(form.full_name,100,2));check('phone',phone(form.phone));
 check('email',form.email===null || form.email==='' || (text(form.email,254) && form.email.includes('@')));
 check('service_id',isId(form.service_id));check('starts_at',instant(form.starts_at));
 check('questions',integer(form.questions,1,10));check('promise',HEX64.test(form.promise || ''));
 check('booking_for',['self','other'].includes(form.booking_for));check('language',LANGUAGES.includes(form.language));
 check('declaration',form.booking_for==='other'?form.declaration===true:[undefined,false].includes(form.declaration));
 if(form.birth_date!==undefined)check('birth_date',birthDate(form.birth_date));
 if(form.birth_time!==undefined)check('birth_time',birthTime(form.birth_time));
 if(form.birth_place!==undefined)check('birth_place',typeof form.birth_place==='string' && form.birth_place.length<=200);
 check('notes',form.notes===undefined || (typeof form.notes==='string' && form.notes.length<=4000));
 // G1: the chosen kind, only for a service offering several (the engine refuses it otherwise).
 check('meeting',form.meeting===undefined || MEETING_KINDS.includes(form.meeting));
 // Chunk 04: the route, sent only when the provider offers both (A1); the booker's name, the relation and the guardian's
 // agreement only for someone else, the age only when the website asks it (B4). The engine judges what is offered.
 const other=form.booking_for==='other';
 check('payment',form.payment===undefined || ROUTES.includes(form.payment));
 check('booker_name',form.booker_name===undefined || (other && text(form.booker_name,100,2) && form.booker_name.trim().length>=2
  && !CONTROL.test(form.booker_name)));
 check('relation',form.relation===undefined || (other && RELATIONS.includes(form.relation)));
 check('age_years',form.age_years===undefined || integer(form.age_years,0,120));
 check('guardian',form.guardian===undefined || (other && form.guardian===true));
 if(form.person2!==undefined)check('second_person',plain(form.person2) && Object.keys(form.person2).every(key=>PERSON2.includes(key))
  && text(form.person2.name,100,2) && (form.person2.birth_date===undefined || birthDate(form.person2.birth_date))
  && (form.person2.birth_time===undefined || birthTime(form.person2.birth_time))
  && (form.person2.birth_place===undefined || (typeof form.person2.birth_place==='string' && form.person2.birth_place.length<=200)));
 const proofKeys=plain(proof)?Object.keys(proof):null;
 check('proof',proofKeys!==null && proofKeys.length<=1 && (proofKeys.length===0
  || (proofKeys[0]==='phone_grant' && HEX64.test(proof.phone_grant || ''))
  || (proofKeys[0]==='turnstile_token' && text(proof.turnstile_token,2048))));
 if(bad.length)throw new Format3Error('invalid_request',{fields:bad});
 const body={...form,email:form.email===''?null:form.email,normalization_version:3,...proof};
 if(body.declaration===false)delete body.declaration;
 return JSON.parse(JSON.stringify(body));
}

/** A payment launch, checked against its receipt (exported for protocol.mjs's format 3 check, request W-G1). */
export function checkedLaunch(launch,receipt,environment){
 need(exactly(launch,['key_id','order_id','amount_paise','currency','mode',...(has(launch,'email_optional')?['email_optional']:[])])
  && ((launch.mode==='test' && /^rzp_test_[A-Za-z0-9]+$/.test(launch.key_id))
   || (launch.mode==='live' && /^rzp_live_[A-Za-z0-9]+$/.test(launch.key_id) && environment==='production'))
  && /^order_[A-Za-z0-9]{1,64}$/.test(launch.order_id) && launch.amount_paise===receipt.amount_paise && launch.currency==='INR'
  && (launch.email_optional===undefined || typeof launch.email_optional==='boolean')
  && receipt.payment_method==='online' && receipt.appointment_state==='held' && receipt.order_state==='ready'
  && receipt.captured_paise===0 && receipt.refunded_paise===0 && ['unobserved','pending','failed_observed'].includes(receipt.payment_state)
  && receipt.next_actions.includes('resume_payment') && Date.parse(receipt.hold_expires_at)>Date.parse(receipt.server_now));
 return frozen({...launch});
}

/** A checkout answer: {kind, credential, receipt, launch, retry_after} (exported for protocol.mjs, request W-G1). */
export function checkedCheckout(data,credential,environment){
 need(plain(data) && Object.keys(data).every(key=>['receipt','checkout','retry_after'].includes(key)) && has(data,'checkout'));
 const receipt=checkedReceipt3(data.receipt,credential.request_id);
 const retry=data.retry_after===undefined?null:data.retry_after;
 need(retry===null || integer(retry,1,3600));
 if(receipt.payment_method==='direct'){
  need(data.checkout===null && retry===null && ['confirmed','cancelled'].includes(receipt.appointment_state));
  return frozen({kind:'direct',credential:{request_id:credential.request_id,secret:credential.secret},receipt,launch:null,retry_after:null});
 }
 const launch=data.checkout===null?null:checkedLaunch(data.checkout,receipt,environment);
 return frozen({kind:'online',credential:{request_id:credential.request_id,secret:credential.secret},receipt,launch,retry_after:retry});
}

/** This module's exact paths (passed to createTransport; transport.mjs is unchanged). */
export const allowedPath=path=>path==='/api/booking-policy' || /^\/api\/availability\?[^#]*$/.test(path) || path==='/api/checkout-context'
 || path==='/api/checkout' || path==='/api/checkout/status';

/** One instance per page. `storage`: an object with getItem/setItem/removeItem (the website passes localStorage). */
export function createFormat3Booking({installation_id,environment,storage,fetcher=globalThis.fetch,cryptoSource=globalThis.crypto}={}){
 let receipts;
 try{receipts=createReceiptStore({installation_id,environment});}catch(error){throw format3Error(error);}
 if(!storage || ['getItem','setItem','removeItem'].some(name=>typeof storage[name]!=='function') || typeof fetcher!=='function'
   || typeof cryptoSource?.getRandomValues!=='function' || typeof cryptoSource?.randomUUID!=='function')
  throw new Format3Error('invalid_configuration');
 const quick=format3Caller({fetcher,allowed:allowedPath,timeout:15000});
 const slow=format3Caller({fetcher,allowed:allowedPath,timeout:30000});
 // The policy carries the public read's booking part (ruling W-R1, narrowed by T-R in 069): the read without the
 // website's switches and reviews (G9, docs/format-3-site-catalogue.md section 3), which only server-drawn pages show.
 // The read itself is kept under 120,000 bytes (069), so the policy fits the transport's limit, as protocol.mjs's reader.
 const policyCall=format3Caller({fetcher,allowed:path=>path==='/api/booking-policy',timeout:15000,maximum:131072});
 const stored=action=>{try{return action();}catch(error){throw format3Error(error);}};
 let policy=null,attempt=null;

 // The receipt key id comes from the narrowed format 3 policy answer (docs/format-3-staff-and-interests.md), once per page.
 function receiptAccess(signal){
  policy??=policyCall('/api/booking-policy',{signal}).then(data=>{
   // `read` (065, ruling W-R1; 069, T-R): the public read's booking part with the whole read's revision, carried here so
   // a page never calls the read itself; never the switches or the reviews.
   need(exactly(data,['settings_version','server_now','schedule_browsing_open','booking_verification_policy_hash','required_contacts',
     'booking_verification','receipt_access','read']) && data.settings_version===3 && instant(data.server_now)
    && plain(data.read) && data.read.contract===1 && HEX64.test(data.read.revision || '')
    && !has(data.read,'site_catalogue') && !has(data.read,'reviews')
    && typeof data.schedule_browsing_open==='boolean' && HEX64.test(data.booking_verification_policy_hash)
    && Array.isArray(data.required_contacts) && data.required_contacts.every(value=>['email','phone'].includes(value))
    && exactly(data.booking_verification,['email','sms']) && typeof data.booking_verification.email==='boolean'
    && typeof data.booking_verification.sms==='boolean' && exactly(data.receipt_access,['version','key_id'])
    && data.receipt_access.version===1 && /^[a-z0-9][a-z0-9_-]{0,31}$/.test(data.receipt_access.key_id));
   return {version:1,key_id:data.receipt_access.key_id};
  });
  return policy.catch(error=>{policy=null;throw format3Error(error);});
 }

 function availabilityPath(values){
  return '/api/availability?'+Object.entries(values).map(([key,value])=>key+'='+encodeURIComponent(String(value))).join('&');
 }

 function settleQuietly(credential){
  try{const saved=receipts.readReceipt(storage);if(saved && saved.request_id===credential.request_id && saved.secret===credential.secret)
   receipts.clearReceipt(storage,saved);}catch{/* A store that cannot clear is met again as checkout_in_progress. */}
 }

 return Object.freeze({
  /** Her whole window for one service in one answer (056's range form, interfaces §2.1). */
  async times({service_id,from,days,questions=1}={},signal){
   if(!isId(service_id) || !isDate(from) || !integer(days,1,365) || !integer(questions,1,10))throw new Format3Error('invalid_request');
   const data=await quick(availabilityPath({service_id,from,days,questions}),{signal});
   return checkedRange(data,{service_id,from,days,questions});
  },
  /** One day (the day form, 048), used to refresh the chosen day before "Continue". */
  async day({service_id,day:date,questions=1}={},signal){
   if(!isId(service_id) || !isDate(date) || !integer(questions,1,10))throw new Format3Error('invalid_request');
   const data=await quick(availabilityPath({service_id,day:date,questions}),{signal});
   return checkedDayAnswer(data,{service_id,day:date,questions});
  },
  /** The checkout context cookie (also needed by the phone code). Resolves undefined. */
  async context(signal){
   const data=await quick('/api/checkout-context',{body:{},signal});
   need(plain(data) && data.ready===true && Object.keys(data).every(key=>['ready','renewed'].includes(key))
    && (data.renewed===undefined || typeof data.renewed==='boolean'));
  },
  /** POST /api/checkout. `proof`: {phone_grant} or {turnstile_token} or {} (the panel decides from promise.phone_code). */
  async checkout(form,proof={},signal){
   const body=checkoutBody(form,proof),identity=canonical(form);
   let saved;
   try{saved=receipts.readReceipt(storage);}
   catch(error){
    // A stored credential that cannot be read can never be replayed or checked: it is removed, never trusted.
    if(error?.code!=='receipt_unavailable')throw format3Error(error);
    stored(()=>{storage.removeItem(receipts.storageKey);});saved=null;attempt=null;
   }
   if(saved){
    // Only a retry of this page's own unresolved attempt, with the same form, may reuse its request id.
    if(!attempt || attempt.credential.request_id!==saved.request_id || attempt.credential.secret!==saved.secret || attempt.identity!==identity)
     throw new Format3Error('checkout_in_progress');
   }else{
    const access=await receiptAccess(signal);
    const credential=stored(()=>receipts.prepareReceipt(storage,{receipt_access:access},cryptoSource));
    attempt={credential,identity,body:{...body,request_id:credential.request_id},uncertain:false};
   }
   const current=attempt;
   for(let round=0;;round+=1){
    let data;
    try{data=await slow('/api/checkout',{body:current.body,headers:{'X-Booking-Receipt':current.credential.secret},signal});}
    catch(error){
     const failure=format3Error(error);
     if(DEFINITE.has(failure.code) || (BEFORE.has(failure.code) && !current.uncertain)){
      settleQuietly(current.credential);if(attempt===current)attempt=null;throw failure;
     }
     // An unknown outcome keeps the credential: a committed booking replays as `existing` under the same id.
     current.uncertain=true;
     if(round===0 && RETRIED.has(failure.code) && !signal?.aborted)continue;
     throw failure;
    }
    // A 200 answer means the booking is committed: a malformed one keeps the credential (status() can read it), and the request id
    // counts as having had an unknown outcome from here on.
    current.uncertain=true;
    return checkedCheckout(data,current.credential,environment);
   }
  },
  /** POST /api/checkout/status with the booking's receipt key: its current receipt facts. */
  async status(credential,signal){
   if(!plain(credential) || !uuid(credential.request_id) || typeof credential.secret!=='string' || !credential.secret)
    throw new Format3Error('invalid_request');
   const data=await quick('/api/checkout/status',{body:{request_id:credential.request_id},headers:{'X-Booking-Receipt':credential.secret},signal});
   return checkedReceipt3(data,credential.request_id);
  },
  /** The stored in-flight credential {version, request_id, secret}, or null. */
  inFlight(){return stored(()=>receipts.readReceipt(storage));},
  /** Forget the in-flight credential once the caller keeps it in its own record (or knows nothing was booked). */
  settle(credential){
   if(!plain(credential) || !uuid(credential.request_id) || typeof credential.secret!=='string')throw new Format3Error('invalid_request');
   const saved=stored(()=>receipts.readReceipt(storage));
   if(saved){
    if(saved.request_id!==credential.request_id || saved.secret!==credential.secret)throw new Format3Error('receipt_conflict');
    stored(()=>receipts.clearReceipt(storage,saved));
   }
   if(attempt && attempt.credential.request_id===credential.request_id)attempt=null;
  },
 });
}
