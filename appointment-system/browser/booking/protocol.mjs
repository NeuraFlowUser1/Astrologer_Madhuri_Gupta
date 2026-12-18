import {validV2Facts,isV2,validLocation} from './experience-contract.mjs';
import {localDate} from '../display-formatting.mjs';
import {checkedReceipt3,checkedDayAnswer} from './format-3.mjs';
export {localDate,money,appointmentLabel,timeLabel,dateRange} from '../display-formatting.mjs';
import {createTransport,RequestError} from '../transport.mjs';
export {RequestError as BookingError};
export const requireValue=valid=>{if(!valid)throw new RequestError('invalid_response');};
export const integer=(value,min=0,max=2147483647)=>Number.isSafeInteger(value) && value>=min && value<=max;
const text=(value,max=200)=>typeof value==='string' && value.length>0 && value.length<=max;
export const instant=value=>typeof value==='string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));
export const date=value=>typeof value==='string' && /^\d{4}-\d\d-\d\d$/.test(value) && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0,10)===value;
const zone=value=>{try{return text(value,100) && !!new Intl.DateTimeFormat('en',{timeZone:value});}catch{return false;}};
const unique=values=>new Set(values).size===values.length;
const preparation=['birth_date','birth_time','birth_place','notes'];

// ---- Settings format 3 under this interface (docs/format-3-browser.md, "The version 1/2-shaped interface") ----
// Since 073 (plan chunk 03 section 8.1) the engine serves only format 3, so the policy, the times and the checkout are
// format 3 only here. What stays for versions 1 and 2 is reading the receipts of bookings made before a website's move
// (checkedReceiptFacts, checkedReceipt, checkedCheckout: their old customers' receipts and lookups, RD-69).
// The narrowed format 3 policy answer names no service, so the services come from the website's public read; both are
// folded into the shape this interface has always kept (`policy.policy.services[].pricing`, `quote`, `receipt`), with
// `policy.policy.version` 3. The engine stays the judge: the promise each time carries is checked again at checkout.
const own=(value,key)=>Object.prototype.hasOwnProperty.call(value,key);
const keys=(value,names)=>!!value && typeof value==='object' && !Array.isArray(value) && Object.keys(value).sort().join(',')===names;
const hex=value=>typeof value==='string' && /^[a-f0-9]{64}$/.test(value);
const identifier=value=>typeof value==='string' && /^[a-z0-9][a-z0-9-]{0,79}$/.test(value);
const ROUTES=['online','direct'],KINDS=['google_meet','phone','in_person'];
const preparation3=[...preparation,'second_person'];
/** A booking made under format 3 (its receipt carries the booking number). */
export const isFormat3Receipt=value=>!!value && typeof value==='object' && own(value,'booking_number');
/** The words of `names` in the chosen language, else the document's languages, else any; null when none. */
function words(names,languages){
 if(!names || typeof names!=='object' || Array.isArray(names))return null;
 for(const language of [...languages,...Object.keys(names).sort()])if(text(names[language],150) && names[language].trim())return names[language];
 return null;
}
/** The kinds a visitor chooses between: only for a service offering more than one, the bookable ones. */
export const meetingChoices=service=>Array.isArray(service?.meetings) && service.meetings.length>1
 ?service.meetings.filter(item=>item.bookable).map(item=>item.kind):[];

/** The format 3 policy answer (seven keys, docs/format-3-staff-and-interests.md, without its `read`) and the public read
 * (spec S13; a missing read is `invalid_response`) as this
 * interface's policy. A service this interface cannot book is listed with `enabled: false`: one paid at the consultation
 * while the website asks a phone code (this interface has no code step), a pair service (no second person's fields),
 * a provider without a route, and a service none of whose kinds can be booked now. */
