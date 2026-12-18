/** The proof website's booking page over the package's version 1/2-shaped interface (browser/booking/index.mjs), in one
 * of two layouts named by the build (never by a folder name): `single-form` (everything on one form, with the birth
 * details) and `stepped` (one title and four steps under a sticky step strip). Several providers are offered as one
 * choice of who you see. Every booking decision stays the package's controller's. */
import * as React from 'react';
import {useBooking,DateField,BirthTimeField,VerificationFields,ReceiptFields} from './ui-adapter.mjs';
import {localDate} from '../../appointment-system/browser/display-formatting.mjs';

const h=React.createElement;
const timeLabel=(value,zone)=>new Intl.DateTimeFormat('en-IN',{hour:'numeric',minute:'2-digit',timeZone:zone}).format(new Date(value));
const plusDays=(day,count)=>{const value=new Date(day+'T00:00:00Z');value.setUTCDate(value.getUTCDate()+count);return value.toISOString().slice(0,10);};
const reduced=()=>window.matchMedia?.('(prefers-reduced-motion: reduce)').matches===true;

/** Moves to a step's heading: the page scrolls once, the heading takes focus, the strip stays under the header. */
function goTo(id){
 const node=document.getElementById(id);if(!node)return;
 node.closest('section')?.scrollIntoView({block:'start',behavior:'auto'});node.focus({preventScroll:true});
}

function Field({label,required,children,className=''}){
 return h('div',{className:'proof-field '+className+(required?' proof-required':'')},label,children);
}

