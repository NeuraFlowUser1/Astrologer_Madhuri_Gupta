// "View my booking": the lookup's own controls beyond the first search (lane F10). The saved phone number with or
// without its country code, opening one booking of several, refreshing it, going back, more results, the refusals a
// visitor can meet, leaving and returning to the page, the PDF step's failures, and the fields drawn for a list.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBookingDetails,lookupIdentity} from '../browser/booking/booking-details.mjs';
import {createBookingDetailsPDF} from '../browser/booking/booking-details-pdf.mjs';
import {createBookingDetailsFields} from '../browser/booking/booking-details-fields.mjs';
import {epoch,paid} from './booking-browser-format-3-fixture.mjs';
import {receipt as fixtureReceipt} from './booking-browser-fixture.mjs';

const first='5d0b8b52-6d1a-4f0e-9c38-0d8f2b4f7a11',second='6e1c9c63-7e2b-4a1f-8d49-1e9f3c5a8b22',third='7f2dad74-8f3c-4b2a-9e5a-2fa04d6b9c33';
const facts=receipt=>{const value={...receipt};delete value.next_actions;delete value.customer_message_code;return value;};
const row=receipt=>Object.fromEntries(['request_id','booking_revision','service_name','starts_at','ends_at','timezone','appointment_state',
 'facts_version','resource_id','resource_name','display_duration','booking_number','service_id'].map(key=>[key,receipt[key]]));
const list=(ids,next_cursor=null)=>({version:1,kind:'list',server_now:paid(first).server_now,items:ids.map(id=>row(paid(id))),next_cursor});
const detail=(id,changes={})=>({version:1,kind:'detail',receipt:facts(paid(id,changes)),capabilities:{refresh:true,download_pdf:true}});
const json=(value,status=200,headers={})=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json',...headers}});

function product(){
 let snapshot={enabled:true,verified:true,checking:false,activation_epoch:epoch,foreground_revision:1};const listeners=new Set();
 return {getSnapshot:()=>snapshot,subscribe:listener=>{listeners.add(listener);return()=>listeners.delete(listener);},
  change(value){snapshot={...snapshot,...value};for(const listener of listeners)listener();}};
}
/** A details engine: `answer(body)` gives the reply; every call is recorded. */
function lookup(answer){
 const calls=[],display=product();
 const fetcher=async(path,init)=>{const body=JSON.parse(init.body);calls.push(body);return answer(body,calls.length);};
 const controller=createBookingDetails({product:display,fetcher});
 return {controller,calls,display};
}
const typed=controller=>{controller.edit('full_name','Synthetic Visitor');controller.edit('phone','9876543210');};

test('the saved phone number is read with or without its country code',()=>{
 assert.deepEqual(lookupIdentity({full_name:'Synthetic Visitor',phone:'98765 43210',country:'+91'}),{full_name:'Synthetic Visitor',phone:'+919876543210'});
 assert.deepEqual(lookupIdentity({full_name:'Synthetic\tVisitor',phone:'(7700) 900-123',country:'+44'}).phone,'+447700900123');
 assert.equal(lookupIdentity({full_name:'Synthetic Visitor',phone:'+44 7700 900123',country:'international'}).phone,'+447700900123');
 for(const [input,fields] of [[{full_name:'Synthetic Visitor',phone:'7700900123',country:'international'},['phone']],
  [{full_name:'Synthetic Visitor',phone:'7700900123',country:'elsewhere'},['phone']],
  [{full_name:'A',phone:'9876543210',country:'+91'},['full_name']],
  [{full_name:'Synthetic\u0001Visitor',phone:'9876543210',country:'+91'},['full_name']],
  [{full_name:'x'.repeat(101),phone:'phone',country:'+91'},['full_name','phone']],
  [{full_name:'Synthetic Visitor',phone:'9'.repeat(33),country:'+91'},['phone']]])
  assert.throws(()=>lookupIdentity(input),error=>error.code==='invalid_request' && JSON.stringify(error.fields)===JSON.stringify(fields));
});

