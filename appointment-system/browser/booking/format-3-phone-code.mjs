/** Settings format 3: the visitor's 6-digit phone code before a booking paid at the consultation
 * (docs/format-3-phone-code.md; docs/format-3-browser.md, "The phone code"). One instance per code step.
 * Each step (start, resend, check) carries the visitor's own `operation_id`, kept across the retries of
 * that one step after an answer that was lost, and replaced once the step has a definite answer. */
import {Format3Error,HEX64,LANGUAGES,canonical,exactly,format3Caller,format3Error,instant,integer,need,phone,text,uuid} from './format-3.mjs';
export {Format3Error};

/** This module's exact paths (passed to createTransport; transport.mjs is unchanged). */
export const allowedPath=path=>/^\/api\/phone-code\/(start|resend|check)$/.test(path);
// Only these may hide work the engine did (or will replay): the same operation is sent again next time.
const UNKNOWN=new Set(['temporarily_unavailable','request_pending','request_cancelled','invalid_response','page_unavailable']);

function checkedSent(data){
 need(exactly(data,['code','challenge','expires_at','resend_at','sends_left','tries_left']) && data.code==='code_sent'
  && uuid(data.challenge) && instant(data.expires_at) && instant(data.resend_at) && integer(data.sends_left,0,2)
  && integer(data.tries_left,0,5));
 return Object.freeze({...data});
}

function checkedVerified(data){
 need(exactly(data,['code','grant','expires_at']) && data.code==='verified' && HEX64.test(data.grant) && instant(data.expires_at));
 return Object.freeze({...data});
}

export function createPhoneCode({fetcher=globalThis.fetch,cryptoSource=globalThis.crypto}={}){
 if(typeof fetcher!=='function' || typeof cryptoSource?.randomUUID!=='function')throw new Format3Error('invalid_configuration');
 const call=format3Caller({fetcher,allowed:allowedPath,timeout:30000});
 // pending[step] = {id, identity} while that step's last answer was lost; challenge = the live code's id.
 let challenge=null,pending={},generation=0;

 async function run(step,identity,body,signal,checked){
  const kept=pending[step];
  const operation=kept && kept.identity===identity?kept.id:cryptoSource.randomUUID();
  if(!uuid(operation))throw new Format3Error('invalid_configuration');
  pending[step]={id:operation,identity};
  const started=generation;
  try{
   const data=checked(await call('/api/phone-code/'+step,{body:{operation_id:operation,...body},signal}));
   if(started===generation && pending[step]?.id===operation)delete pending[step];
   return data;
  }catch(error){
   const failure=format3Error(error);
   if(!UNKNOWN.has(failure.code) && started===generation && pending[step]?.id===operation)delete pending[step];
   throw failure;
  }
 }

 return Object.freeze({
  /** {phone: "+91…", language: "en"|"hi"|"hi-Latn", turnstile_token: string|null} → code_sent (the module keeps the challenge). */
  async start({phone:number,language,turnstile_token=null}={},signal){
   if(!phone(number) || !LANGUAGES.includes(language) || !(turnstile_token===null || text(turnstile_token,2048)))
    throw new Format3Error('invalid_request',{fields:['phone','language','turnstile_token'].filter((name,index)=>
     ![phone(number),LANGUAGES.includes(language),turnstile_token===null || text(turnstile_token,2048)][index])});
   const started=generation;
   const sent=await run('start',canonical({phone:number,language}),
    {phone:number,language,...(turnstile_token===null?{}:{turnstile_token})},signal,checkedSent);
   if(started===generation)challenge=sent.challenge;   // a reset() meanwhile keeps the step forgotten
   return sent;
  },
  /** A new code to the same number (no sooner than `resend_at`). */
  async resend(signal){
   if(!challenge)throw new Format3Error('code_expired');
   const started=generation;
   const sent=await run('resend',challenge,{challenge},signal,checkedSent);
   if(started===generation)challenge=sent.challenge;
   return sent;
  },
  /** The six digits → {code: "verified", grant, expires_at}. The grant is handed back only, never kept here. */
  async check(code,signal){
   if(typeof code!=='string' || !/^[0-9]{6}$/.test(code))throw new Format3Error('invalid_request',{fields:['code']});
   if(!challenge)throw new Format3Error('code_expired');
   return run('check',canonical({challenge,code}),{challenge,code},signal,checkedVerified);
  },
  /** Forget the challenge and every kept operation (a changed number, or "Change"). */
  reset(){challenge=null;pending={};generation+=1;},
 });
}