export function BookingFields({flow,words,site,stepped}){
 const {state,dispatch}=flow,policy=state.policy?.policy,services=policy?policy.services.filter(item=>item.enabled):[];
 const resources=Object.fromEntries((policy?.resources || []).map(item=>[item.id,item.name]));
 const several=new Set(services.map(item=>item.resource_id)).size>1,selected=services.find(item=>item.id===state.service);
 const today=policy?localDate(new Date(Date.now()+state.serverOffset).toISOString(),policy.timezone):'';
 const zone=policy?.timezone || 'Asia/Kolkata',usable=flow.viewAvailable;
 const emailRequired=!!policy && (policy.booking_verification.email || policy.required_contacts.includes('email'));
 const detail=name=>event=>dispatch({type:'details',name,value:event.target.value});
 const advance=()=>goTo('appointment-title');
 const chooseService=id=>dispatch({type:'edit',name:'service',value:id});
 const serviceChoice=several || stepped?h('fieldset',{className:several?'provider-choices':'service-choices'},
  h('legend',null,several?words.provider:words.service),...services.map(item=>h('label',{key:item.id,className:'proof-choice'},
   h('input',{type:'radio',name:'service',value:item.id,checked:state.service===item.id,disabled:!usable,
    onChange:()=>chooseService(item.id),
    // A deliberate click, Enter or Space moves on; the arrow keys only change the choice (they never scroll).
    onClick:event=>{if(stepped && event.detail>0)advance();},
    onKeyDown:event=>{if(stepped && (event.key==='Enter' || event.key===' ')){event.preventDefault();chooseService(item.id);advance();}}}),
   h('span',null,several?resources[item.resource_id]+' — '+item.name:item.name)))):
  Field({label:h('label',{htmlFor:'service'},words.service),required:true,children:h('select',{id:'service',value:state.service,required:true,
   disabled:!usable,onChange:event=>chooseService(event.target.value)},...services.map(item=>h('option',{key:item.id,value:item.id},item.name)))});
 const times=h('div',{className:'proof-times'},
  h('div',{className:'proof-required'},h(DateField,{label:words.date,name:'appointmentDate',value:state.day,required:true,min:today,
   max:today?plusDays(today,policy.horizon_days):'',available:usable,onChange:value=>{if(value)dispatch({type:'edit',name:'day',value});}})),
  h('fieldset',{className:'slot-choices'},h('legend',null,words.times),
   state.slotsStatus==='loading'?h('p',{role:'status'},words.loadingTimes):null,
   state.slotsStatus==='error'?h('button',{type:'button',onClick:()=>dispatch({type:'edit',name:'day',value:state.day})},words.retryTimes):null,
   state.slotsStatus==='ready' && !state.slots.length?h('p',null,words.noTimes):null,
   ...state.slots.map(slot=>stepped?h('button',{key:slot.starts_at,type:'button','data-booking-time':slot.starts_at,
    'aria-pressed':state.slot?.starts_at===slot.starts_at,disabled:!usable,onClick:()=>dispatch({type:'edit',name:'slot',value:slot})},timeLabel(slot.starts_at,zone)):
    h('label',{key:slot.starts_at,className:'proof-choice'},h('input',{type:'radio',name:'time',value:slot.starts_at,disabled:!usable,
     checked:state.slot?.starts_at===slot.starts_at,onChange:()=>dispatch({type:'edit',name:'slot',value:slot})}),timeLabel(slot.starts_at,zone)))));
 const input=(name,label,properties={},required=false)=>Field({label:h('label',{htmlFor:name},label),required,
  children:h(properties.rows?'textarea':'input',{id:name,name,value:state.details[name],required,onChange:detail(name),...properties})});
 const india=state.details.country!=='other';
 const contact=h('div',{className:'proof-contact'},
  input('full_name',words.name,{autoComplete:'name',maxLength:100,minLength:2},true),
  input('email',words.email,{type:'email',autoComplete:'email',maxLength:254},emailRequired),
  stepped?Field({label:h('label',{htmlFor:'country'},words.country),children:h('select',{id:'country',value:india?'91':'other',
   onChange:event=>dispatch({type:'details',name:'country',value:event.target.value})},h('option',{value:'91'},words.countryIndia),
   h('option',{value:'other'},words.countryOther))}):null,
  input('phone',words.phone,{type:'tel',autoComplete:'tel',maxLength:20,pattern:stepped?(india?'[6-9][0-9 ]{9,11}':'\\+[1-9][0-9]{6,14}'):undefined,
   onChange:event=>{const value=event.target.value;dispatch({type:'details',name:'phone',value});
    if(!stepped)dispatch({type:'details',name:'country',value:value.trim().startsWith('+')?'other':'91'});}},true),
  h(VerificationFields,{flow}),
  input('notes',words.notes,{rows:3,maxLength:1000}));
 const birth=site.birth_details && !stepped?h('div',{className:'proof-birth'},
  h(DateField,{label:words.birthDate,name:'birthDate',value:state.details.birth_date,max:today,yearJump:true,available:usable,
   onChange:value=>dispatch({type:'details',name:'birth_date',value})}),
  h(BirthTimeField,{label:words.birthTime,name:'birthTime',value:state.details.birth_time,available:usable,
   onChange:value=>dispatch({type:'details',name:'birth_time',value})}),
  input('birth_place',words.birthPlace,{autoComplete:'off',maxLength:120})):null;
 const ack=h('label',{className:'proof-ack'},h('input',{type:'checkbox',checked:state.ack,disabled:!usable,
  onChange:event=>dispatch({type:'ack',value:event.target.checked})}),words.ack);
 const ready=flow.available && state.policyFresh && state.slotsFresh && !!state.slot && state.ack && !state.busy;
 const submit=h('button',{type:'submit',className:'proof-submit',disabled:!ready},words.submit);
 return {serviceChoice,times,contact,birth,ack,submit,selected};
}

function Problem({flow,words}){
 const {state}=flow;
 return h(React.Fragment,null,state.error?h('p',{role:'alert',className:'proof-alert'},state.error):null,
  !state.policy && !state.loadingPolicy?h('button',{type:'button',onClick:()=>void flow.loadPolicy()},words.reloadPolicy):null);
}