test('one booking of several is opened, refreshed, left and the list grows without repeats',async()=>{
 const {controller,calls}=lookup(body=>body.request_id?json(detail(body.request_id)):
  body.cursor==='page-2'?json(list([second,third])):json(list([first,second],'page-2')));
 const stop=controller.start(null);typed(controller);
 try{
  await controller.search();let state=controller.getSnapshot();
  assert.equal(state.status,'list');assert.equal(state.items.length,2);assert.equal(state.receipt,null);assert.equal(state.nextCursor,'page-2');
  await controller.open('00000000-0000-4000-8000-000000000000');assert.equal(calls.length,1);
  await controller.open(second);state=controller.getSnapshot();
  assert.equal(state.status,'detail');assert.equal(state.receipt.request_id,second);assert.equal(state.selectedId,second);assert.equal(state.busy,false);
  assert.equal((await controller.refresh()).request_id,second);assert.equal(calls.at(-1).request_id,second);
  controller.back();state=controller.getSnapshot();assert.equal(state.status,'list');assert.equal(state.receipt,null);assert.equal(state.focusTarget,second);
  await controller.more();state=controller.getSnapshot();
  assert.deepEqual(state.items.map(item=>item.request_id),[first,second,third]);assert.equal(state.nextCursor,null);
  // Without a next page, more() sends nothing.
  await controller.more();assert.equal(calls.length,4);
  assert.deepEqual({full_name:calls[1].full_name,phone:calls[1].phone},{full_name:'Synthetic Visitor',phone:'+919876543210'});
 }finally{stop();}
 const shrinking=lookup(body=>body.cursor?json(list([])):json(list([first,second],'page-2')));
 const stopAgain=shrinking.controller.start(null);typed(shrinking.controller);
 try{await shrinking.controller.search();await shrinking.controller.more();
  assert.match(shrinking.controller.getSnapshot().error,/The list changed while you were viewing it/);
 }finally{stopAgain();}
});

test('refresh needs an open booking, waits for nothing in flight, and never goes back to an older answer',async()=>{
 let revision=2,hold=null;
 const {controller}=lookup(async body=>{if(hold)await hold;return body.request_id?json(detail(body.request_id,{booking_revision:revision})):json(list([first]));});
 await assert.rejects(controller.refresh(),error=>error.code==='access_unavailable');
 const stop=controller.start(null);typed(controller);
 try{
  await controller.search();assert.equal(controller.getSnapshot().receipt.booking_revision,2);
  revision=1;await assert.rejects(controller.refresh(),error=>error.code==='receipt_changed');
  let state=controller.getSnapshot();assert.equal(state.stale,true);assert.equal(state.receipt.booking_revision,2);
  assert.match(state.error,/could not check your booking just now/);
  revision=2;const aborted=new AbortController();aborted.abort();
  await assert.rejects(controller.refresh({signal:aborted.signal}));
  let release;hold=new Promise(resolve=>release=resolve);const pending=controller.refresh();
  await assert.rejects(controller.refresh(),error=>error.code==='request_cancelled');
  release();hold=null;assert.equal((await pending).booking_revision,2);assert.equal(controller.getSnapshot().stale,false);
 }finally{stop();}
});

test('a refusal names what to do, and only the fields it is about',async()=>{
 const answers=[json({code:'please_wait'},429,{'retry-after':'42'}),json({code:'booking_not_found'},404),
  json({code:'invalid_request',fields:['phone','unknown_field']},422),json({code:'something_else'},503)];
 const {controller}=lookup((_body,count)=>answers[count-1]);const stop=controller.start(null);typed(controller);
 try{
  const seen=[];for(let i=0;i<answers.length;i++){await controller.search();const state=controller.getSnapshot();seen.push([state.error,state.fields]);}
  assert.deepEqual(seen,[['Please wait 42 seconds before trying again.',[]],
   ['We could not find a booking with these details. Check the saved name and phone number.',[]],
   ['Please check your full name and saved phone number.',['phone']],['We could not check your booking just now. Please try again.',[]]]);
  controller.edit('phone','12');await controller.search();
  assert.deepEqual(controller.getSnapshot().fields,['phone']);assert.equal(controller.getSnapshot().focusTarget,'phone');
  controller.edit('unknown','x');assert.equal(controller.getSnapshot().input.unknown,undefined);
 }finally{stop();}
});

