// The neutral proof website's own format 3 pages in Chrome (chunk 07 section 5.2, the new coverage): the visitor's choice
// of paying online or at the visit when her provider offers both (RD-88), Hinglish (`hi-Latn`, RD-95), and "My booking"
// by a one-time code and by the private link read from after `#` (RD-92). What the pages show is asserted in the
// package's own words (messages.mjs, receipt-fields.mjs) and the read's own names, never in a client's words. Every
// answer is the engine's format 3 shape, built from the website's own settings; nothing leaves the loopback fixture.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {displayProof} from '../tools/checks/website-display.mjs';
import {messageFor} from '../browser/booking/messages.mjs';
import {proofWebsite,chrome,words,freshPolicy,choicePolicy,rangeAnswer,projectServices,bookedReceipt,directReceipt} from './proof-website-fixture.mjs';
const website=proofWebsite(),skip=!website && 'The run names no built proof website';
const both=website?.business.providers.some(owner=>owner.payment.online && owner.payment.direct);
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const later=minutes=>new Date(Date.now()+minutes*60000).toISOString();
const fact=(page,label)=>page.locator('.abs-receipt-facts dt').filter({hasText:new RegExp('^'+label+'$')}).locator('xpath=following-sibling::dd[1]');

async function session(run,{enabled=true}={}){
 const {root,site}=website,browser=await chrome(site),proof=await displayProof(root,site,{enabled});
 const context=await browser.newContext({viewport:{width:1280,height:900},reducedMotion:'reduce'}),page=await context.newPage();
 page.setDefaultTimeout(10000);const errors=[],calls=[],urls=[];
 page.on('pageerror',error=>errors.push(error.message));page.on('request',request=>urls.push(request.url()));
 try{await run({proof,context,page,calls,errors,urls});assert.deepEqual(errors,[]);}
 finally{await context.close();await browser.close();await proof.close();}
}
const json=(route,value,status=200)=>route.fulfill({status,contentType:'application/json',headers:{'cache-control':'no-store'},body:JSON.stringify(value)});
const engine=(proof,calls,answer)=>async route=>{
 const request=route.request(),url=new URL(request.url());if(url.origin!==proof.origin)return route.abort();
 if(!url.pathname.startsWith('/api/') || url.pathname==='/api/service-state')return route.continue();
 const body=request.postData()?request.postDataJSON():null;calls.push({path:url.pathname,body,headers:request.headers()});
 const reply=await answer(url,body);if(!reply)return json(route,{code:'unexpected_fixture_request'},500);
 return json(route,reply.body ?? reply,reply.status ?? 200);
};

