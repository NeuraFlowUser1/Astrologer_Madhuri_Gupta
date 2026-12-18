// "View my booking" for bookings that the version 1 and 2 engines made before a website moved (kept and read after the
// move, RD-69): what the page draws, what it says while it works, and what its PDF really holds (lane F11). The clinic
// booking is the captured version 2 row of `tests/old_rows.py` (`fixtures/old-rows/v2-clinic-booking.json`), answered
// by this package's own server code (`booking_lookup.list_answer` and `detail_answer`, run with BOOKING_PYTHON); the
// online Google Meet bookings are the version 1 receipt of `booking-browser-fixture.mjs`. The PDF is drawn by the real
// PDF library (BOOKING_BROWSER_NODE_MODULES) and read back from the page's own link. The page runs in a small stand-in
// for React that keeps hooks, store subscriptions, ref callbacks and effects in React's order; no payment, message or
// provider call.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {resolveObjectURL} from 'node:buffer';
import {createBookingDetailsFields} from '../browser/booking/booking-details-fields.mjs';
import {createBookingDetails} from '../browser/booking/booking-details.mjs';
import {appointmentLabel} from '../browser/display-formatting.mjs';
import {receipt} from './booking-browser-fixture.mjs';

const available=!!process.env.BOOKING_BROWSER_NODE_MODULES;
let dependencies;
async function libraries(){
 if(dependencies)return dependencies;
 const require=createRequire(resolve(process.env.BOOKING_BROWSER_NODE_MODULES,'fixture.cjs'));
 const pdf=require('pdf-lib'),fontkit=require('@pdf-lib/fontkit');
 const fontBytes=new Uint8Array(await readFile(new URL('../browser/booking/receipt-assets/source-sans-3-regular.ttf',import.meta.url)));
 return dependencies={...pdf,fontkit,fontBytes};
}
/** The PDF behind the page's own link, read back: its text lines (through the font's Unicode map) and its links. */
async function pdfBehind(href){
 const file=resolveObjectURL(href);assert.ok(file,'the link names a live PDF');assert.equal(file.type,'application/pdf');
 const {PDFDocument,PDFName,PDFArray,PDFRawStream,decodePDFRawStream}=await libraries();
 const doc=await PDFDocument.load(new Uint8Array(await file.arrayBuffer())),unicode=new Map(),streams=[];
 for(const [,object] of doc.context.enumerateIndirectObjects())if(object instanceof PDFRawStream){
  const text=Buffer.from(decodePDFRawStream(object).decode()).toString('utf8');streams.push(text);
  for(const section of text.matchAll(/beginbfchar([\s\S]*?)endbfchar/g))for(const pair of section[1].matchAll(/<([0-9A-F]+)>\s*<([0-9A-F]+)>/gi))
   unicode.set(pair[1].toUpperCase(),pair[2].match(/.{4}/g).map(code=>String.fromCharCode(parseInt(code,16))).join(''));
 }
 const lines=[];for(const stream of streams)for(const match of stream.matchAll(/<([0-9A-F]+)>\s*Tj/gi))
  lines.push(match[1].match(/.{4}/g).map(code=>unicode.get(code.toUpperCase())||'').join(''));
 const links=[];for(const page of doc.getPages()){
  const annotations=page.node.lookupMaybe(PDFName.of('Annots'),PDFArray);
  if(annotations)for(let i=0;i<annotations.size();i++)links.push(doc.context.lookup(annotations.get(i)).lookup(PDFName.of('A')).lookup(PDFName.of('URI')).decodeText());
 }
 return {pages:doc.getPageCount(),lines,links};
}