export function format3Policy(answer,read,{language}={}){
 requireValue(keys(answer,'booking_verification,booking_verification_policy_hash,receipt_access,required_contacts,schedule_browsing_open,server_now,settings_version')
  && answer.settings_version===3 && instant(answer.server_now) && typeof answer.schedule_browsing_open==='boolean'
  && hex(answer.booking_verification_policy_hash) && Array.isArray(answer.required_contacts) && unique(answer.required_contacts)
  && answer.required_contacts.every(value=>['email','phone'].includes(value)) && keys(answer.booking_verification,'email,sms')
  && typeof answer.booking_verification.email==='boolean' && typeof answer.booking_verification.sms==='boolean'
  && keys(answer.receipt_access,'key_id,version') && answer.receipt_access.version===1 && /^[a-z0-9][a-z0-9_-]{0,31}$/.test(answer.receipt_access.key_id));
 const site=read?.site;
 requireValue(read?.contract===1 && hex(read.revision) && !!site && typeof site==='object' && zone(site.timezone)
  && integer(site.horizon_days,1,365) && typeof site.booking==='boolean' && typeof site.display_duration==='boolean' && typeof site.phone_code==='boolean'
  && Array.isArray(site.languages) && site.languages.length>0 && site.languages.length<=10 && unique(site.languages)
  && site.languages.every(value=>/^[a-z]{2}$/.test(value) || value==='hi-Latn') && ['internal','google_meet','in_person'].includes(site.meeting)
  && (site.location===null || validLocation(site.location)) && Array.isArray(read.providers) && read.providers.length<=100);
 const chosen=site.languages.includes(language)?language:site.languages[0],order=[chosen,...site.languages];
 const services=[],resources=[];
 for(const provider of read.providers){
  const name=words(provider?.names,order);
  requireValue(identifier(provider?.id) && name!==null && typeof provider.booking==='boolean' && (provider.payment===null || ROUTES.includes(provider.payment))
   && Array.isArray(provider.services) && provider.services.length<=100);
  // Chunk 04 (A1, RD-88): a provider offering both routes lists them (her default, `payment`, first) and each of her
  // promised services carries one promise per route; this interface books her default route and names it at checkout.
  const both=own(provider,'payments');
  requireValue(!both || (Array.isArray(provider.payments) && provider.payments.length===2 && unique(provider.payments)
   && provider.payments.every(route=>ROUTES.includes(route)) && provider.payments[0]===provider.payment));
  resources.push({id:provider.id,name,weekly_windows:[]});
  for(const service of provider.services){
   const label=words(service?.names,order),meetings=service?.meetings,place=service?.location;
   requireValue(identifier(service?.id) && label!==null && integer(service.duration_minutes,5,480) && service.duration_minutes%5===0
    && ['fixed','per_question'].includes(service.pricing?.kind) && integer(service.pricing.amount_paise,1)
    && integer(service.pricing.maximum_questions,1,10) && (service.pricing.kind!=='fixed' || service.pricing.maximum_questions===1)
    && Array.isArray(service.preparation) && unique(service.preparation) && service.preparation.every(value=>preparation3.includes(value))
    && hex(service.promise) && (place===undefined || validLocation(place))
    && (!own(service,'promises') || (both && keys(service.promises,'direct,online') && ROUTES.every(route=>hex(service.promises[route]))
     && service.promises[provider.payment]===service.promise))
    && (meetings===undefined || (Array.isArray(meetings) && meetings.length>=1 && meetings.length<=3 && unique(meetings.map(item=>item?.kind))
     && meetings.every(item=>keys(item,'bookable,kind') && KINDS.includes(item.kind) && typeof item.bookable==='boolean'))));
   const bookable=meetings===undefined || meetings.some(item=>item.bookable);
   const usable=provider.payment!==null && !(provider.payment==='direct' && site.phone_code) && !service.preparation.includes('second_person');
   services.push({id:service.id,name:label,enabled:site.booking && provider.booking && usable && bookable,duration_minutes:service.duration_minutes,
    pricing:{kind:service.pricing.kind,amount_paise:service.pricing.amount_paise,maximum_questions:service.pricing.maximum_questions},
    required_preparation:service.preparation.filter(value=>value!=='second_person'),resource_id:provider.id,payment:provider.payment,
    location:place===undefined?site.location:{...place},promise:service.promise,...(both?{payments:[...provider.payments]}:{}),
    ...(meetings===undefined?{}:{meetings:meetings.map(item=>({kind:item.kind,bookable:item.bookable}))})});
  }
 }
 // Each service names its own provider; the providers are distinct (the doctors of a clinic are kept apart by id).
 requireValue(services.length<=100 && unique(services.map(service=>service.id)) && unique(resources.map(resource=>resource.id)));
 const routes=ROUTES.filter(route=>services.some(service=>service.payment===route));
 return {settings_version:3,quote_version:read.revision,booking_verification_policy_hash:answer.booking_verification_policy_hash,
  server_now:answer.server_now,schedule_browsing_open:answer.schedule_browsing_open,receipt_access:{...answer.receipt_access},
  payment_availability:Object.fromEntries(routes.map(route=>{const available=services.some(service=>service.enabled && service.payment===route);
   return [route,{available,reason:available?null:'temporarily_unavailable'}];})),
  policy:{version:3,timezone:site.timezone,horizon_days:site.horizon_days,meeting:site.meeting,location:site.location,
   display_duration:site.display_duration,phone_code:site.phone_code,languages:[...site.languages],language:chosen,
   booking_verification:{...answer.booking_verification},required_contacts:[...answer.required_contacts],
   payment_methods:routes,resources,services}};
}

