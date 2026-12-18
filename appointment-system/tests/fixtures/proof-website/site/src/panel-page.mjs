/** The proof website's own booking panel over the package's format 3 modules (docs/format-3-browser.md): the read's
 * names in the visitor's language (English, Hindi or Hinglish, `hi-Latn`), the visitor's choice of paying online or at
 * the visit when her provider offers both (`paymentChoice`, `routePromise`), the phone code before a booking paid at
 * the visit, the checkout and the receipt facts. Every check and every refusal is the package's. */
import * as React from 'react';
import {createFormat3Booking,paymentChoice,routePromise} from '../../appointment-system/browser/booking/format-3.mjs';
import {createPhoneCode} from '../../appointment-system/browser/booking/format-3-phone-code.mjs';
import {messageFor} from '../../appointment-system/browser/booking/messages.mjs';
import {productState,admissionAllowed} from '../../appointment-system/browser/product-state.mjs';
import {localDate} from '../../appointment-system/browser/display-formatting.mjs';
import {ReceiptFacts} from './ui-adapter.mjs';

const h=React.createElement;
const say=(names,language)=>names?.[language] || names?.en || Object.values(names || {})[0] || '';
const timeLabel=(value,zone)=>new Intl.DateTimeFormat('en-IN',{hour:'numeric',minute:'2-digit',timeZone:zone}).format(new Date(value));
const dayLabel=(value)=>new Intl.DateTimeFormat('en-IN',{weekday:'short',day:'numeric',month:'short',timeZone:'UTC'}).format(new Date(value+'T00:00:00Z'));