/** The 2.0 server's answers to "View my booking" for the captured version 2 clinic row (list, then her one booking). */
function capturedClinicAnswers(){
 const release=fileURLToPath(new URL('..',import.meta.url));
 const run=spawnSync(process.env.BOOKING_PYTHON || 'python3',['-I','-B','-c','import json,os,sys;sys.path[:0]=[sys.argv[1],os.path.join(sys.argv[1],"engine")];'
  +'from tests.old_rows import reads;from appointment_system.booking_lookup import detail_answer,list_answer;'
  +'r=reads("v2-clinic-booking");d=r["details"];'
  +'print(json.dumps({"list":list_answer(r["details_list"]),"detail":detail_answer(d,d["booking"]["request_id"])}))',release],
  {encoding:'utf8',timeout:60000,env:{PATH:process.env.PATH,PYTHONDONTWRITEBYTECODE:'1'}});
 assert.equal(run.status,0,'the server code answered the captured row: '+run.stderr.slice(-400));
 return JSON.parse(run.stdout);
}

const json=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json'}});
/** The details route: every call is recorded with its body and signal; a call can be held until released. */
function server(answer){
 const saved=globalThis.fetch,calls=[],holds=new Map();
 globalThis.fetch=async(path,init)=>{const call={path,body:JSON.parse(init.body),signal:init.signal};calls.push(call);
  const count=calls.length;await holds.get(count);return answer(call.body,count);};
 return {calls,restore:()=>{globalThis.fetch=saved;},
  hold(count){let release;holds.set(count,new Promise(resolve=>{release=resolve;}));return release;}};
}
function product(){
 let snapshot={enabled:true,verified:true,checking:false,activation_epoch:'9b1c4e70-2d3f-4a5b-8c6d-7e8f90a1b2c3',foreground_revision:1};const listeners=new Set();
 return {getSnapshot:()=>snapshot,subscribe:listener=>{listeners.add(listener);return()=>listeners.delete(listener);},
  change(value){snapshot={...snapshot,...value};for(const listener of listeners)listener();}};
}
/** One "View my booking" section on a page: hooks keep their slots, stores are subscribed, refs and effects run as React runs them. */
function page({brand,contacts}){
 const slots=[],display=product(),focused=[];let index=0,effects=[],refs=[],attached=[];
 const React={Fragment:'fragment',useId:()=>'id',
  useRef(value){const slot=index++;return slots[slot]??={current:value};},
  useSyncExternalStore(subscribe,get){const slot=index++;slots[slot]??={stop:subscribe(()=>{})};return get();},
  useEffect(effect,deps){const slot=index++,old=slots[slot];
   if(!old || deps.some((value,i)=>!Object.is(value,old.deps[i])))effects.push(()=>{old?.cleanup?.();slots[slot]={deps,cleanup:effect()};});},
  createElement(tag,props,...children){
   if(typeof tag==='function')return tag({...props,children});
   const node={tag,props:props||{},children,focus:()=>focused.push(node)};
   if(typeof node.props.ref==='function')refs.push([node.props.ref,node]);return node;
  }};
 const Fields=createBookingDetailsFields(React,{browser:{product:display},brand,loadPDF:libraries,contacts});
 return {display,focused,
  render(props={active:true}){
   index=0;effects=[];refs=[];const tree=Fields(props);
   for(const [ref] of attached)ref(null);for(const [ref,node] of refs)ref(node);attached=refs;
   for(const effect of effects)effect();return tree;
  },
  unmount(){for(const [ref] of attached)ref(null);attached=[];for(const slot of slots){slot?.cleanup?.();slot?.stop?.();}}};
}
const kids=node=>(node?.children||[]).flat(Infinity);
const words=node=>node===null||node===undefined||typeof node==='boolean'?'':typeof node!=='object'?String(node):kids(node).map(words).join('');
function all(node,test,found=[]){if(node && typeof node==='object'){if(test(node))found.push(node);for(const child of kids(node))all(child,test,found);}return found;}
function one(tree,test,what){const found=all(tree,test);assert.equal(found.length,1,what);return found[0];}
const button=(tree,label)=>one(tree,node=>node.tag==='button' && words(node).includes(label),label);
const buttons=(tree,label)=>all(tree,node=>node.tag==='button' && words(node).includes(label));
const input=(tree,name)=>one(tree,node=>node.tag==='input' && node.props.name===name,name);
const links=tree=>all(tree,node=>node.tag==='a' && node.props.className==='abs-download');
const said=(tree,role)=>all(tree,node=>node.props.role===role).map(words).filter(Boolean);
async function until(check,what){for(let i=0;i<3000;i++){if(check())return;await new Promise(done=>setTimeout(done,5));}assert.fail('never: '+what);}
const settle=async()=>{for(let i=0;i<20;i++)await new Promise(done=>setImmediate(done));};
const click=()=>{const event={prevented:false,preventDefault(){event.prevented=true;}};return event;};