/** A version 1 or 2 policy answer reaches a page only while its website is between the move's steps 5 and 6 (migrated,
 * not yet converted; docs/move-from-1x.md), when booking is off: it is refused as booking off, so the page says online
 * booking is unavailable and nothing can be booked. Any other answer that is not format 3 cannot be read. */
const notFormat3=data=>new RequestError([1,2].includes(data?.policy?.version)?'booking_unavailable':'invalid_response');

/** The folded policy (format3Policy's own answer) checked again where this interface reads it. SQL remains the
 * quotation and schedule authority. */
export function checkedPolicy(data){
 if(data?.settings_version!==3)throw notFormat3(data);
 const p=data.policy;
 requireValue(p?.version===3 && hex(data.quote_version) && instant(data.server_now) && Array.isArray(p.services) && Array.isArray(p.resources)
  && p.services.every(service=>identifier(service?.id) && typeof service.enabled==='boolean' && ROUTES.concat(null).includes(service.payment)
   && (service.payment!==null || !service.enabled) && p.resources.some(resource=>resource.id===service.resource_id) && hex(service.promise))
  && /^[a-z0-9][a-z0-9_-]{0,31}$/.test(data.receipt_access?.key_id || ''));
 return data;
}

/** A format 3 day answer (format-3.mjs's own check) in the shape this interface keeps: the slots, and `service` the
 * chosen service with the answer's price, length and zone; its `quote_version` is the day answer's promise, which the
 * checkout echoes (`promise_changed` settles any difference). */
export function checkedAvailability(data,{service,day,questions,policy}){
 const selected=policy.policy.services.find(row=>row.id===service && row.enabled);
 requireValue(!!selected && date(day) && integer(questions,1,selected.pricing.maximum_questions));
 const answer=checkedDayAnswer(data,{service_id:service,day,questions});
 const resource=policy.policy.resources.find(row=>row.id===selected.resource_id);
 requireValue(answer.service.provider_id===selected.resource_id && answer.service.duration_minutes===selected.duration_minutes
  && answer.service.timezone===policy.policy.timezone);
 return {date:answer.date,server_now:answer.server_now,day:answer.day,taken:[...answer.taken],
  slots:answer.slots.map(slot=>({starts_at:slot.starts_at,ends_at:slot.ends_at})),
  service:{...structuredClone(selected),questions,amount_paise:answer.service.amount_paise,currency:'INR',timezone:answer.service.timezone,
   quote_version:answer.promise,resource_name:resource.name,display_duration:policy.policy.display_duration}};
}