export default function PanelPage({site,words:all}){
 const display=React.useSyncExternalStore(productState.subscribe,productState.getSnapshot,productState.getSnapshot);
 const usable=admissionAllowed(display);
 const booking=React.useMemo(()=>createFormat3Booking({installation_id:site.installation_id,environment:site.environment,
  storage:window.localStorage}),[site]);
 const phoneCode=React.useMemo(()=>createPhoneCode(),[]);
 const [policy,setPolicy]=React.useState(null),[error,setError]=React.useState(''),[busy,setBusy]=React.useState(false);
 const [language,setLanguage]=React.useState(()=>new URLSearchParams(window.location.search).get('lang') || 'en');
 const [serviceId,setServiceId]=React.useState(''),[route,setRoute]=React.useState(''),[range,setRange]=React.useState(null);
 const [day,setDay]=React.useState(''),[slot,setSlot]=React.useState(null);
 const [details,setDetails]=React.useState({full_name:'',phone:'+91',email:''}),[code,setCode]=React.useState('');
 const [sent,setSent]=React.useState(false),[grant,setGrant]=React.useState(null),[receipt,setReceipt]=React.useState(null);
 const read=policy?.read,languages=read?.site.languages || ['en'],lang=languages.includes(language)?language:languages[0];
 const words=all.panel[lang] || all.panel.en,routes=all.panel.routes[lang] || all.panel.routes.en;
 const offered=(read?.providers || []).filter(owner=>owner.booking).flatMap(owner=>owner.services.map(item=>({...item,owner})));
 const service=offered.find(item=>item.id===serviceId),choice=service?paymentChoice(service.owner):null;
 const several=new Set(offered.map(item=>item.owner.id)).size>1,zone=read?.site.timezone || 'Asia/Kolkata';
 const fail=caught=>{setError(messageFor(caught));setBusy(false);};
 const work=async action=>{if(busy || !usable)return;setBusy(true);setError('');try{await action();setBusy(false);}catch(caught){fail(caught);}};

 React.useEffect(()=>{let live=true;
  (async()=>{try{
   const reply=await fetch('/api/booking-policy',{headers:{accept:'application/json'},cache:'no-store',redirect:'error'});
   const value=await reply.json();if(!reply.ok || value?.settings_version!==3 || !value.read)throw Object.assign(Error('policy'),{code:value?.code || 'invalid_response'});
   if(live)setPolicy(value);
  }catch(caught){if(live)setError(messageFor(caught));}})();
  return()=>{live=false;};},[]);
 React.useEffect(()=>{if(!serviceId && offered.length)setServiceId(offered[0].id);},[offered.length,serviceId]);
 React.useEffect(()=>{if(choice)setRoute(choice.routes[0] || '');setGrant(null);setSent(false);},[serviceId]);
 React.useEffect(()=>{
  if(!service || !policy || !usable)return;let live=true;setRange(null);setSlot(null);
  const from=localDate(policy.server_now,zone);
  booking.times({service_id:service.id,from,days:7}).then(value=>{if(live){setRange(value);setDay(value.days.find(item=>item.day==='open')?.date || '');}},
   caught=>{if(live)setError(messageFor(caught));});
  return()=>{live=false;};},[serviceId,policy,usable]);

 const direct=route==='direct',needsCode=direct && read?.site.phone_code===true;
 const form=()=>({full_name:details.full_name.trim(),phone:details.phone.trim(),email:details.email.trim() || null,service_id:service.id,
  starts_at:slot.starts_at,questions:1,promise:routePromise(service,route),booking_for:'self',language:lang,
  ...(choice.required?{payment:route}:{})});
 const sendCode=()=>work(async()=>{await booking.context();
  await phoneCode.start({phone:details.phone.trim(),language:lang,turnstile_token:null});setSent(true);});
 const checkCode=()=>work(async()=>{const value=await phoneCode.check(code);setGrant(value.grant);});
 const book=()=>work(async()=>{
  await booking.context();
  const result=await booking.checkout(form(),needsCode?{phone_grant:grant}:{});
  setReceipt(result.receipt);
  if(result.kind==='direct'){booking.settle(result.credential);return;}
  if(!result.launch)return;
  await new Promise((resolve,reject)=>{
   const payment=new window.Razorpay({key:result.launch.key_id,order_id:result.launch.order_id,amount:result.launch.amount_paise,
    currency:result.launch.currency,name:site.brand,...(result.launch.email_optional?{hidden:{email:true}}:{}),
    handler:()=>{booking.status(result.credential).then(value=>{setReceipt(value);
     if(['confirmed','cancelled','expired'].includes(value.appointment_state))booking.settle(result.credential);resolve();},reject);},
    modal:{ondismiss:resolve}});
   payment.open();
  });
 });

 if(receipt)return h('section',{className:'proof-booking proof-panel',lang},h('h1',null,words.booked),
  error?h('p',{role:'alert',className:'proof-alert'},error):null,h(ReceiptFacts,{receipt}));
 return h('section',{className:'proof-booking proof-panel',lang},h('h1',null,words.title),
  error?h('p',{role:'alert',className:'proof-alert'},error):null,
  h('fieldset',{className:'proof-languages'},h('legend',null,words.language),...languages.map(item=>h('label',{key:item,className:'proof-choice'},
   h('input',{type:'radio',name:'language',value:item,checked:lang===item,onChange:()=>setLanguage(item)}),all.panel.languages[item] || item))),
  read?h('fieldset',{className:'proof-panel-services'},h('legend',null,words.service),...offered.map(item=>h('label',{key:item.id,className:'proof-choice'},
   h('input',{type:'radio',name:'panel-service',value:item.id,checked:serviceId===item.id,disabled:!usable||busy,onChange:()=>setServiceId(item.id)}),
   h('span',{className:'proof-service-name'},say(item.names,lang)),several?h('span',{className:'proof-provider-name'},' — '+say(item.owner.names,lang)):null))):null,
  choice?.required?h('fieldset',{className:'proof-routes'},h('legend',null,messageFor({code:'payment_choice_required'})),
   ...choice.routes.map(item=>h('label',{key:item,className:'proof-choice'},h('input',{type:'radio',name:'route',value:item,checked:route===item,
    disabled:!usable||busy,onChange:()=>{setRoute(item);setGrant(null);setSent(false);}}),routes[item])),
   direct && service.owner.direct_note?h('p',{className:'proof-direct-note'},say(service.owner.direct_note,lang)):null):null,
  range?h('fieldset',{className:'proof-days'},h('legend',null,words.day),...range.days.filter(item=>item.day==='open').map(item=>
   h('button',{key:item.date,type:'button','aria-pressed':day===item.date,'data-day':item.date,onClick:()=>{setDay(item.date);setSlot(null);}},dayLabel(item.date)))):null,
  range && day?h('fieldset',{className:'proof-panel-times'},h('legend',null,words.times),...(range.days.find(item=>item.date===day)?.slots || []).map(item=>
   h('button',{key:item.starts_at,type:'button','aria-pressed':slot?.starts_at===item.starts_at,'data-starts':item.starts_at,
    onClick:()=>setSlot(item)},timeLabel(item.starts_at,zone)))):null,
  h('div',{className:'proof-contact'},
   ...[['full_name',words.name,'text','name'],['phone',words.phone,'tel','tel'],['email',words.email,'email','email']].map(([name,label,type,auto])=>
    h('div',{key:name,className:'proof-field'+(name==='email'?'':' proof-required')},h('label',{htmlFor:'panel-'+name},label),
     h('input',{id:'panel-'+name,type,autoComplete:auto,value:details[name],required:name!=='email',
      onChange:event=>{setDetails({...details,[name]:event.target.value});if(name==='phone'){setGrant(null);setSent(false);phoneCode.reset();}}})))),
  needsCode && !grant?h('div',{className:'proof-phone-code'},
   h('button',{type:'button',disabled:busy||!usable,onClick:()=>void sendCode()},words.sendCode),
   sent?h(React.Fragment,null,h('label',{htmlFor:'panel-code'},words.code),h('input',{id:'panel-code',inputMode:'numeric',
    autoComplete:'one-time-code',maxLength:6,value:code,onChange:event=>setCode(event.target.value.replace(/[^0-9]/g,''))}),
    h('button',{type:'button',disabled:busy||code.length!==6,onClick:()=>void checkCode()},words.checkCode)):null):null,
  h('button',{type:'button',className:'proof-submit',disabled:busy||!usable||!slot||!route||(needsCode && !grant),onClick:()=>void book()},
   direct?words.book:words.pay));
}