function typeAndSearch(view,phone){
 let tree=view.render();input(tree,'full_name').props.onChange({target:{value:'Synthetic Customer'}});
 tree=view.render();input(tree,'phone').props.onChange({target:{value:phone}});
 const submitted=click();one(view.render(),node=>node.tag==='form','form').props.onSubmit(submitted);assert.equal(submitted.prevented,true);
}

test('a clinic booking a version 2 engine made: the page draws it, and its PDF says what the visit needs',{skip:!available},async()=>{
 const answers=capturedClinicAnswers(),id=answers.detail.receipt.request_id,first=answers.detail.receipt;
 assert.equal(answers.detail.capabilities.download_pdf,true);assert.equal(first.facts_version,2);assert.equal(first.payment_method,'at_clinic');
 // The clinic moves her appointment between two reads (the same booking, its next revision).
 const moved=structuredClone(answers.detail);
 Object.assign(moved.receipt,{booking_revision:2,starts_at:'2026-12-10T06:00:00+00:00',ends_at:'2026-12-10T06:20:00+00:00',server_now:'2026-12-08T19:40:00+00:00'});
 let detail=answers.detail;
 const route=server(body=>json(body.request_id?detail:answers.list));
 const view=page({brand:'Lotus Lane Clinic',contacts:[{label:'Doctor First',phone:'+919812345670'}]});
 try{
  // Searching: the button and the status line say so; her only booking opens by itself and takes the focus.
  const search=route.hold(1);typeAndSearch(view,'98765 43210');
  let tree=view.render();
  assert.equal(button(tree,'Finding your booking…').props.disabled,true);
  assert.deepEqual(said(tree,'status'),['Checking the saved booking details…']);assert.equal(one(tree,n=>n.tag==='form','form').props['aria-busy'],true);
  search();await until(()=>words(view.render()).includes('Your appointment details'),'her booking opens');
  assert.deepEqual(route.calls.map(call=>call.body),[{full_name:'Synthetic Customer',phone:'+919876543210'},
   {full_name:'Synthetic Customer',phone:'+919876543210',request_id:id}]);
  tree=view.render();assert.equal(view.focused.at(-1).props.id,'id-results');
  for(const fact of ['Confirmed','Consultation','Doctor First','Test Clinic','Synthetic test address','Pay at the clinic',appointmentLabel(first.starts_at,first.timezone)])
   assert.ok(words(tree).includes(fact),fact);
  assert.equal(links(tree).length,0);

  // The PDF: while it is prepared the page says so and nothing can be pressed twice; it reads her booking twice.
  const preparing=route.hold(3);button(tree,'Download appointment PDF').props.onClick();
  tree=view.render();assert.equal(button(tree,'Preparing PDF…').props.disabled,true);assert.equal(button(tree,'Refresh details').props.disabled,true);
  preparing();await until(()=>links(view.render()).length===2,'the PDF links');
  assert.deepEqual(route.calls.slice(2).map(call=>call.body.request_id),[id,id]);
  tree=view.render();assert.deepEqual(said(tree,'status'),['Your PDF is ready. Use Download PDF or Open PDF.']);assert.deepEqual(said(tree,'alert'),[]);
  const [download,open]=links(tree);
  assert.equal(words(download),'Download PDF');assert.equal(download.props.download,'appointment-'+id+'.pdf');assert.match(download.props.href,/^blob:/);
  assert.equal(words(open),'Open PDF');assert.equal(open.props.href,download.props.href);assert.equal(open.props.download,undefined);
  assert.equal(open.props.target,'_blank');assert.equal(open.props.rel,'noopener noreferrer');
  let event=click();download.props.onClick(event);assert.equal(event.prevented,false,'a current PDF opens');

  const proof=await pdfBehind(download.props.href),text=proof.lines.join('\n');
  assert.equal(proof.pages,1);
  for(const line of ['Appointment details','Lotus Lane Clinic','Consultation','Doctor: Doctor First',
   'Appointment: '+appointmentLabel(first.starts_at,first.timezone),'Time zone: Asia/Kolkata','Agreed fee: ₹800',
   'Payment method: Pay at the clinic','Amount to pay at the clinic: ₹800','Booking reference: '+id,
   'Clinic: Test Clinic — Synthetic test address','Directions: Open map','For cancellations or changes, contact the clinic.',
   'Doctor First: +919812345670','Appointment details only. This document is not a tax invoice.'])assert.ok(proof.lines.includes(line),line);
  for(const absent of ['Duration:','Payment recorded:','Refund recorded:','Google Meet','Synthetic Customer','+919876543210','customer@example'])
   assert.ok(!text.includes(absent),absent);
  assert.deepEqual(proof.links,[first.location.maps_url]);

  // The clinic moved the appointment: refreshing shows the new time, and the earlier PDF can no longer be opened.
  detail=moved;await button(tree,'Refresh details').props.onClick();
  const after=view.render();assert.equal(links(after).length,0);assert.ok(words(after).includes(appointmentLabel(moved.receipt.starts_at,first.timezone)));
  event=click();download.props.onClick(event);assert.equal(event.prevented,true,'a link drawn before the change opens nothing');
  assert.equal(button(after,'Download appointment PDF').props.disabled,false);
  button(after,'Download appointment PDF').props.onClick();await until(()=>links(view.render()).length===2,'the new PDF');
  const again=await pdfBehind(links(view.render())[0].props.href);
  assert.ok(again.lines.includes('Appointment: '+appointmentLabel(moved.receipt.starts_at,first.timezone)));
  assert.ok(!again.lines.includes('Appointment: '+appointmentLabel(first.starts_at,first.timezone)));

  // She leaves the page while a PDF is being prepared: its read is stopped and no PDF stays behind.
  const href=links(view.render())[0].props.href,next=route.calls.length+1,leaving=route.hold(next);
  button(view.render(),'Download appointment PDF').props.onClick();await until(()=>route.calls.length===next,'the PDF read');
  assert.equal(route.calls[next-1].signal.aborted,false);
  view.unmount();assert.equal(route.calls[next-1].signal.aborted,true);assert.equal(resolveObjectURL(href),undefined);
  leaving();await settle();assert.equal(route.calls.length,next);
 }finally{view.unmount();route.restore();}
});