test('a provider offering both routes lets the visitor choose; online pays through the payment window, in English',{skip:skip || (!both && 'This setting offers one route per provider (the one-route test covers it)')},()=>session(async({proof,context,page,calls})=>{
 const policy=choicePolicy(website.business),service=projectServices(policy)[0];let booked=null;
 await context.addInitScript(()=>{window.__payment={opened:0};window.Razorpay=function(options){this.open=()=>{window.__payment.opened++;window.__payment.options=options;};this.close=()=>{};};});
 await context.route('**/*',engine(proof,calls,(url,body)=>{
  if(url.pathname==='/api/booking-policy')return policy;
  if(url.pathname==='/api/availability')return rangeAnswer(policy,url);
  if(url.pathname==='/api/checkout-context')return {ready:true};
  if(url.pathname==='/api/checkout'){
   booked=bookedReceipt(body.request_id,service,body.starts_at,{order_state:'ready',next_actions:['resume_payment','check_status']});
   return {receipt:booked,checkout:{key_id:'rzp_test_A1',order_id:'order_A1',amount_paise:booked.amount_paise,currency:'INR',mode:'test'}};
  }
  if(url.pathname==='/api/checkout/status')return {...booked,appointment_state:'confirmed',payment_state:'captured',captured_paise:booked.amount_paise,
   amount_due_paise:0,paid_at:new Date().toISOString(),payment_reference:'pay_A1',receipt_number:'KR/26-27/0001',customer_message_code:'confirmed',next_actions:['check_status']};
 }));
 await page.goto(proof.origin+'/booking/choose');
 const choice=page.getByRole('group',{name:messageFor({code:'payment_choice_required'}),exact:true});await choice.waitFor();
 assert.equal(await choice.locator('input[name=route]').count(),2);
 assert.equal(await choice.locator('input[value=online]').isChecked(),true,'Her default route is chosen first');
 for(const item of projectServices(policy))await page.getByText(item.names.en,{exact:true}).waitFor();
 await page.locator('.proof-days button').first().click();await page.locator('.proof-panel-times button').first().click();
 await page.locator('#panel-full_name').fill('Synthetic Visitor');await page.locator('#panel-phone').fill('+919876543210');
 await page.locator('#panel-email').fill('visitor@example.com');
 assert.equal(await page.locator('.proof-phone-code').count(),0,'Paying online asks no phone code');
 await page.getByRole('button',{name:words.panel.en.pay,exact:true}).click();await page.waitForFunction(()=>window.__payment.opened===1);
 const checkout=calls.find(call=>call.path==='/api/checkout').body;
 assert.equal(checkout.payment,'online');assert.equal(checkout.promise,service.promises.online);assert.equal(checkout.language,'en');
 assert.equal(checkout.service_id,service.id);assert.equal(checkout.normalization_version,3);assert.equal('phone_grant' in checkout,false);
 assert.ok(calls.findIndex(call=>call.path==='/api/checkout-context')<calls.findIndex(call=>call.path==='/api/checkout'));
 await page.evaluate(()=>window.__payment.options.handler({razorpay_order_id:'order_A1',razorpay_payment_id:'pay_A1',razorpay_signature:'a'.repeat(64)}));
 await page.getByRole('heading',{name:words.panel.en.booked,exact:true}).waitFor();
 assert.equal(await fact(page,'Payment').innerText(),'Online');assert.equal(await fact(page,'Receipt number').innerText(),'KR/26-27/0001');
 assert.equal(await fact(page,'Booking number').innerText(),booked.booking_number);
 assert.equal(await page.evaluate(()=>localStorage.length),0,'A confirmed booking leaves no in-flight credential behind');
}));

test('in Hinglish the visitor pays at the visit after the phone code; the read\'s Hinglish names and language are used',{skip:skip || (!both && 'This setting offers one route per provider (the one-route test covers it)')},()=>session(async({proof,context,page,calls})=>{
 const policy=choicePolicy(website.business),service=projectServices(policy)[0],challenge=randomUUID(),grant='f'.repeat(64);
 assert.ok(policy.read.site.languages.includes('hi-Latn'),'The setting offers Hinglish');
 await context.route('**/*',engine(proof,calls,(url,body)=>{
  if(url.pathname==='/api/booking-policy')return policy;
  if(url.pathname==='/api/availability')return rangeAnswer(policy,url);
  if(url.pathname==='/api/checkout-context')return {ready:true};
  if(url.pathname==='/api/phone-code/start')return {code:'code_sent',challenge,expires_at:later(10),resend_at:later(1),sends_left:2,tries_left:5};
  if(url.pathname==='/api/phone-code/check')return body.code==='654321'?{code:'verified',grant,expires_at:later(10)}:{status:422,body:{code:'code_wrong',tries_left:4}};
  if(url.pathname==='/api/checkout')return {receipt:directReceipt(body.request_id,service,body.starts_at),checkout:null};
 }));
 await page.goto(proof.origin+'/booking/choose');
 await page.getByRole('radio',{name:words.panel.languages['hi-Latn'],exact:true}).check();
 const hl=words.panel['hi-Latn'];await page.getByRole('heading',{name:hl.title,exact:true}).waitFor();
 for(const item of projectServices(policy))await page.getByText(item.names['hi-Latn'],{exact:true}).waitFor();
 await page.locator('input[name=route][value=direct]').check();
 await page.getByText(service.provider.direct_note['hi-Latn'],{exact:true}).waitFor();
 await page.locator('.proof-days button').first().click();await page.locator('.proof-panel-times button').first().click();
 await page.locator('#panel-full_name').fill('Synthetic Visitor');await page.locator('#panel-phone').fill('+919876543210');
 const book=page.getByRole('button',{name:hl.book,exact:true});
 assert.equal(await book.isDisabled(),true,'Paying at the visit waits for the phone code');
 await page.getByRole('button',{name:hl.sendCode,exact:true}).click();await page.locator('#panel-code').waitFor();
 const start=calls.find(call=>call.path==='/api/phone-code/start').body;
 assert.equal(start.language,'hi-Latn');assert.equal(start.phone,'+919876543210');assert.match(start.operation_id,UUID);assert.equal('turnstile_token' in start,false);
 await page.locator('#panel-code').fill('123456');await page.getByRole('button',{name:hl.checkCode,exact:true}).click();
 await page.locator('[role=alert]').filter({hasText:/\S/}).waitFor();assert.equal(await book.isDisabled(),true);
 await page.locator('#panel-code').fill('654321');await page.getByRole('button',{name:hl.checkCode,exact:true}).click();
 await page.waitForFunction(label=>[...document.querySelectorAll('button')].some(node=>node.textContent===label && !node.disabled),hl.book);
 await book.click();await page.getByRole('heading',{name:hl.booked,exact:true}).waitFor();
 const checkout=calls.find(call=>call.path==='/api/checkout').body;
 assert.equal(checkout.payment,'direct');assert.equal(checkout.promise,service.promises.direct);assert.equal(checkout.language,'hi-Latn');
 assert.equal(checkout.phone_grant,grant);
 assert.equal(await fact(page,'Payment').innerText(),'Pay at the consultation');
 assert.equal(await fact(page,'Payment recorded').count(),0,'Nothing is paid online for a visit payment');
 assert.equal(calls.filter(call=>call.path==='/api/checkout').length,1);
 assert.equal(await page.evaluate(()=>localStorage.length),0,'A direct booking is settled at once');
}));