test('leaving the page, a display change or switching the lookup away clears what was shown',async()=>{
 const {controller,display}=lookup(body=>body.request_id?json(detail(body.request_id)):json(list([first])));
 const window=new EventTarget(),stop=controller.start(window);assert.equal(controller.start(window),stop);typed(controller);
 await controller.search();assert.ok(controller.getSnapshot().receipt);
 display.change({foreground_revision:2});assert.equal(controller.getSnapshot().receipt,null);
 assert.equal(controller.getSnapshot().input.full_name,'Synthetic Visitor');
 window.dispatchEvent(Object.assign(new Event('pageshow'),{persisted:false}));assert.equal(controller.getSnapshot().input.full_name,'Synthetic Visitor');
 window.dispatchEvent(Object.assign(new Event('pageshow'),{persisted:true}));assert.equal(controller.getSnapshot().input.full_name,'');
 typed(controller);window.dispatchEvent(new Event('pagehide'));assert.equal(controller.getSnapshot().input.phone,'');
 typed(controller);controller.setActive(false);await controller.search();assert.equal(controller.getSnapshot().status,'idle');
 controller.setActive(true);await controller.search();assert.equal(controller.getSnapshot().status,'detail');
 stop();assert.equal(controller.getSnapshot().input.full_name,'');
 window.dispatchEvent(new Event('pagehide'));
});

test('the PDF step says why it stopped, and resets when the booking or the display changes',async()=>{
 const display=product(),receipt=facts(paid(first));let read=async()=>{throw Error('receipt_changed');},listeners=new Set();
 const controller={getSnapshot:()=>({receipt,stale:false}),subscribe:listener=>{listeners.add(listener);return()=>listeners.delete(listener);},refresh:()=>read()};
 const urls={createObjectURL:()=>'blob:lookup',revokeObjectURL(){}};
 const pdf=createBookingDetailsPDF({controller,product:display,brand:'Synthetic Clinic',loadPDF:async()=>{throw Error('pdf_font_unavailable');},urls});
 await pdf.pdf();assert.equal(pdf.getSnapshot().busy,false);assert.equal(pdf.getSnapshot().error,'');
 const stop=pdf.start();assert.equal(pdf.start(),stop);
 try{
  await pdf.pdf();assert.equal(pdf.getSnapshot().error,'Your appointment changed. Refresh its details before downloading again.');
  read=async()=>structuredClone(receipt);await pdf.pdf();
  assert.ok(['The PDF cannot display these details correctly. Please use the details on this page.',
   'We could not prepare the PDF. Refresh your booking and try again.'].includes(pdf.getSnapshot().error),pdf.getSnapshot().error);
  read=async()=>{throw Error('Synthetic lost reply');};await pdf.pdf();
  assert.equal(pdf.getSnapshot().error,'We could not prepare the PDF. Refresh your booking and try again.');
  assert.equal(pdf.canOpen(),false);
  display.change({enabled:false});assert.equal(pdf.getSnapshot().busy,false);await pdf.pdf();assert.equal(pdf.getSnapshot().busy,false);
 }finally{stop();}
});

test('the lookup fields draw a list, an empty answer and a refusal, and their controls reach the controller',async()=>{
 const refs=[];let index=0;
 const React={useRef:value=>{const slot=index++;refs[slot]??={current:value};return refs[slot];},useEffect:()=>{},
  useSyncExternalStore:(_s,get)=>get(),useId:()=>'id',Fragment:'fragment',
  createElement:(tag,props,...children)=>typeof tag==='function'?tag({...props,children}):({tag,props:props||{},children})};
 const display=product(),Fields=createBookingDetailsFields(React,{browser:{product:display},brand:{},loadPDF:async()=>{}});
 const find=(node,test)=>!node||typeof node!=='object'?null:test(node)?node:[...(node.children||[])].flat().reduce((found,child)=>found||find(child,test),null);
 const text=node=>JSON.stringify(node);
 const answers=[json(list([first,second],'page-2')),json(detail(first)),json(detail(first)),json(list([])),json({code:'booking_not_found'},404)];
 const saved=globalThis.fetch;let count=0;globalThis.fetch=async()=>answers[count++];
 try{
  const render=(props={active:true})=>{index=0;return Fields(props);};
  let tree=render({active:true,introduction:'Welcome back'});const controller=refs[0].current;controller.start(null);
  assert.ok(text(tree).includes('Welcome back'));assert.ok(!text(tree).includes('Enter your saved full name'));
  find(tree,node=>node.tag==='input'&&node.props.name==='full_name').props.onChange({target:{value:'Synthetic Visitor'}});
  find(render(),node=>node.tag==='select').props.onChange({target:{value:'international'}});
  tree=render();assert.equal(find(tree,node=>node.tag==='input'&&node.props.name==='phone').props.placeholder,'+country code and number');
  find(tree,node=>node.tag==='select').props.onChange({target:{value:'+91'}});
  find(render(),node=>node.tag==='input'&&node.props.name==='phone').props.onChange({target:{value:'9876543210'}});
  let prevented=0;find(render(),node=>node.tag==='form').props.onSubmit({preventDefault:()=>prevented++});
  await new Promise(resolve=>setTimeout(resolve,0));await new Promise(resolve=>setTimeout(resolve,0));
  tree=render();assert.equal(prevented,1);
  for(const value of ['Your bookings','Upcoming appointments appear first','Kavya Rao','Show more bookings'])assert.ok(text(tree).includes(value),value);
  assert.equal(find(tree,node=>node.tag==='ul').children.flat().length,2);
  find(tree,node=>node.tag==='button'&&text(node).includes('Kavya Rao')&&text(node).includes('2026')).props.onClick();
  await new Promise(resolve=>setTimeout(resolve,0));await new Promise(resolve=>setTimeout(resolve,0));
  tree=render();assert.ok(text(tree).includes('Your appointment details'));assert.ok(text(tree).includes('KR/26-27/0001'));
  assert.ok(!text(tree).includes('Download appointment PDF'));
  await find(tree,node=>node.tag==='button'&&text(node).includes('Refresh details')).props.onClick();
  find(render(),node=>node.tag==='button'&&text(node).includes('Back to my bookings')).props.onClick();
  assert.ok(text(render()).includes('Your bookings'));
  const linkClick={preventDefault(){this.prevented=true;}};
  await controller.search();tree=render();assert.ok(text(tree).includes('No bookings found'));
  assert.ok(text(tree).includes('Check the name and phone number entered when booking, then search again.'));
  await controller.search();tree=render();assert.ok(text(tree).includes('We could not find a booking with these details.'));
  tree=render({active:false});assert.equal(tree.props.hidden,true);assert.ok(!linkClick.prevented);
 }finally{globalThis.fetch=saved;}
});

