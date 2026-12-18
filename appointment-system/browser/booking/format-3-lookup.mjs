/** Settings format 3: "View my booking" by the name and mobile number given when booking
 * (POST /api/booking/details; docs/booking-details.md, docs/format-3-browser.md, "The lookup"); and, for a website whose
 * settings say `lookup: "code"` or whose messages carry the private link (chunk 04 B3; docs/format-3-lookup.md), by a
 * one-time code (POST /api/booking/lookup/start|resend|check|list) and by the link's token (POST /api/booking/link). */
import {Format3Error,HEX64,has,isId,checkedReceipt3,canonical,exactly,format3Caller,format3Error,frozen,instant,integer,need,phone,plain,text,uuid} from './format-3.mjs';
export {Format3Error};

/** This module's exact paths (passed to createTransport; transport.mjs is unchanged). */
export const allowedPath=path=>path==='/api/booking/details';
const ROW=['request_id','booking_revision','service_name','starts_at','ends_at','timezone','appointment_state',
 'facts_version','resource_id','resource_name','display_duration','booking_number','service_id'];
const zone=value=>{try{return text(value,100) && !!new Intl.DateTimeFormat('en',{timeZone:value});}catch{return false;}};

function checkedRow(row){
 need(exactly(row,ROW) && uuid(row.request_id) && integer(row.booking_revision,1) && text(row.service_name,150)
  && instant(row.starts_at) && instant(row.ends_at) && Date.parse(row.ends_at)>Date.parse(row.starts_at) && zone(row.timezone)
  && ['held','expired','confirmed','cancelled','payment_review'].includes(row.appointment_state) && row.facts_version===2
  && isId(row.resource_id) && text(row.resource_name,150) && typeof row.display_duration==='boolean'
  && typeof row.booking_number==='string' && /^[1-9][0-9]{7}$/.test(row.booking_number) && isId(row.service_id));
 return row;
}

function identityBody({full_name,phone:number}={}){
 const fields=[...(text(full_name,100,2)?[]:['full_name']),...(phone(number)?[]:['phone'])];
 if(fields.length)throw new Format3Error('invalid_request',{fields});
 return {full_name,phone:number};
}

export function createLookup({fetcher=globalThis.fetch}={}){
 const call=format3Caller({fetcher,allowed:allowedPath,timeout:15000,maximum:131072});
 return Object.freeze({
  /** Her bookings on this number: {server_now, items: [row], cursor: string|null} (pass `cursor` for the next page). */
  async list(identity,cursor=null,signal){
   const body=identityBody(identity);
   if(cursor!==null && !(typeof cursor==='string' && /^[A-Za-z0-9_-]{1,512}$/.test(cursor)))
    throw new Format3Error('invalid_request',{fields:['cursor']});
   const data=await call('/api/booking/details',{body:{...body,...(cursor===null?{}:{cursor})},signal});
   need(exactly(data,['version','kind','server_now','items','next_cursor']) && data.version===1 && data.kind==='list'
    && instant(data.server_now) && Array.isArray(data.items) && data.items.length<=20
    && (data.next_cursor===null || (typeof data.next_cursor==='string' && /^[A-Za-z0-9_-]{1,512}$/.test(data.next_cursor))));
   // A booking made before the website moved to format 3 has no number: a format 3 panel cannot draw it.
   const items=data.items.filter(row=>!(plain(row) && !has(row,'booking_number') && !has(row,'service_id')))
    .map(checkedRow);
   return frozen({server_now:data.server_now,items:JSON.parse(JSON.stringify(items)),cursor:data.next_cursor});
  },
  /** One booking's receipt facts: {server_now, booking} (booking null when nothing matches). */
  async detail(identity,request_id,signal){
   const body=identityBody(identity);
   if(!uuid(request_id))throw new Format3Error('invalid_request',{fields:['request_id']});
   let data;
   try{data=await call('/api/booking/details',{body:{...body,request_id},signal});}
   catch(error){if(error.code==='booking_not_found' && error.status===404)return frozen({server_now:null,booking:null});throw error;}
   need(exactly(data,['version','kind','receipt','capabilities']) && data.version===1 && data.kind==='detail'
    && exactly(data.capabilities,['refresh','download_pdf']));
   const booking=checkedReceipt3(data.receipt,request_id,{actions:false});
   return frozen({server_now:booking.server_now,booking});
  },
 });
}

