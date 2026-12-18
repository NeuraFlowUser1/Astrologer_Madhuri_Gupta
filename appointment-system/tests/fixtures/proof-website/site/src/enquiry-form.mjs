/** The proof website's question form over the package's enquiry controller (browser/enquiry). Two neutral settings:
 * `field` (a question is required, the mobile number is optional, one code field, an optional booking number) and
 * `digits` (a blank question is allowed and sent as the website's default words, the mobile number is required, the code
 * goes into six boxes in a dialog). Every workflow decision stays the package's. */
import * as React from 'react';
import {createEnquiryBrowser,createUseEnquiry} from '../../appointment-system/browser/enquiry/index.mjs';

const h=React.createElement;
let shared=null;
const useEnquiryFor=site=>{shared??=createUseEnquiry(React,createEnquiryBrowser(site.enquiry_profile));return shared;};
const EMAIL=/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
export function normalPhone(value){
 const compact=value.replace(/[\s()-]/g,'');
 if(!compact)return '';
 if(/^[6-9][0-9]{9}$/.test(compact))return '+91'+compact;
 return /^\+[1-9][0-9]{6,14}$/.test(compact)?compact:null;
}

function problems(values,settings,words){
 const result={},name=values.name.trim(),phone=normalPhone(values.phone),message=values.message.trim();
 if(name.length<2 || name.length>100)result.name=words.errors.name;
 if(!EMAIL.test(values.email.trim()))result.email=words.errors.email;
 if(phone===null)result.phone=words.errors.phone;
 else if(!phone && settings.phone==='required')result.phone=words.errors.phoneRequired;
 if(settings.message==='required' && (message.length<5 || message.length>4000))result.message=words.errors.message;
 else if(settings.message!=='required' && message.length>4000)result.message=words.errors.message;
 else if(values.reference.trim() && (words.referencePrefix+values.reference.trim()+'\n\n'+message).length>4000)result.message=words.errors.tooLong;
 return result;
}

function payload(values,settings,words,form){
 const message=values.message.trim() || words.defaultMessage,reference=values.reference.trim();
 return {name:values.name.trim(),email:values.email.trim(),phone:normalPhone(values.phone) || '',subject:words.subject,
  message:reference?words.referencePrefix+reference+'\n\n'+message:message,source:form.source,kind:'contact'};
}

function Digits({words,onCode,disabled,version}){
 const [digits,setDigits]=React.useState(['','','','','','']),refs=React.useRef([]);
 React.useEffect(()=>{setDigits(['','','','','','']);},[version]);
 const set=next=>{setDigits(next);onCode(next.join(''));};
 return h('div',{className:'proof-digits'},...digits.map((digit,index)=>h('input',{key:index,ref:node=>{refs.current[index]=node;},
  'aria-label':words.digit+(index+1),inputMode:'numeric',autoComplete:index===0?'one-time-code':'off',maxLength:1,value:digit,disabled,
  onChange:event=>{const value=event.target.value.replace(/[^0-9]/g,'').slice(-1);const next=[...digits];next[index]=value;set(next);
   if(value && index<5)refs.current[index+1]?.focus();},
  onKeyDown:event=>{if(event.key==='Backspace' && !digits[index] && index>0){event.preventDefault();refs.current[index-1]?.focus();}},
  onPaste:event=>{const text=(event.clipboardData?.getData('text') || '').replace(/[^0-9]/g,'').slice(0,6);if(!text)return;
   event.preventDefault();const next=[...digits];[...text].forEach((value,offset)=>{if(index+offset<6)next[index+offset]=value;});set(next);
   refs.current[Math.min(5,index+text.length)]?.focus();}})));
}

function Dialog({title,closeLabel,onClose,children}){
 const node=React.useRef(null),titleId=React.useId();
 React.useEffect(()=>{node.current?.querySelector('input:not(:disabled),button:not(:disabled)')?.focus();},[]);
 const keys=event=>{
  if(event.key==='Escape'){event.preventDefault();onClose();return;}
  if(event.key!=='Tab')return;
  const items=[...node.current.querySelectorAll('button:not(:disabled), input:not(:disabled)')];if(!items.length)return;
  const first=items[0],last=items.at(-1);
  if(event.shiftKey && document.activeElement===first){event.preventDefault();last.focus();}
  else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first.focus();}
 };
 return h('div',{className:'proof-dialog-backdrop'},h('div',{ref:node,role:'dialog','aria-modal':true,'aria-labelledby':titleId,
  className:'proof-dialog',onKeyDown:keys},h('h2',{id:titleId},title),children,
  h('button',{type:'button',className:'proof-dialog-close',onClick:onClose},closeLabel)));
}

const blank={name:'',email:'',phone:'',message:'',topic:'',reference:''};