const meet='https://meet.google.com/abc-defg-hij';
const ids=['3c1f6a2e-8b4d-4e5f-9a6b-7c8d9e0f1a2b','4d2a7b3f-9c5e-4f6a-8b7c-8d9e0f1a2b3c','5e3b8c4a-0d6f-4a7b-9c8d-9e0f1a2b3c4d'];
/** A version 1 booking as the 2.0 server answers it: the fixture's receipt, confirmed and paid online, with a Meet link. */
function v1(id,change={}){
 const value={...receipt(id),appointment_state:'confirmed',payment_state:'captured',captured_paise:210000,booking_revision:1,
  meeting_mode:'google_meet',meeting_state:'ready',meet_url:meet,acknowledgement_state:'delivered',meeting_email_state:'provider_accepted',
  payment_checked_at:'2026-10-03T05:01:00+00:00',payment_evidence_source:'provider_observation',...change};
 delete value.next_actions;return value;
}
const bookings=[v1(ids[0]),v1(ids[1],{service_name:'परामर्श'}),
 v1(ids[2],{service_name:'Follow-up consultation',appointment_state:'cancelled',meeting_state:'cancelled',meet_url:null,payment_state:'refunded',refunded_paise:210000})];
const row=r=>Object.fromEntries(['appointment_state','booking_revision','ends_at','request_id','service_name','starts_at','timezone'].map(key=>[key,r[key]]));
const listOf=(rows,next_cursor)=>({version:1,kind:'list',server_now:bookings[0].server_now,items:rows.map(row),next_cursor});
const detailOf=r=>({version:1,kind:'detail',receipt:r,capabilities:{refresh:true,download_pdf:r.appointment_state==='confirmed'}});

