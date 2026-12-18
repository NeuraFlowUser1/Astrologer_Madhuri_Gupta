/** The proof website's general entry: its public pages, its enquiry forms and the booking pages' lazy chunks. React is
 * the website's own (no JSX: React.createElement only). Nothing here imports a booking module statically. */
import * as React from 'react';
import {createRoot} from 'react-dom/client';
import {createReactBindings} from '../../appointment-system/browser/react-bindings.mjs';
import site from '../../appointment-settings/proof-site.json';
import words from './words.json';
import {Link,useLocation,useNavigate} from './router.mjs';
import {EnquiryForm} from './enquiry-form.mjs';
import './site.css';

const h=React.createElement;
const {ProductNavigationCheck,BookingRoute,BookingLink,BookingNavigationLink}=createReactBindings(React,{Link,useLocation,useNavigate},
 {surfaces:site.surfaces});
// Each booking page is its own lazy chunk, loaded only once booking is verified ON (BookingRoute mounts it then).
const BOOKING={'/booking':()=>import('./booking-form.mjs'),'/booking/receipt':()=>import('./receipt-page.mjs'),
 '/booking/details':()=>import('./details-page.mjs'),'/booking/choose':()=>import('./panel-page.mjs'),
 '/booking/mine':()=>import('./my-booking-page.mjs')};
const forms=site.enquiry.forms;

function LazyPage({load}){
 const [page,setPage]=React.useState(null);
 React.useEffect(()=>{let live=true;void load().then(module=>{if(live)setPage(()=>module.default);});return()=>{live=false;};},[load]);
 return page?h(page,{site,words}):h('p',{className:'proof-loading',role:'status'},words.pages.loading);
}

function Header(){
 return h('header',{className:'proof-header'},
  h(Link,{to:'/',className:'proof-brand'},h('img',{src:'/mark.svg',alt:'',width:28,height:28}),site.brand),
  h('nav',{'aria-label':'Main'},h(Link,{to:'/'},words.nav.home),h(Link,{to:'/contact'},words.nav.contact),
   forms.some(form=>form.path==='/questions')?h(Link,{to:'/questions'},words.nav.questions):null,
   h(BookingNavigationLink,{to:'/booking',className:'proof-nav-book'},words.nav.book),
   h(BookingNavigationLink,{to:'/booking/mine'},words.nav.myBooking)));
}

function ContactLines(){
 const [copied,setCopied]=React.useState('');
 return h('ul',{className:'proof-contact-lines'},...words.contactLines.map(line=>h('li',{key:line.label},
  h('span',null,line.label+': '+line.value),
  h('button',{type:'button',onClick:()=>{void navigator.clipboard?.writeText(line.value).then(()=>setCopied(line.label),()=>{});}},line.copy),
  copied===line.label?h('span',{role:'status'},' ✓'):null)));
}

function Help(){
 const [open,setOpen]=React.useState(false),id=React.useId();
 return h('div',{className:'proof-help'},h('button',{type:'button','aria-expanded':open,'aria-controls':id,onClick:()=>setOpen(!open)},words.help.button),
  h('p',{id,hidden:!open},words.help.text));
}

function PublicPage({path}){
 const page=words.pages[path],form=forms.find(item=>item.path===path);
 if(!page || (path==='/questions' && !form))return h('section',{className:'proof-page'},h('h1',null,'Page not found'),
  h('p',null,'This page does not exist. The home page lists everything this website offers.'),h(Link,{to:'/'},words.nav.home));
 return h('section',{className:'proof-page'},h('h1',null,page.title),...page.body.map((line,index)=>h('p',{key:index},line)),
  path==='/'?h('p',null,h(BookingLink,{to:'/booking',className:'proof-cta',offText:words.nav.offBook},words.nav.book)):null,
  path==='/contact' && site.enquiry.style==='digits'?h(React.Fragment,null,h(Help),h(ContactLines)):null,
  form?h(EnquiryForm,{key:form.channel,form,site,words}):null);
}

function App(){
 const {pathname}=useLocation(),path=pathname.replace(/\/+$/,'').toLowerCase() || '/',booking=BOOKING[path];
 return h(React.Fragment,null,h(ProductNavigationCheck),h(Header),
  h('main',{id:'main',className:'proof-main','data-layout':site.layout},
   booking?h(BookingRoute,null,h(LazyPage,{key:path,load:booking})):h(PublicPage,{path})),
  h('footer',{className:'proof-footer'},h('p',null,site.brand+' · '+words.contactLines.map(line=>line.value).join(' · '))));
}

createRoot(document.getElementById('root')).render(h(App));
