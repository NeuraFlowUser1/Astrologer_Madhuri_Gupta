/** Settings format 3: the course interest (POST /api/interest/start; docs/format-3-staff-and-interests.md,
 * "Course interests"; docs/format-3-browser.md, "The course interest"). The reference (request id and receipt
 * secret) is kept by ./credentials.mjs in the storage the caller passes; the form's values only in memory. */
import {Format3Error,has,isId,canonical,exactly,format3Caller,format3Error,need,phone,text,uuid} from '../booking/format-3.mjs';
import {createEnquiryStore} from './credentials.mjs';
export {Format3Error};

/** This module's exact paths (passed to createTransport; transport.mjs is unchanged). */
export const allowedPath=path=>path==='/api/contact/policy' || path==='/api/interest/start';
const VALUES=['teacher_id','offer_id','name','phone','email','topics','note','consent','language','turnstile_token'];
// Refused before anything was kept (or refused for good): the reference is dropped and the next send gets a new id.
const DEFINITE=new Set(['enquiry_closed','offer_unavailable','request_conflict','interest_limit_reached','invalid_request',
 'contact_unavailable','access_unavailable','json_required','request_too_large','website_address_required']);
// Answers that can come before the engine looks the request id up (the visitor-address limit; Cloudflare's verdict on this send's
// token): they prove nothing was kept only while this reference has never had an unknown outcome; after one it is kept, so the
// same values replay the same request (review (a) I1: never a second interest row from a lost answer).
const BEFORE=new Set(['please_wait','turnstile_required','turnstile_unavailable']);
const controls=(value,allowed='')=>[...value].every(c=>{const n=c.codePointAt(0);return allowed.includes(c) || !(n<32 || (n>=127 && n<=159));});

function checkedValues(values){
 const bad=[];const check=(name,valid)=>{if(!valid)bad.push(name);};
 if(!exactly(values,VALUES))throw new Format3Error('invalid_request',{fields:Object.keys(values || {}).filter(key=>!VALUES.includes(key))});
 check('teacher_id',isId(values.teacher_id));check('offer_id',values.offer_id===null || isId(values.offer_id));
 check('name',text(values.name,100,2) && controls(values.name));check('phone',phone(values.phone));
 check('email',values.email===null || (text(values.email,254) && values.email.includes('@')));
 check('topics',Array.isArray(values.topics) && values.topics.length<=6 && values.topics.every(topic=>text(topic,40) && controls(topic))
  && (values.offer_id!==null || values.topics.length===0));
 check('note',typeof values.note==='string' && values.note.length<=1000 && controls(values.note,'\n'));
 check('consent',values.consent===true);check('language',['en','hi','hi-Latn'].includes(values.language)); // hi-Latn: chunk 04 B1, RD-95
 check('turnstile_token',values.turnstile_token===null || text(values.turnstile_token,2048));
 if(bad.length)throw new Format3Error('invalid_request',{fields:bad});
 return values;
}

export function createInterestSender({installation_id,environment,storage,fetcher=globalThis.fetch,cryptoSource=globalThis.crypto}={}){
 let receipts;
 try{receipts=createEnquiryStore({installation_id,environment,channel:'interest'});}catch(error){throw format3Error(error);}
 if(!storage || ['getItem','setItem','removeItem'].some(name=>typeof storage[name]!=='function') || typeof fetcher!=='function'
   || typeof cryptoSource?.getRandomValues!=='function' || typeof cryptoSource?.randomUUID!=='function')
  throw new Format3Error('invalid_configuration');
 const quick=format3Caller({fetcher,allowed:allowedPath,timeout:15000});
 const slow=format3Caller({fetcher,allowed:allowedPath,timeout:30000});
 const stored=action=>{try{return action();}catch(error){throw format3Error(error);}};
 let policy=null,pending=null;

 function receiptKey(signal){
  policy??=quick('/api/contact/policy',{signal}).then(data=>{
   need(exactly(data,['version','receipt_key_id']) && data.version===1 && /^[a-z0-9][a-z0-9_-]{0,31}$/.test(data.receipt_key_id));
   return Object.freeze({version:1,receipt_key_id:data.receipt_key_id});
  });
  return policy.catch(error=>{policy=null;throw format3Error(error);});
 }

 function drop(reference){
  try{const saved=receipts.read(storage);if(saved && (!reference || saved.request_id===reference.request_id))receipts.clear(storage,saved);}
  catch{
   // A reference that cannot be read can never be replayed: it is removed (only this channel's own key).
   try{if(!reference)storage.removeItem(receipts.storageKey);}catch{/* The next create() then reports storage_unavailable. */}
  }
  if(!reference || pending?.reference.request_id===reference.request_id)pending=null;
 }

 return Object.freeze({
  /** Resolves {state: "received"} only on exactly {code: "ok", request_id, state: "received"}. */
  async send(values,signal){
   checkedValues(values);
   const {turnstile_token,...kept}=values,identity=canonical(kept);
   let saved=null;
   try{saved=receipts.read(storage);}catch{drop(null);}
   if(saved && !(pending && pending.identity===identity && pending.reference.request_id===saved.request_id
     && pending.reference.secret===saved.secret)){
    // A reference this page cannot replay (other values, or kept from an earlier page): a new request starts.
    drop(null);saved=null;
   }
   if(!saved){
    const key=await receiptKey(signal);
    saved=stored(()=>receipts.create(storage,key,cryptoSource));
    pending={identity,reference:saved,uncertain:false};
   }
   const current=pending,reference=current.reference;
   let data;
   try{
    data=await slow('/api/interest/start',{body:{request_id:reference.request_id,...kept,turnstile_token},
     headers:{'X-Enquiry-Receipt':reference.secret},signal});
   }catch(error){
    const failure=format3Error(error);
    if(DEFINITE.has(failure.code) || (BEFORE.has(failure.code) && !current.uncertain))drop(reference);
    else current.uncertain=true;
    throw failure;
   }
   const received=exactly(data,['code','request_id','state']) && data.code==='ok' && uuid(data.request_id)
    && data.request_id===reference.request_id && data.state==='received';
   // A malformed 200 keeps the reference (the interest may be kept).
   if(!received)current.uncertain=true;
   need(received);
   drop(reference);
   return Object.freeze({state:'received'});
  },
  /** Whether a reference from an unanswered send is kept in storage. */
  saved(){try{return receipts.read(storage)!==null;}catch{return false;}},
  /** Forget a kept reference (on load, when the values it was made for are gone). */
  forget(){drop(null);},
 });
}