export function checkedReceiptFacts(data,id){
 // A format 3 booking's facts (with its booking and receipt numbers) are checked and copied by format-3.mjs; the rest
 // reads the receipts of bookings made under versions 1 and 2 before the move (kept, RD-69).
 if(isFormat3Receipt(data))return checkedReceipt3(data,id,{actions:false});
 requireValue(data?.request_id===id && ['held','expired','confirmed','cancelled','payment_review'].includes(data.appointment_state)
  && ['not_attempted','creating','creation_unknown','ready','failed',...(isV2(data)?['not_required']:[])].includes(data.order_state)
  && ['unobserved','pending','captured','failed_observed','refunded','partially_refunded','needs_attention',...(isV2(data)?['due_at_clinic']:[])].includes(data.payment_state)
  && text(data.service_name,150) && data.currency==='INR' && zone(data.timezone)
  && integer(data.amount_paise,1) && integer(data.captured_paise) && integer(data.refunded_paise)
  && data.refunded_paise<=data.captured_paise && instant(data.starts_at) && instant(data.ends_at)
  && Date.parse(data.ends_at)>Date.parse(data.starts_at) && instant(data.server_now) && (isV2(data)&&data.payment_method==='at_clinic'?data.hold_expires_at===null:instant(data.hold_expires_at))
  && ['not_created','preparing','ready','needs_attention','cancelled'].includes(data.meeting_state));
 requireValue(validV2Facts(data));
 if(data.booking_revision!==undefined)requireValue(integer(data.booking_revision,1));
 if(data.meeting_mode!==undefined)requireValue((isV2(data)?['google_meet','internal','in_person']:['google_meet','internal']).includes(data.meeting_mode));
 if(data.appointment_state==='confirmed' && data.meeting_mode==='google_meet' && data.meeting_state==='ready' && data.meet_url===null)
  return {...data,meeting_state:'needs_attention'};
 if(!(data.meet_url===null || (data.appointment_state==='confirmed' && data.meeting_state==='ready'
  && typeof data.meet_url==='string' && /^https:\/\/meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}$/.test(data.meet_url))))
  return {...data,meet_url:null,meeting_state:'needs_attention'};
 return data;
}

export function checkedReceipt(data,id){
 if(isFormat3Receipt(data))return checkedReceipt3(data,id);
 const result=checkedReceiptFacts(data,id);
 requireValue(Array.isArray(data.next_actions) && unique(data.next_actions)
  && data.next_actions.every(action=>['check_status','check_payment','resume_payment','contact_support','choose_new_time'].includes(action)));
 if(data.payment_method==='at_clinic')requireValue(!data.next_actions.some(a=>['check_payment','resume_payment'].includes(a)));
 if(data.email_copy!==undefined && data.email_copy!==null)checkedEmailCopy(data.email_copy);
 return result;
}

export function checkedEmailCopy(value){
 const keys='blocked_reason,booking_revision,can_request,has_booking_email,next_request_at,operation_id,remaining_requests,state,target_hint';
 const states=['not_requested','pending','processing','provider_accepted','delivered','superseded','needs_attention'];
 const reasons=['delivery_pending','delivery_unknown','cooldown','quota','destination_unavailable','copy_unavailable','booking_unavailable'];
 requireValue(value && Object.keys(value).sort().join(',')===keys && states.includes(value.state)
  && typeof value.has_booking_email==='boolean' && typeof value.can_request==='boolean' && integer(value.remaining_requests,0,3)
  && (value.blocked_reason===null || reasons.includes(value.blocked_reason)) && value.can_request===(value.blocked_reason===null)
  && (value.next_request_at===null || instant(value.next_request_at))
  && (value.target_hint===null || text(value.target_hint,254) && /^[^\s@]\*\*\*@[^\s@]+$/u.test(value.target_hint)));
 if(value.operation_id===null)requireValue(value.booking_revision===null && value.state==='not_requested' && value.target_hint===null);
 else requireValue(/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(value.operation_id)
  && value.operation_id!=='00000000-0000-0000-0000-000000000000' && integer(value.booking_revision,1) && value.state!=='not_requested');
 return value;
}

