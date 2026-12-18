/** Test-only: a built website's own format 3 settings (`appointment-settings/business-settings.json`, `version` 3) as the
 * engine's format 3 policy answer and day answer, for the page tests that drive a real built website in Chrome (build map
 * section 15, VB-3; run in chunk 04's browser run). The engine builds the real read in SQL (`public_read`); this mirrors
 * only the members the pages consume, from the same document, through the format 3 fixture. */
import {answer,read,provider,service,day} from './booking-browser-format-3-fixture.mjs';

export function projectPolicy(document){
 if(document?.version!==3)throw Error('The website\'s settings must be format 3 (the only format since 073).');
 const offered=document.services.filter(item=>item.enabled);
 const providers=document.providers.filter(item=>item.status==='active' && item.shown).map(item=>provider(item.id,{
  names:item.names,booking:item.booking,payment:item.payment.online?'online':'direct',
  direct_note:item.payment.online?null:item.payment.direct_note,cancellation:item.cancellation,
  timing:{notice_minutes:document.notice_minutes,horizon_days:document.horizon_days},
  services:offered.filter(entry=>entry.provider_id===item.id).map(entry=>service(entry.id,{names:entry.names,
   duration_minutes:entry.duration_minutes,pricing:entry.pricing,preparation:entry.required_preparation ?? []}))}));
 const site={...document.site,booking:true,languages:document.languages,provider_word:document.provider_word,
  offer_word:document.offer_word,timezone:document.timezone,horizon_days:document.horizon_days,
  notice_minutes:document.notice_minutes,meeting:document.meeting,location:document.location ?? null,
  display_duration:document.display_duration,phone_code:document.booking_verification.sms};
 return {...answer(),booking_verification:document.booking_verification,required_contacts:document.required_contacts,
  read:read({site,providers})};
}

/** The services the policy offers, each with its provider (a clinic's doctor). */
export const projectServices=policy=>policy.read.providers.flatMap(owner=>owner.services.map(item=>({...item,provider:owner})));

/** The day answer for `GET /api/availability?service_id=&day=&questions=`: one free time at 06:00 UTC unless `slots`. */
export function projectDay(policy,url,slots){
 const id=url.searchParams.get('service_id'),date=url.searchParams.get('day'),questions=Number(url.searchParams.get('questions') || 1);
 const chosen=projectServices(policy).find(item=>item.id===id);
 if(!chosen)throw Error('The policy offers no service '+id);
 const starts=date+'T06:00:00Z',ends=new Date(Date.parse(starts)+chosen.duration_minutes*60000).toISOString();
 const value=day({service_id:id,day:date,questions},{provider:chosen.provider.id,amount:chosen.pricing.amount_paise,
  promise:chosen.promise,slots:slots ?? [{starts_at:starts,ends_at:ends}]});
 value.service.duration_minutes=chosen.duration_minutes;value.service.timezone=policy.read.site.timezone;
 value.server_now=new Date().toISOString();
 return value;
}