// ---- "My booking" by one-time code and by private link (chunk 04 B3, migration 079) ----

/** The code lookup's and the link's exact paths; `allowedPath` above stays the name-and-number lookup's. */
export const codeAllowedPath=path=>/^\/api\/booking\/lookup\/(start|resend|check|list)$/.test(path);
export const linkAllowedPath=path=>path==='/api/booking/link';
export const LINK_TOKEN=/^l1\.[a-z0-9][a-z0-9_-]{0,31}\.[A-Za-z0-9_-]{22}\.[a-f0-9]{64}$/;
const LANGUAGES=['en','hi','hi-Latn'];
// Only these may hide work the engine did (or will replay): the same operation is sent again next time.
const UNKNOWN=new Set(['temporarily_unavailable','request_pending','request_cancelled','invalid_response','page_unavailable']);

/** The private link's token from the page address's fragment (`location.hash`, "#k=<token>"), or null. The fragment
 * never reaches a server; the token is never read from a query string and never kept. */
export function linkToken(hash){
 if(typeof hash!=='string' || hash.length>256 || !hash.startsWith('#'))return null;
 const value=new URLSearchParams(hash.slice(1)).getAll('k');
 return value.length===1 && LINK_TOKEN.test(value[0])?value[0]:null;
}

/** What the "My booking" page calls once on opening (security review 04 L3): the token from its own address's fragment
 * (linkToken), after taking the fragment off the address bar (history.replaceState, so no new history entry), so the
 * token stays out of history, bookmarks, copied addresses and anything else on the page that reads the address later. */
export function takeLinkToken({location=globalThis.location,history=globalThis.history}={}){
 const hash=location && typeof location.hash==='string'?location.hash:'';
 if(hash && history && typeof history.replaceState==='function'){
  history.replaceState(history.state ?? null,'',location.pathname+location.search);
 }
 return linkToken(hash);
}

function listAnswer(data){
 need(exactly(data,['version','kind','server_now','items','next_cursor']) && data.version===1 && data.kind==='list'
  && instant(data.server_now) && Array.isArray(data.items) && data.items.length<=20
  && (data.next_cursor===null || (typeof data.next_cursor==='string' && /^[A-Za-z0-9_-]{1,512}$/.test(data.next_cursor))));
 const items=data.items.filter(row=>!(plain(row) && !has(row,'booking_number') && !has(row,'service_id'))).map(checkedRow);
 return frozen({server_now:data.server_now,items:JSON.parse(JSON.stringify(items)),cursor:data.next_cursor});
}

function detailAnswer(data,request_id){
 need(exactly(data,['version','kind','receipt','capabilities']) && data.version===1 && data.kind==='detail'
  && exactly(data.capabilities,['refresh','download_pdf']));
 const booking=checkedReceipt3(data.receipt,request_id,{actions:false});
 return frozen({server_now:booking.server_now,booking});
}

function checkedSent(data){
 need(exactly(data,['code','challenge','channel','expires_at','resend_at','sends_left','tries_left']) && data.code==='code_sent'
  && uuid(data.challenge) && ['sms','email'].includes(data.channel) && instant(data.expires_at) && instant(data.resend_at)
  && integer(data.sends_left,0,2) && integer(data.tries_left,0,5));
 return Object.freeze({...data});
}

function checkedVerified(data){
 need(exactly(data,['code','grant','expires_at']) && data.code==='verified' && HEX64.test(data.grant) && instant(data.expires_at));
 return data;
}

/** The one-time code: start (the number) → check (the six digits) → list and detail, in this browser tab only. The
 * answer to start names only the channel ("sms" or "email"), never where it went. Each step carries the visitor's own
 * `operation_id`, kept across retries after a lost answer. The grant is kept here, in memory, for this lookup only. */