/** A format 3 checkout or resume answer: a direct booking has no launch; an online launch names its `mode`, and a live
 * key is taken only on a production installation (as format-3.mjs's own launch check). */
function checkedCheckout3(data,id,environment){
 requireValue(Object.keys(data).every(key=>['receipt','checkout','retry_after'].includes(key)) && own(data,'checkout'));
 const receipt=checkedReceipt3(data.receipt,id),c=data.checkout;
 if(data.retry_after!==undefined)requireValue(integer(data.retry_after,1,3600) && c===null);
 if(receipt.payment_method==='direct')requireValue(c===null && data.retry_after===undefined && ['confirmed','cancelled'].includes(receipt.appointment_state));
 if(c!==null)requireValue(keys(c,['amount_paise','currency','key_id','mode','order_id',...(own(c,'email_optional')?['email_optional']:[])].sort().join(','))
  && (c.mode==='test' && /^rzp_test_[A-Za-z0-9]+$/.test(c.key_id) || c.mode==='live' && /^rzp_live_[A-Za-z0-9]+$/.test(c.key_id) && environment==='production')
  && /^order_[A-Za-z0-9]{1,64}$/.test(c.order_id) && c.amount_paise===receipt.amount_paise && c.currency==='INR'
  && (c.email_optional===undefined || typeof c.email_optional==='boolean') && receipt.payment_method==='online'
  && receipt.appointment_state==='held' && receipt.order_state==='ready' && receipt.captured_paise===0 && receipt.refunded_paise===0
  && ['unobserved','pending','failed_observed'].includes(receipt.payment_state) && receipt.next_actions.includes('resume_payment')
  && Date.parse(receipt.hold_expires_at)>Date.parse(receipt.server_now));
 return {...data,receipt,...(c===null?{}:{checkout:{...c}})};
}

export function checkedCheckout(data,id,{environment}={}){
 if(isFormat3Receipt(data?.receipt))return checkedCheckout3(data,id,environment);
 const receipt=checkedReceipt(data?.receipt,id);
 if(data.checkout!==null && data.checkout!==undefined){
  const c=data.checkout,r=data.receipt;
  requireValue(r.payment_method!=='at_clinic');
  requireValue(/^rzp_live_[A-Za-z0-9]+$/.test(c?.key_id) && /^order_[A-Za-z0-9]{1,64}$/.test(c?.order_id)
   && c.amount_paise===r.amount_paise && c.currency==='INR' && r.appointment_state==='held'
   && r.captured_paise===0 && r.refunded_paise===0 && ['unobserved','pending','failed_observed'].includes(r.payment_state)
   && r.order_state==='ready' && r.next_actions.includes('resume_payment')
   && Date.parse(r.hold_expires_at)>Date.parse(r.server_now));
  if(c.email_optional!==undefined)requireValue(typeof c.email_optional==='boolean' && typeof r.email_copy?.has_booking_email==='boolean'
   && c.email_optional===!r.email_copy.has_booking_email);
 }
 if(data.retry_after!==undefined)requireValue(integer(data.retry_after,1,3600));
 return receipt===data.receipt?data:{...data,receipt};
}