test('the PDF ready line goes with its links after five seconds, and the same button makes it again (F12)',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const ready='Your PDF is ready. Use Download PDF or Open PDF.',display=product(),listeners=new Set(),made=[],revoked=[];
 let receipt={...fixtureReceipt(first),appointment_state:'confirmed',payment_state:'captured',captured_paise:210000,booking_revision:1,
  meeting_mode:'google_meet',meeting_state:'ready',meet_url:'https://meet.google.com/abc-defg-hij'};
 const controller={getSnapshot:()=>({receipt,stale:false}),subscribe:listener=>{listeners.add(listener);return()=>listeners.delete(listener);},
  refresh:async()=>structuredClone(receipt)};
 const font={getCharacterSet:()=>Array.from({length:128},(_,i)=>i).concat(8377),widthOfTextAtSize:(s,n)=>s.length*n*.5};
 const PDFDocument={create:async()=>({registerFontkit(){},embedFont:async()=>font,addPage:()=>({drawText(){},node:{set(){}}}),
  context:{register:x=>x,obj:x=>x},save:async()=>new Uint8Array([37,80,68,70])})};
 const urls={createObjectURL:()=>{made.push('blob:lookup-'+made.length);return made.at(-1);},revokeObjectURL:url=>revoked.push(url)};
 const pdf=createBookingDetailsPDF({controller,product:display,brand:'Synthetic Clinic',urls,
  loadPDF:async()=>({PDFDocument,PDFName:{of:x=>x},PDFString:{of:x=>x},fontkit:{},fontBytes:new Uint8Array([1])})});
 const stop=pdf.start(),s=()=>pdf.getSnapshot();
 try{
  await pdf.pdf();assert.equal(s().error,'');assert.equal(s().message,ready);assert.equal(pdf.canOpen(),true);
  t.mock.timers.tick(4999);assert.equal(s().pdfURL,'blob:lookup-0');assert.equal(s().message,ready);
  t.mock.timers.tick(1);assert.deepEqual([s().pdfURL,s().filename,s().message,s().error,s().busy],[null,null,'','',false]);
  assert.deepEqual(revoked,['blob:lookup-0']);assert.equal(pdf.canOpen(),false);
  await pdf.pdf();assert.equal(s().pdfURL,'blob:lookup-1');assert.equal(s().message,ready);
  receipt={...receipt,booking_revision:2};for(const listener of listeners)listener();
  assert.deepEqual([s().pdfURL,s().message],[null,'']);assert.deepEqual(revoked,['blob:lookup-0','blob:lookup-1']);
 }finally{stop();}
});