test('online bookings a version 1 engine made: the list, a failed refresh, a display check during the PDF, and the PDF itself',{skip:!available},async()=>{
 let failing=false;
 const route=server(body=>failing?json({code:'temporarily_unavailable'},503):body.request_id?json(detailOf(bookings.find(r=>r.request_id===body.request_id))):
  body.cursor==='page-2'?json(listOf(bookings.slice(2),null)):json(listOf(bookings.slice(0,2),'page-2')));
 const view=page({brand:'Riverbend Practice',contacts:[{label:'Front desk',phone:'+919812345670'}]});
 try{
  // A phone number that cannot be hers: the field says so, takes the focus, and nothing is sent.
  typeAndSearch(view,'12');let tree=view.render();
  assert.equal(input(tree,'phone').props['aria-invalid'],true);assert.equal(input(tree,'full_name').props['aria-invalid'],false);
  assert.equal(one(tree,n=>n.props.id==='id-phone-hint','hint').props.className,'abs-action-error');
  assert.equal(one(tree,n=>n.props.id==='id-full_name-hint','hint').props.className,'abs-lookup-hint');
  assert.equal(view.focused.at(-1).props.name,'phone');assert.equal(route.calls.length,0);

  // Her bookings: version 1 rows name no doctor; "Show more bookings" adds the next page once.
  typeAndSearch(view,'9876543210');await until(()=>words(view.render()).includes('Your bookings'),'the list');
  tree=view.render();assert.equal(all(tree,n=>n.props.className==='abs-lookup-doctor').length,0);
  assert.equal(all(one(tree,n=>n.tag==='ul','list'),n=>n.tag==='li').length,2);
  button(tree,'Show more bookings').props.onClick();await until(()=>all(view.render(),n=>n.tag==='li').length===3,'the second page');
  tree=view.render();assert.equal(buttons(tree,'Show more bookings').length,0);assert.equal(route.calls.at(-1).body.cursor,'page-2');
  assert.ok(words(button(tree,'Follow-up consultation')).includes('Cancelled'));

  // One booking opened: its facts and the PDF button; a refresh that fails keeps them, marked as possibly out of date.
  button(tree,'Consultation').props.onClick();await until(()=>words(view.render()).includes('Your appointment details'),'the booking');
  tree=view.render();assert.equal(view.focused.at(-1).props.id,'id-results');assert.ok(words(tree).includes('Open Google Meet'));
  failing=true;await button(tree,'Refresh details').props.onClick();
  tree=view.render();
  assert.ok(said(tree,'status').includes('These are the last details we could read. Refresh before using these details or downloading a PDF.'));
  assert.deepEqual(said(tree,'alert'),['We could not check your booking just now. Please try again.']);
  assert.equal(button(tree,'Download appointment PDF').props.disabled,true);
  failing=false;await button(tree,'Refresh details').props.onClick();
  tree=view.render();assert.deepEqual(said(tree,'alert'),[]);assert.equal(button(tree,'Download appointment PDF').props.disabled,false);

  // A display check starts while the PDF is prepared: its read is stopped quietly, and the button waits for the check.
  const held=route.calls.length+1,release=route.hold(held);
  button(tree,'Download appointment PDF').props.onClick();await until(()=>route.calls.length===held,'the PDF read');
  view.display.change({checking:true});assert.equal(route.calls[held-1].signal.aborted,true);
  tree=view.render();assert.equal(button(tree,'Download appointment PDF').props.disabled,true);assert.deepEqual(said(tree,'alert'),[]);
  release();await settle();view.display.change({checking:false});
  tree=view.render();assert.equal(links(tree).length,0);assert.deepEqual(said(tree,'alert'),[]);
  assert.equal(button(tree,'Download appointment PDF').props.disabled,false);

  button(tree,'Download appointment PDF').props.onClick();await until(()=>links(view.render()).length===2,'the PDF links');
  tree=view.render();const proof=await pdfBehind(links(tree)[0].props.href),text=proof.lines.join('\n');
  for(const line of ['Riverbend Practice','Consultation','Appointment: '+appointmentLabel(bookings[0].starts_at,'Asia/Kolkata'),'Duration: 30 minutes',
   'Agreed fee: ₹2,100','Payment recorded: ₹2,100','Refund recorded: ₹0','Booking reference: '+ids[0],'Google Meet: '+meet])assert.ok(proof.lines.includes(line),line);
  // Version 1 names no doctor, no payment method and no clinic contacts, whatever the page was given.
  for(const absent of ['Doctor:','Payment method:','For cancellations','Front desk','+919812345670'])assert.ok(!text.includes(absent),absent);
  assert.deepEqual(proof.links,[meet]);

  // Back to the list: the focus returns to the booking she opened. A booking the PDF's font cannot draw says so.
  button(tree,'Back to my bookings').props.onClick();tree=view.render();
  assert.equal(view.focused.at(-1).tag,'button');assert.ok(words(view.focused.at(-1)).startsWith('Consultation'));
  button(tree,'परामर्श').props.onClick();await until(()=>words(view.render()).includes('Your appointment details'),'the second booking');
  button(view.render(),'Download appointment PDF').props.onClick();await until(()=>said(view.render(),'alert').length>0,'the PDF refusal');
  tree=view.render();assert.deepEqual(said(tree,'alert'),['The PDF cannot display these details correctly. Please use the details on this page.']);
  assert.equal(links(tree).length,0);assert.ok(words(tree).includes('परामर्श'));
 }finally{view.unmount();route.restore();}
});