test('a provider offering one route adds no payment step to the panel',{skip},()=>session(async({proof,context,page,calls})=>{
 const policy=freshPolicy(website.business);
 await context.route('**/*',engine(proof,calls,url=>{
  if(url.pathname==='/api/booking-policy')return policy;
  if(url.pathname==='/api/availability')return rangeAnswer(policy,url);
 }));
 await page.goto(proof.origin+'/booking/choose');
 for(const item of projectServices(policy))await page.getByText(item.names.en,{exact:true}).waitFor();
 await page.locator('.proof-days button').first().waitFor();
 assert.equal(await page.locator('input[name=route]').count(),0);
 assert.equal(await page.getByText(messageFor({code:'payment_choice_required'}),{exact:true}).count(),0);
 assert.ok(calls.every(call=>['/api/booking-policy','/api/availability'].includes(call.path)),'Reading the panel books nothing');
}));

test('"My booking" by a one-time code lists her bookings and opens one, in the package\'s words',{skip},()=>session(async({proof,context,page,calls})=>{
 const policy=freshPolicy(website.business),service=projectServices(policy)[0],challenge=randomUUID(),grant='9'.repeat(64);
 const id=randomUUID(),starts=new Date(Date.now()+86400000).toISOString().slice(0,10)+'T06:00:00.000Z';
 const booking=bookedReceipt(id,service,starts,{appointment_state:'confirmed',payment_state:'captured',captured_paise:service.pricing.amount_paise,
  amount_due_paise:0,paid_at:new Date().toISOString(),payment_reference:'pay_B1',receipt_number:'KR/26-27/0002',booking_number:'40000017'});
 const row=Object.fromEntries(['request_id','booking_revision','service_name','starts_at','ends_at','timezone','appointment_state','facts_version',
  'resource_id','resource_name','display_duration','booking_number','service_id'].map(key=>[key,booking[key]]));
 let available=false;
 await context.route('**/*',engine(proof,calls,(url,body)=>{
  if(url.pathname==='/api/booking/lookup/start')return available?{code:'code_sent',challenge,channel:'sms',expires_at:later(10),resend_at:later(1),sends_left:2,tries_left:5}:
   {status:503,body:{code:'lookup_unavailable'}};
  if(url.pathname==='/api/booking/lookup/check'){assert.equal(body.challenge,challenge);return {code:'verified',grant,expires_at:later(15)};}
  if(url.pathname==='/api/booking/lookup/list'){
   assert.equal(body.grant,grant);
   return body.request_id?{version:1,kind:'detail',receipt:booking,capabilities:{refresh:true,download_pdf:false}}:
    {version:1,kind:'list',server_now:new Date().toISOString(),items:[row],next_cursor:null};
  }
 }));
 await page.goto(proof.origin+'/booking/mine');
 await page.getByText(messageFor({code:'lookup_by_code'}),{exact:true}).waitFor();
 await page.locator('#mine-phone').fill('+919876543210');
 await page.getByRole('button',{name:words.mine.send,exact:true}).click();
 await page.getByRole('alert').filter({hasText:messageFor({code:'lookup_unavailable'})}).waitFor();
 available=true;await page.getByRole('button',{name:words.mine.send,exact:true}).click();
 await page.getByText(words.mine.sent.sms,{exact:true}).waitFor();
 const starts_=calls.filter(call=>call.path==='/api/booking/lookup/start');
 assert.equal(starts_.length,2);assert.equal(starts_[1].body.phone,'+919876543210');assert.equal(starts_[1].body.language,'en');
 assert.notEqual(starts_[0].body.operation_id,starts_[1].body.operation_id,'A definite refusal ends the operation');
 await page.locator('#mine-code').fill('246810');await page.getByRole('button',{name:words.mine.check,exact:true}).click();
 await page.getByRole('heading',{name:words.mine.list,exact:true}).waitFor();
 const item=page.locator('.proof-mine-list button').filter({hasText:booking.booking_number});
 assert.match(await item.innerText(),new RegExp(service.names.en));
 await item.click();await fact(page,'Booking number').waitFor();
 assert.equal(await fact(page,'Booking number').innerText(),booking.booking_number);
 assert.equal(await fact(page,'Receipt number').innerText(),'KR/26-27/0002');
 assert.ok(calls.every(call=>/^\/api\/booking\/lookup\/(start|check|list)$/.test(call.path)),'The code lookup reads only its own paths');
 assert.equal(calls.filter(call=>call.path==='/api/booking/lookup/list').at(-1).body.request_id,id);
}));