export function createCodeLookup({fetcher=globalThis.fetch,cryptoSource=globalThis.crypto}={}){
 if(typeof fetcher!=='function' || typeof cryptoSource?.randomUUID!=='function')throw new Format3Error('invalid_configuration');
 const call=format3Caller({fetcher,allowed:codeAllowedPath,timeout:30000,maximum:131072});
 let challenge=null,grant=null,pending={},generation=0;

 async function run(step,identity,body,signal,checked){
  const kept=pending[step];
  const operation=kept && kept.identity===identity?kept.id:cryptoSource.randomUUID();
  if(!uuid(operation))throw new Format3Error('invalid_configuration');
  pending[step]={id:operation,identity};
  const started=generation;
  try{
   const data=checked(await call('/api/booking/lookup/'+step,{body:{operation_id:operation,...body},signal}));
   if(started===generation && pending[step]?.id===operation)delete pending[step];
   return data;
  }catch(error){
   const failure=format3Error(error);
   if(!UNKNOWN.has(failure.code) && started===generation && pending[step]?.id===operation)delete pending[step];
   throw failure;
  }
 }

 function granted(){if(!grant)throw new Format3Error('lookup_expired');return grant;}
 async function read(body,signal){
  try{return await call('/api/booking/lookup/list',{body:{grant:granted(),...body},signal});}
  catch(error){if(error.code==='lookup_expired')grant=null;throw error;}
 }

 return Object.freeze({
  /** {phone: "+91…", language: "en"|"hi"|"hi-Latn", turnstile_token: string|null} → code_sent with its channel. */
  async start({phone:number,language,turnstile_token=null}={},signal){
   const valid=[phone(number),LANGUAGES.includes(language),turnstile_token===null || text(turnstile_token,2048)];
   if(valid.includes(false))throw new Format3Error('invalid_request',{fields:['phone','language','turnstile_token'].filter((_,index)=>!valid[index])});
   const started=generation;
   const sent=await run('start',canonical({phone:number,language}),
    {phone:number,language,...(turnstile_token===null?{}:{turnstile_token})},signal,checkedSent);
   if(started===generation){challenge=sent.challenge;grant=null;}
   return sent;
  },
  /** A new code to the same number, on the same channel (no sooner than `resend_at`). */
  async resend(signal){
   if(!challenge)throw new Format3Error('code_expired');
   return run('resend',challenge,{challenge},signal,checkedSent);
  },
  /** The six digits → {code: "verified", expires_at}; the grant stays here for list and detail. */
  async check(code,signal){
   if(typeof code!=='string' || !/^[0-9]{6}$/.test(code))throw new Format3Error('invalid_request',{fields:['code']});
   if(!challenge)throw new Format3Error('code_expired');
   const started=generation;
   const data=await run('check',canonical({challenge,code}),{challenge,code},signal,checkedVerified);
   if(started===generation){grant=data.grant;challenge=null;}
   return Object.freeze({code:'verified',expires_at:data.expires_at});
  },
  /** Her bookings on this number: {server_now, items, cursor} (upcoming first, then earlier and cancelled). */
  async list(cursor=null,signal){
   if(cursor!==null && !(typeof cursor==='string' && /^[A-Za-z0-9_-]{1,512}$/.test(cursor)))
    throw new Format3Error('invalid_request',{fields:['cursor']});
   return listAnswer(await read(cursor===null?{}:{cursor},signal));
  },
  /** One booking's receipt facts: {server_now, booking} (booking null when it is not this number's). */
  async detail(request_id,signal){
   if(!uuid(request_id))throw new Format3Error('invalid_request',{fields:['request_id']});
   let data;
   try{data=await read({request_id},signal);}
   catch(error){if(error.code==='booking_not_found' && error.status===404)return frozen({server_now:null,booking:null});throw error;}
   return detailAnswer(data,request_id);
  },
  /** Forget the challenge, the grant and every kept operation (a changed number, or "Change"). */
  reset(){challenge=null;grant=null;pending={};generation+=1;},
 });
}

/** The private link: the token read from the fragment (takeLinkToken) → {server_now, booking}. Every bad, ended or foreign
 * link fails with `link_unavailable`. */
export function createLinkLookup({fetcher=globalThis.fetch}={}){
 const call=format3Caller({fetcher,allowed:linkAllowedPath,timeout:15000,maximum:131072});
 return Object.freeze({
  async open(token,signal){
   if(typeof token!=='string' || !LINK_TOKEN.test(token))throw new Format3Error('link_unavailable');
   const data=await call('/api/booking/link',{body:{token},signal});
   need(plain(data) && plain(data.receipt) && uuid(data.receipt.request_id));
   return detailAnswer(data,data.receipt.request_id);
  },
 });
}