test('a display check that ends a refresh of her booking leaves the page usable, not busy for good (F11-1)',async()=>{
 const display=product();let hold=null;
 const fetcher=async(_path,init)=>{const body=JSON.parse(init.body);if(hold)await hold;
  return json(body.request_id?detailOf(bookings[0]):listOf(bookings.slice(0,1),null));};
 const controller=createBookingDetails({product:display,fetcher}),stop=controller.start(null);
 try{
  controller.edit('full_name','Synthetic Customer');controller.edit('phone','9876543210');await controller.search();
  assert.equal(controller.getSnapshot().status,'detail');assert.equal(controller.getSnapshot().busy,false);
  let release;hold=new Promise(resolve=>{release=resolve;});
  const refreshed=controller.refresh().then(()=>'read',error=>error.code);await settle();assert.equal(controller.getSnapshot().busy,true);
  // The periodic display check closes admission while the read is out; its answer is then not shown.
  display.change({checking:true});hold=null;release();assert.equal(await refreshed,'request_cancelled');
  display.change({checking:false});
  let state=controller.getSnapshot();
  assert.equal(state.busy,false);assert.equal(state.stale,false);assert.equal(state.error,'');assert.equal(state.receipt.request_id,ids[0]);
  assert.equal((await controller.refresh()).request_id,ids[0]);state=controller.getSnapshot();assert.equal(state.busy,false);assert.equal(state.status,'detail');
 }finally{stop();}
});