test('"My booking" by the private link reads the token from after "#", clears it from the address bar and opens the booking',{skip},()=>session(async({proof,context,page,calls,urls})=>{
 const policy=freshPolicy(website.business),service=projectServices(policy)[0],id=randomUUID();
 const token='l1.current.'+'A'.repeat(22)+'.'+'b'.repeat(64),refused='l1.current.'+'B'.repeat(22)+'.'+'c'.repeat(64);
 const booking=bookedReceipt(id,service,new Date(Date.now()+172800000).toISOString().slice(0,10)+'T06:00:00.000Z',{appointment_state:'confirmed',
  payment_state:'captured',captured_paise:service.pricing.amount_paise,amount_due_paise:0,paid_at:new Date().toISOString(),payment_reference:'pay_C1',
  receipt_number:'KR/26-27/0003',booking_number:'40000023'});
 await context.route('**/*',engine(proof,calls,(url,body)=>{
  if(url.pathname==='/api/booking/link')return body.token===token?{version:1,kind:'detail',receipt:booking,capabilities:{refresh:true,download_pdf:false}}:
   {status:404,body:{code:'link_unavailable'}};
 }));
 await page.goto(proof.origin+'/booking/mine#k='+token);
 await fact(page,'Booking number').waitFor();
 assert.equal(await fact(page,'Booking number').innerText(),booking.booking_number);
 assert.equal(new URL(page.url()).hash,'','The token is taken off the address bar');
 assert.equal(await page.evaluate(()=>window.location.href.includes('#')),false);
 assert.deepEqual(calls.map(call=>[call.path,call.body]),[['/api/booking/link',{token}]]);
 assert.ok(urls.every(address=>!address.includes(token)),'The token never travels in an address');
 // A link the engine no longer honours, and one that is not a link at all, end in the package's own words.
 for(const [hash,requests] of [['#k='+refused,1],['#k=not-a-link',0]]){
  const before=calls.length;await page.goto('about:blank');await page.goto(proof.origin+'/booking/mine'+hash);
  await page.getByRole('alert').filter({hasText:messageFor({code:'link_unavailable'})}).waitFor();
  assert.equal(calls.length-before,requests);assert.equal(new URL(page.url()).hash,'');
  await page.getByText(messageFor({code:'lookup_by_code'}),{exact:true}).waitFor();
 }
}));