export function checkedChallenge(data){
 requireValue(data?.code==='ok' && data.state==='awaiting_verification'
  && /^[a-f0-9]{64}$/.test(data.booking_verification_policy_hash)
  && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(data.challenge_id)
  && integer(data.generation,1,3) && instant(data.expires_at));return data;
}
export function checkedGrant(data){
 requireValue(data?.code==='ok' && data.state==='verified' && instant(data.expires_at)
  && /^[a-f0-9]{64}$/.test(data.booking_verification_policy_hash)
  && /^bv1\.[a-z0-9][a-z0-9_-]{0,31}\.[A-Za-z0-9_-]{43}$/.test(data.verification_grant));return data;
}

/** A format 3 policy answer carries the website's public read as `read` (065; ruling W-R1: the engine carries the
 * services, the browser never calls the read; since 069, ruling T-R, without the website's switches and reviews, which
 * this interface never reads). `read`: an optional async function answering that read, used only when
 * an answer has none (a page that already holds it). `language`: the page's language for names and the booking
 * (default the document's first). Any other policy answer is refused (`checkedPolicy`): only format 3 is booked. */
export function createBookingAPI({read,language,...options}={}){
 if(read!==undefined && typeof read!=='function' || language!==undefined && !/^[a-z]{2}$/.test(language))
  throw new RequestError('invalid_configuration');
 const request=createTransport({...options,allowed:path=>/^\/api\/(booking-policy|availability\?[^#]*|checkout-context|booking-verification\/(start|verify|resend)|checkout(?:\/(status|resume|verify-payment|email-details))?)$/.test(path)});
 // The format 3 policy answer holds the read's booking part, so it may be as large as the read itself (gains section
 // 10.3; 069 keeps the read under 120,000 bytes).
 const policyRead=createTransport({...options,maximum:131072,allowed:path=>path==='/api/booking-policy'});
 const call=(path,{credential,...rest}={})=>(path==='/api/booking-policy'?policyRead:request)(path,
  {...rest,headers:credential?{'X-Booking-Receipt':credential.secret}:{}});
 let folded=null;
 return async(path,options={})=>{
  // Chunk 04 (A1, RD-88): a provider offering both routes is booked on her default route here, and the checkout must
  // then name it (the engine answers `payment_choice_required` otherwise); a provider offering one route is sent as before.
  const service=path==='/api/checkout' && options.body && typeof options.body==='object' && !own(options.body,'payment')
   ?folded?.policy.services.find(item=>item.id===options.body.service_id):undefined;
  const value=await call(path,service?.payments?{...options,body:{...options.body,payment:service.payment}}:options);
  if(path!=='/api/booking-policy')return value;
  if(value?.settings_version!==3)throw notFormat3(value);
  const {read:carried,...answer}=value;
  const body=carried!==undefined?carried:read?await read({signal:options.signal}):undefined;
  folded=format3Policy(answer,body,{language});
  return folded;
 };
}
// Format 3 (the engine's own lists, docs/format-3-browser.md "The in-flight credential and retries"): refusals given after
// the engine's repeat check always prove nothing was booked under this request id; refusals given before it prove so only
// while the request id never had an unknown outcome. Everything else keeps the saved booking.
const AFTER3=new Set(['intake_closed','service_unavailable','promise_changed','time_unavailable','invalid_time','invalid_details',
 'preparation_required','option_unavailable','phone_code_required','turnstile_required','turnstile_unavailable',
 'rate_limited','checkout_in_progress','request_rejected','payment_not_configured','payment_method_unavailable','upgrade_required',
 'quote_changed','verification_required','meeting_required','meeting_unavailable','payment_choice_required','guardian_required']);
const BEFORE3=new Set(['booking_disabled','booking_unavailable','booking_activation_changed','please_wait','context_expired',
 'request_conflict','invalid_request','json_required','request_too_large','website_address_required']);
export const rejectedWithoutBooking3=(error,uncertain)=>error instanceof RequestError && error.status>=400
 && (AFTER3.has(error.code) || !uncertain && BEFORE3.has(error.code));