function SingleForm({flow,words,site}){
 const parts=BookingFields({flow,words,site,stepped:false});
 return h('form',{id:'booking-form',className:'proof-booking-form',noValidate:false,onSubmit:event=>{event.preventDefault();void flow.start();}},
  parts.serviceChoice,parts.times,parts.birth,parts.contact,parts.ack,parts.submit);
}

function Stepped({flow,words,site}){
 const parts=BookingFields({flow,words,site,stepped:true}),form=React.useRef(null),{state}=flow;
 const ids=['service-title','appointment-title','details-title','review-title'];
 const detailsValid=()=>{
  const fields=[...form.current.querySelectorAll('.proof-contact input,.proof-contact select,.proof-contact textarea')];
  const invalid=fields.find(node=>!node.checkValidity());
  if(invalid){invalid.focus();return false;}return true;
 };
 const step=(index,title,body,actions)=>h('section',{className:'proof-step','aria-labelledby':ids[index]},
  h('h2',{id:ids[index],tabIndex:-1},title),body,h('div',{className:'proof-step-actions'},actions));
 const summary=(label,value,target)=>h('div',{className:'proof-summary-row'},h('dt',null,label),h('dd',null,value),
  h('dd',null,h('button',{type:'button',onClick:()=>goTo(target)},words.edit)));
 return h(React.Fragment,null,
  h('nav',{className:'journey-nav','aria-label':words.title},...words.steps.map((label,index)=>h('button',{key:label,type:'button',
   onClick:()=>goTo(ids[index])},(index+1)+'. '+label))),
  h('form',{id:'booking-form',ref:form,className:'proof-stepped-form',onSubmit:event=>{event.preventDefault();void flow.start();}},
   step(0,words.serviceTitle,h(React.Fragment,null,parts.serviceChoice,
    h('p',null,h('span',{className:'selected-service'},parts.selected?.name || ''))),
    h('button',{type:'button',onClick:()=>goTo(ids[1])},words.toDate)),
   step(1,words.appointmentTitle,parts.times,h(React.Fragment,null,
    h('button',{type:'button',onClick:()=>goTo(ids[0])},words.backService),
    h('button',{type:'button',onClick:()=>goTo(ids[2])},words.toDetails))),
   step(2,words.detailsTitle,parts.contact,h(React.Fragment,null,
    h('button',{type:'button',onClick:()=>goTo(ids[1])},words.backDate),
    h('button',{type:'button',onClick:()=>{if(detailsValid())goTo(ids[3]);}},words.toReview))),
   step(3,words.reviewTitle,h(React.Fragment,null,h('dl',{className:'proof-summary'},
    summary(words.steps[0],parts.selected?.name || '',ids[0]),
    summary(words.steps[1],state.slot?state.day+' · '+timeLabel(state.slot.starts_at,state.policy.policy.timezone):'',ids[1]),
    summary(words.steps[2],[state.details.full_name,state.details.phone].filter(Boolean).join(' · '),ids[2])),parts.ack),parts.submit)));
}

export default function BookingPage({site,words:all}){
 const words=all.booking,flow=useBooking(),{state}=flow,stepped=site.layout==='stepped';
 React.useEffect(()=>{if(stepped)document.documentElement.classList.add('proof-has-steps');
  return()=>document.documentElement.classList.remove('proof-has-steps');},[stepped]);
 if(state.credential || state.receipt)return h('section',{className:'proof-booking proof-booking-receipt'},
  h('h1',null,words.title),h(Problem,{flow,words}),h(ReceiptFields,{flow}));
 return h('section',{className:'proof-booking'+(stepped?' proof-stepped':' proof-single'),'data-motion':reduced()?'still':'moving'},
  h('h1',null,words.title),stepped?null:h('p',{className:'proof-intro'},words.intro),h(Problem,{flow,words}),
  h(stepped?Stepped:SingleForm,{flow,words,site}));
}