export function EnquiryForm({form,site,words:all}){
 const words=all.enquiry,settings=site.enquiry,flow=useEnquiryFor(site)(form.channel),digits=settings.style==='digits';
 const [values,setValues]=React.useState(blank),[touched,setTouched]=React.useState({}),[tried,setTried]=React.useState(false);
 const [code,setCode]=React.useState(''),[dialog,setDialog]=React.useState(true),[codeVersion,setCodeVersion]=React.useState(0);
 const id=name=>(digits?'':'contact-')+name,errors=problems(values,settings,words),shown=name=>(tried || touched[name])?errors[name]:'';
 const receipt=flow.receipt,generation=receipt?.generation;
 React.useEffect(()=>{setCode('');setCodeVersion(version=>version+1);},[generation]);
 const edit=name=>event=>{setValues({...values,[name]:event.target.value});setTouched({...touched,[name]:true});};
 const submit=event=>{event.preventDefault();setTried(true);
  if(Object.keys(errors).length)return;setDialog(true);void flow.start(payload(values,settings,words,form));};
 const restart=async()=>{if(await flow.restart()){setValues(blank);setTouched({});setTried(false);setCode('');}};
 const expired=!!receipt && (receipt.state==='expired' || receipt.state==='locked' || flow.expired);
 const received=receipt?.state==='received';
 const field=(name,label,input,required)=>h('div',{className:'proof-field'+(required?' proof-required':''),key:name},
  h('label',{htmlFor:id(name)},label),input,shown(name)?h('p',{className:'proof-field-error',id:id(name)+'-error'},shown(name)):null);
 const text=(name,label,properties={},required=true)=>field(name,label,h(properties.rows?'textarea':'input',{id:id(name),name,value:values[name],
  required,'aria-invalid':!!shown(name),'aria-describedby':shown(name)?id(name)+'-error':undefined,onChange:edit(name),...properties}),required);
 const draft=h('form',{noValidate:true,onSubmit:submit,className:'proof-enquiry','aria-label':words.send},
  text('name',words.name,{autoComplete:'name',maxLength:100,readOnly:flow.started}),
  text('email',words.email,{type:'email',autoComplete:'email',maxLength:254,readOnly:flow.started}),
  text('phone',words.phone,{type:'tel',autoComplete:'tel',maxLength:32,readOnly:flow.started},settings.phone==='required'),
  settings.reference?h(React.Fragment,null,
   field('topic',words.topic,h('select',{id:id('topic'),value:values.topic,disabled:flow.started,onChange:edit('topic')},
    h('option',{value:''},words.topics[0]),...words.topics.slice(1).map(topic=>h('option',{key:topic,value:topic},topic))),false),
   text('reference',words.reference,{maxLength:20,readOnly:flow.started},false)):null,
  text('message',words.message,{rows:5,maxLength:4000,readOnly:flow.started},settings.message==='required'),
  tried && Object.keys(errors).length && !digits?h('p',{role:'alert','data-contact-error-summary':''},Object.values(errors).join(' ')):null,
  h('button',{type:'submit',disabled:flow.busy || flow.blocked || flow.started},words.send));
 // The step after saving: the code, the saved question's status and the retry of the same request.
 const status=received?words.received:expired?words.expired:receipt?words.codeSent:'';
 const codeStep=h('div',{className:'proof-code-step'},
  h('p',{role:'status','data-contact-status':''},status),
  flow.error?h('p',{role:'alert','data-contact-error-summary':''},flow.error):null,
  !received && receipt && !expired?(digits?h(Digits,{words,onCode:setCode,disabled:flow.busy,version:codeVersion}):
   h('div',{className:'proof-field'},h('label',{htmlFor:'contact-code'},words.code),h('input',{id:'contact-code',inputMode:'numeric',
    autoComplete:'one-time-code',maxLength:6,value:code,disabled:flow.busy,onChange:event=>setCode(event.target.value.replace(/[^0-9]/g,''))}))):null,
  !received && receipt?h('div',{className:'proof-actions'},
   h('button',{type:'button','data-contact-verify':'',disabled:flow.busy || expired,onClick:()=>void flow.verify(code)},words.verify),
   h('button',{type:'button','data-contact-check':'',disabled:flow.busy,onClick:()=>void flow.check()},words.check),
   h('button',{type:'button','data-contact-resend':'',disabled:flow.busy || receipt.sends_remaining<=0 || flow.resendWait>0,
    onClick:()=>void flow.resend()},words.resend)):null);
 const retry=flow.retry==='start' || (flow.started && !receipt && flow.error)?h('div',{className:'proof-retry'},
  flow.error?h('p',{role:'alert'},flow.error):null,
  h('button',{type:'button','data-contact-retry':'',disabled:flow.busy,onClick:()=>void flow.retryRequest()},words.retry)):null;
 if(digits){
  if(received)return h('section',{className:'proof-enquiry-done','aria-live':'polite'},h('h2',null,words.receivedTitle),h('p',null,words.received),
   h('button',{type:'button',disabled:flow.busy,onClick:()=>void restart()},words.another));
  if(!flow.started)return draft;
  if(!receipt)return h('div',{className:'proof-enquiry-saving'},retry || h('p',{role:'status'},words.codeSent));
  return dialog?h(Dialog,{title:words.dialogTitle,closeLabel:words.close,onClose:()=>setDialog(false)},codeStep):
   h('div',{className:'proof-enquiry-paused'},h('button',{type:'button',onClick:()=>setDialog(true)},words.continue));
 }
 // One field: the form, the code and the saved question's status stay together in one place.
 return h('div',{className:'proof-enquiry-box','data-contact-form':''},draft,retry,flow.started && receipt?codeStep:null,
  received?h('button',{type:'button','data-contact-restart':'',disabled:flow.busy,onClick:()=>void restart()},words.another):null);
}
