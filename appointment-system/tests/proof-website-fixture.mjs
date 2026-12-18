/** Test-only: what the page tests need to drive the neutral proof website (tests/fixtures/proof-website, chunk 07
 * section 5.2) in Chrome: its layout (BOOKING_PROOF_LAYOUT, never a folder name), its own words, its settings and the
 * engine's answers built from the website's own format 3 settings. Every person, fee and account is invented. */
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {projectPolicy,projectServices,projectDay} from './booking-project-format-3.mjs';
import {receipt as heldReceipt} from './booking-browser-format-3-fixture.mjs';
import {localDate} from '../browser/display-formatting.mjs';

export const words=JSON.parse(readFileSync(new URL('./fixtures/proof-website/site/src/words.json',import.meta.url),'utf8'));
export const LAYOUTS=Object.freeze(['single-form','stepped']);

/** The proof website the run built, or null when none is named (the test then skips, saying so). */
export function proofWebsite(){
 const root=process.env.BOOKING_WEBSITE_PROOF_PROJECT,site=process.env.BOOKING_WEBSITE_PROOF_SITE;
 if(!root || !site)return null;
 const layout=process.env.BOOKING_PROOF_LAYOUT;
 if(!LAYOUTS.includes(layout))throw Error('BOOKING_PROOF_LAYOUT must be '+LAYOUTS.join(' or ')+' for the proof website.');
 const settings=JSON.parse(readFileSync(resolve(root,'appointment-settings/proof-site.json'),'utf8'));
 if(settings.layout!==layout)throw Error('The built proof website has another layout than BOOKING_PROOF_LAYOUT.');
 const business=JSON.parse(readFileSync(resolve(root,'appointment-settings/business-settings.json'),'utf8'));
 return {root,site,layout,settings,business,several:new Set(business.providers.map(owner=>owner.id)).size>1};
}

export async function chrome(site){
 const modules=process.env.BOOKING_BROWSER_NODE_MODULES || resolve(site,'node_modules');
 const {chromium}=await import(pathToFileURL(resolve(modules,'playwright-core/index.mjs')).href);
 return chromium.launch({headless:process.env.BOOKING_EXPERIENCE_HEADED!=='1',executablePath:process.env.BOOKING_CHROME_EXECUTABLE,args:['--no-sandbox']});
}

const OFFSETS={'Asia/Kolkata':'+05:30'};
/** A clock one minute into tomorrow in the website's time zone: the 06:00 UTC slot of every day it shows is still ahead. */
export function aheadClock(zone){
 if(!OFFSETS[zone])throw Error('Add the offset of '+zone+'.');
 const today=localDate(new Date().toISOString(),zone),next=new Date(today+'T00:00:00Z');next.setUTCDate(next.getUTCDate()+1);
 return Date.parse(next.toISOString().slice(0,10)+'T00:01:00'+OFFSETS[zone]);
}

/** The website's own format 3 settings as the engine's policy answer, read at `now` (the shared fixture keeps an October
 * date, so a page built today would refuse every day it offers). */
export function freshPolicy(document,now=Date.now()){
 const value=projectPolicy(document);value.server_now=new Date(now).toISOString();return value;
}

/** The day answer at `now`: the day's one 06:00 UTC slot while it is ahead, else a full day. */
export function freshDay(policy,url,now=Date.now(),slots){
 const date=url.searchParams.get('day'),ahead=Date.parse(date+'T06:00:00Z')>now;
 const value=projectDay(policy,url,slots ?? (ahead?undefined:[]));value.server_now=new Date(now).toISOString();return value;
}

/** The policy of the format 3 panel: a provider whose settings offer both routes carries `payments` (her default
 * first) and one promise per route (RD-88); the read's phone code follows the settings' SMS switch. */
export function choicePolicy(document,now=Date.now()){
 const value=freshPolicy(document,now);
 for(const owner of value.read.providers){
  const source=document.providers.find(item=>item.id===owner.id);
  if(source.payment.online && source.payment.direct){
   owner.payment='online';owner.payments=['online','direct'];owner.direct_note=source.payment.direct_note;
   owner.services.forEach((item,index)=>{item.promises={online:item.promise,direct:(index%2?'d':'e').repeat(64)};});
  }
 }
 value.read.site.phone_code=document.booking_verification.sms;
 return value;
}

const nextDate=(value,offset)=>{const result=new Date(value+'T00:00:00Z');result.setUTCDate(result.getUTCDate()+offset);return result.toISOString().slice(0,10);};
/** The range answer (`GET /api/availability?service_id=&from=&days=&questions=`) at `now`. */
export function rangeAnswer(policy,url,now=Date.now()){
 const id=url.searchParams.get('service_id'),from=url.searchParams.get('from'),count=Number(url.searchParams.get('days'));
 const questions=Number(url.searchParams.get('questions') || 1),chosen=projectServices(policy).find(item=>item.id===id);
 if(!chosen)throw Error('The policy offers no service '+id);
 const zone=policy.read.site.timezone,today=localDate(new Date(now).toISOString(),zone),days=[];
 for(let index=0;index<count;index++){
  const date=nextDate(from,index),starts=date+'T06:00:00Z',open=date>=today && Date.parse(starts)>now;
  days.push({date,day:date<today?'off':open?'open':'full',
   slots:open?[{starts_at:starts,ends_at:new Date(Date.parse(starts)+chosen.duration_minutes*60000).toISOString()}]:[],taken:[]});
 }
 return {settings_version:3,service:{id,provider_id:chosen.provider.id,duration_minutes:chosen.duration_minutes,questions,
  amount_paise:chosen.pricing.amount_paise*questions,timezone:zone},promise:chosen.promise,server_now:new Date(now).toISOString(),from,days};
}

/** A format 3 receipt for a booking of `service` at `starts` (online held, unless `changes` says otherwise). */
export function bookedReceipt(id,service,starts,changes={}){
 const ends=new Date(Date.parse(starts)+service.duration_minutes*60000).toISOString();
 return heldReceipt(id,{service_name:service.names.en,service_id:service.id,resource_id:service.provider.id,resource_name:service.provider.names.en,
  amount_paise:service.pricing.amount_paise,amount_due_paise:service.pricing.amount_paise,starts_at:starts,ends_at:ends,
  server_now:new Date().toISOString(),hold_expires_at:new Date(Date.now()+900000).toISOString(),...changes});
}

/** The same receipt paid at the visit: confirmed, nothing captured, due in full, the provider's note. */
export const directReceipt=(id,service,starts,changes={})=>bookedReceipt(id,service,starts,{appointment_state:'confirmed',order_state:'not_required',
 payment_state:'due_to_provider',hold_expires_at:null,payment_method:'direct',direct_note:service.provider.direct_note,
 customer_message_code:'confirmed',next_actions:['check_status'],...changes});

export {projectServices,localDate};
