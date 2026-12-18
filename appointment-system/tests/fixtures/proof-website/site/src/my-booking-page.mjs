/** The proof website's "My booking" page over the package's format 3 lookup (browser/booking/format-3-lookup.mjs): a
 * private link opens its booking (the token is read from after `#` and taken off the address bar at once), and a
 * one-time code to the mobile number lists her bookings. Every check and refusal is the package's. */
import * as React from 'react';
import {createCodeLookup,createLinkLookup,takeLinkToken} from '../../appointment-system/browser/booking/format-3-lookup.mjs';
import {messageFor} from '../../appointment-system/browser/booking/messages.mjs';
import {productState,admissionAllowed} from '../../appointment-system/browser/product-state.mjs';
import {ReceiptFacts} from './ui-adapter.mjs';

const h=React.createElement;
const when=(value,zone)=>new Intl.DateTimeFormat('en-IN',{dateStyle:'medium',timeStyle:'short',timeZone:zone}).format(new Date(value));

export default function MyBookingPage({words:all}){
 const words=all.mine;
 const display=React.useSyncExternalStore(productState.subscribe,productState.getSnapshot,productState.getSnapshot);
 const usable=admissionAllowed(display);
 // Taken once on opening: a fragment that names a link but holds no valid token is a link that cannot open.
 const [{token,named}]=React.useState(()=>({named:/(?:^#|&)k=/.test(window.location.hash),token:takeLinkToken()}));
 const codes=React.useMemo(()=>createCodeLookup(),[]),links=React.useMemo(()=>createLinkLookup(),[]);
 const language=['en','hi','hi-Latn'].find(item=>item===new URLSearchParams(window.location.search).get('lang')) || 'en';
 const [phone,setPhone]=React.useState('+91'),[code,setCode]=React.useState(''),[sent,setSent]=React.useState(null);
 const [items,setItems]=React.useState(null),[booking,setBooking]=React.useState(null),[error,setError]=React.useState('');
 const [busy,setBusy]=React.useState(false),[opened,setOpened]=React.useState(!token);
 React.useEffect(()=>{if(named && !token)setError(messageFor({code:'link_unavailable'}));},[]);
 const work=async action=>{if(busy)return;setBusy(true);setError('');try{await action();}catch(caught){setError(messageFor(caught));}finally{setBusy(false);}};
 React.useEffect(()=>{
  if(!token || !usable || opened)return;setOpened(true);
  void work(async()=>{const value=await links.open(token);setBooking(value.booking);});
 },[usable,token,opened]);
 const send=()=>work(async()=>{const value=await codes.start({phone:phone.trim(),language,turnstile_token:null});setSent(value.channel);setCode('');});
 const check=()=>work(async()=>{await codes.check(code);const value=await codes.list();setItems(value.items);});
 const open=id=>work(async()=>{const value=await codes.detail(id);setBooking(value.booking);});
 const change=()=>{codes.reset();setSent(null);setItems(null);setBooking(null);setCode('');setError('');};
 return h('section',{className:'proof-booking proof-mine'},h('h1',null,words.title),
  error?h('p',{role:'alert',className:'proof-alert'},error):null,
  booking?h(React.Fragment,null,h(ReceiptFacts,{receipt:booking}),
   items?h('button',{type:'button',onClick:()=>setBooking(null)},words.back):null):
  items?h(React.Fragment,null,h('h2',null,words.list),h('ul',{className:'proof-mine-list'},...items.map(item=>h('li',{key:item.request_id},
   h('button',{type:'button',disabled:busy||!usable,onClick:()=>void open(item.request_id)},
    item.service_name+' · '+when(item.starts_at,item.timezone)+' · '+item.booking_number)))),
   h('button',{type:'button',onClick:change},words.change)):
  h('div',{className:'proof-mine-code'},h('p',null,messageFor({code:'lookup_by_code'})),
   h('div',{className:'proof-field proof-required'},h('label',{htmlFor:'mine-phone'},words.phone),
    h('input',{id:'mine-phone',type:'tel',autoComplete:'tel',value:phone,required:true,disabled:!!sent,
     onChange:event=>setPhone(event.target.value)})),
   sent?h(React.Fragment,null,h('p',{role:'status'},words.sent[sent]),
    h('div',{className:'proof-field proof-required'},h('label',{htmlFor:'mine-code'},words.code),
     h('input',{id:'mine-code',inputMode:'numeric',autoComplete:'one-time-code',maxLength:6,value:code,
      onChange:event=>setCode(event.target.value.replace(/[^0-9]/g,''))})),
    h('button',{type:'button',disabled:busy||!usable||code.length!==6,onClick:()=>void check()},words.check),
    h('button',{type:'button',onClick:change},words.change)):
    h('button',{type:'button',disabled:busy||!usable,onClick:()=>void send()},words.send)));
}
