// Actual contact pages, synthetic mail outcomes, booking OFF throughout. Drives the neutral proof website (chunk 07
// section 5.2) in its two enquiry settings: `field` (a question is required, the mobile number is optional, a booking
// number may be named, one code field) and `digits` (a blank question is sent as the website's default words, the mobile
// number is required, the code goes into six boxes in a dialog, with the contact lines and the help beside the form).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {displayProof} from '../tools/checks/website-display.mjs';
import {proofWebsite,chrome,words} from './proof-website-fixture.mjs';
const website=proofWebsite(),w=words.enquiry;
test('actual enquiry form preserves one request through uncertain save, wrong code, expiry and resend',{skip:!website && 'The run names no built proof website'},async()=>{
 const {root,site,settings}=website,digits=settings.enquiry.style==='digits';
 const browser=await chrome(site),proof=await displayProof(root,site,{enabled:false}),context=await browser.newContext({reducedMotion:'reduce'});
 const page=await context.newPage();page.setDefaultTimeout(10000);
 let startFailure=true,wrongCode=true,phase='awaiting_verification',generation=1,delivery='failed',id=null,secret=null;
 const calls=[],errors=[];page.on('pageerror',error=>errors.push(error.message));
 const reply=()=>({code:'ok',request_id:id,state:phase,generation,sends_remaining:3-generation,verification_delivery:delivery,
  server_now:new Date().toISOString(),code_expires_at:new Date(Date.now()+(phase==='expired'?-1000:600000)).toISOString(),resend_after:new Date(Date.now()-1000).toISOString()});
 await context.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());if(url.origin!==proof.origin)return route.abort();
  if(!url.pathname.startsWith('/api/')||url.pathname==='/api/service-state')return route.continue();
  const send=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
  if(url.pathname==='/api/contact/policy')return send({version:1,receipt_key_id:'current'});
  assert.ok(url.pathname.startsWith('/api/contact/'),'Enquiries must not use a booking or payment endpoint');
  const action=url.pathname.split('/').at(-1),body=request.postDataJSON();calls.push({action,body,secret:request.headers()['x-enquiry-receipt']});
  id??=body.request_id;secret??=request.headers()['x-enquiry-receipt'];assert.equal(body.request_id,id);assert.equal(request.headers()['x-enquiry-receipt'],secret);
  if(action==='start'&&startFailure)return send({code:'temporarily_unavailable'},503);
  if(action==='resend'){generation++;phase='awaiting_verification';delivery='delivered';}
  if(action==='verify'){
   assert.equal(body.generation,generation);
   if(wrongCode)return send({code:'invalid_code'},400);
   phase='received';
  }
  return send(reply());
 });
 try{
  await page.goto(proof.origin+'/contact');await page.locator('#contact-name,#name').first().waitFor();
  if(!digits){
   const form=page.locator('[data-contact-form]'),submit=form.locator('button[type=submit]'),code=form.locator('#contact-code');
   await submit.click();
   for(const text of [w.errors.name,w.errors.email,w.errors.message])await form.getByText(text,{exact:true}).waitFor();
   assert.equal(calls.length,0);assert.equal(await form.locator('#contact-phone').getAttribute('required'),null);
   await form.locator('#contact-email').fill('wrong');await form.locator('#contact-phone').fill('abc');await submit.click();
   await form.getByText(w.errors.phone,{exact:true}).waitFor();assert.equal(calls.length,0);
   // A named booking number goes in front of the question, and the whole must still fit the engine's 4,000 characters.
   await form.locator('#contact-topic').selectOption(w.topics[1]);await form.locator('#contact-reference').fill('synthetic-ref');
   await form.locator('#contact-message').fill('q'.repeat(4000));await form.locator('#contact-name').fill('  ');await submit.click();
   await form.getByText(w.errors.tooLong,{exact:true}).waitFor();await form.getByText(w.errors.name,{exact:true}).waitFor();
   await form.locator('#contact-message').fill('    ');
   await form.getByText(w.errors.message,{exact:true}).waitFor();assert.equal(calls.length,0);
   await form.locator('#contact-name').fill('Synthetic Customer');await form.locator('#contact-email').fill('customer@example.com');
   await form.locator('#contact-phone').fill('+919876543210');await form.locator('#contact-message').fill('A synthetic question for the practice.');
   await submit.click();const retry=form.locator('[data-contact-retry]');await retry.waitFor({state:'visible'});
   assert.equal(await code.isVisible(),false,'A failed save is not a delivered code');
   startFailure=false;await retry.click();await code.waitFor({state:'visible'});
   const starts=calls.filter(call=>call.action==='start');assert.equal(starts.length,2);assert.deepEqual(starts[0],starts[1],'Retry preserves the exact enquiry and owned access');
   assert.equal(starts[0].body.phone,'+919876543210');assert.equal(starts[0].body.subject,w.subject);
   assert.equal(starts[0].body.message,w.referencePrefix+'synthetic-ref\n\nA synthetic question for the practice.');
   await code.fill('123456');await form.locator('[data-contact-verify]').click();
   await form.locator('[data-contact-error-summary]').filter({hasText:/\S/}).waitFor({state:'visible'});
   assert.notEqual(await form.locator('[data-contact-status]').innerText(),w.received);
   phase='expired';await form.locator('[data-contact-check]').click();
   await form.locator('[data-contact-status]').filter({hasText:w.expired}).waitFor();
   assert.equal(await form.locator('[data-contact-verify]').isDisabled(),true);assert.equal(await code.count(),0,'An expired code cannot be typed');
   await form.locator('[data-contact-resend]').click();await page.waitForFunction(()=>!document.querySelector('[data-contact-verify]').disabled);
   assert.equal(generation,2);assert.equal(await code.inputValue(),'');
   wrongCode=false;await code.fill('123456');await form.locator('[data-contact-verify]').click();
   await form.locator('[data-contact-status]').filter({hasText:new RegExp('^'+w.received.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'$')}).waitFor();
   assert.equal(calls.filter(call=>call.action==='start').length,2);assert.equal(calls.filter(call=>call.action==='resend').length,1);
   await form.locator('[data-contact-restart]').click();
   await page.waitForFunction(()=>document.querySelector('#contact-name')?.value==='');
   assert.equal(await form.locator('#contact-name').inputValue(),'');assert.deepEqual(errors,[]);return;
  }
  const offlineHelp=page.getByRole('button',{name:words.help.button,exact:true});
  await offlineHelp.click();
  await page.getByText(words.help.text,{exact:true}).waitFor();
  await offlineHelp.click();
  await page.getByText(words.help.text,{exact:true}).waitFor({state:'hidden'});
  await page.getByRole('button',{name:w.send,exact:true}).click();
  for(const text of [w.errors.name,w.errors.email,w.errors.phoneRequired])await page.getByText(text,{exact:true}).waitFor();
  await page.locator('#email').fill('wrong');await page.locator('#phone').fill('abc');
  await page.getByText(w.errors.email,{exact:true}).waitFor();
  await page.getByText(w.errors.phone,{exact:true}).waitFor();
  assert.equal(calls.length,0,'Invalid local fields must not create an enquiry');
  // Isolated clipboard double: this never changes the owner's system clipboard.
  await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{window.__copiedPublicContact=value;}}}));
  const copies=await page.getByRole('button',{name:/^Copy /}).all();assert.equal(copies.length,words.contactLines.length);
  for(const [index,button] of copies.entries()){
   await button.click();await page.waitForFunction(value=>window.__copiedPublicContact===value,words.contactLines[index].value);
  }
  await page.locator('#name').fill('Synthetic Customer');await page.locator('#email').fill('customer@example.com');
  // A local Indian number is normalised, and a blank question is sent as the website's own default words.
  await page.locator('#phone').fill('98765 43210');await page.locator('#message').fill('');
  await page.getByRole('button',{name:w.send,exact:true}).click();
  await page.getByRole('button',{name:w.retry,exact:true}).waitFor();
  assert.equal(await page.locator('input[aria-label="'+w.digit+'1"]').count(),0,'A failed save is not a delivered code');
  startFailure=false;await page.getByRole('button',{name:w.retry,exact:true}).click();
  const first=page.getByLabel(w.digit+'1',{exact:true}),dialog=page.getByRole('dialog',{name:w.dialogTitle});
  await first.waitFor();
  const starts=calls.filter(call=>call.action==='start');assert.equal(starts.length,2);assert.deepEqual(starts[0],starts[1],'Retry preserves the exact enquiry and owned access');
  assert.equal(starts[0].body.phone,'+919876543210');
  assert.equal(starts[0].body.message,w.defaultMessage);
  await first.fill('x');assert.equal(await first.inputValue(),'');
  await page.getByLabel(w.digit+'2',{exact:true}).focus();await page.keyboard.press('Backspace');
  assert.equal(await first.evaluate(node=>document.activeElement===node),true);
  await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});
  await page.getByRole('button',{name:w.continue,exact:true}).click();
  const focusable=dialog.locator('button:not(:disabled), input:not(:disabled)');
  await focusable.first().focus();await page.keyboard.press('Shift+Tab');assert.equal(await focusable.last().evaluate(node=>document.activeElement===node),true);
  await page.keyboard.press('Tab');assert.equal(await focusable.first().evaluate(node=>document.activeElement===node),true);
  await first.evaluate(node=>{
   const clipboardData=new DataTransfer();clipboardData.setData('text','123456');node.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,clipboardData}));
  });
  assert.equal(await page.getByLabel(w.digit+'6',{exact:true}).inputValue(),'6');
  const fillCode=async()=>{for(let i=1;i<=6;i++)await page.getByLabel(w.digit+i,{exact:true}).fill(String(i));};
  const verify=()=>page.getByRole('button',{name:w.verify,exact:true});
  await fillCode();await verify().click();
  await dialog.locator('[role=alert]').filter({hasText:/\S/}).first().waitFor();
  assert.equal(await page.getByRole('heading',{name:w.receivedTitle,exact:true}).count(),0);
  phase='expired';await page.getByRole('button',{name:w.check,exact:true}).click();
  await page.getByText(w.expired,{exact:true}).waitFor();
  assert.equal(await verify().isDisabled(),true);
  await page.getByRole('button',{name:w.resend,exact:true}).click();await first.waitFor();
  await page.waitForFunction(label=>{const input=document.querySelector('input[aria-label="'+label+'"]');return input&&!input.disabled;},w.digit+'1');
  assert.equal(generation,2);assert.equal(await first.inputValue(),'');
  wrongCode=false;await fillCode();await verify().click();
  await page.getByRole('heading',{name:w.receivedTitle,exact:true}).waitFor();await dialog.waitFor({state:'hidden'});
  assert.equal(calls.filter(call=>call.action==='start').length,2);assert.equal(calls.filter(call=>call.action==='resend').length,1);
  assert.deepEqual(errors,[]);
  await page.getByRole('button',{name:w.another,exact:true}).click();await page.locator('#name').waitFor();assert.equal(await page.locator('#name').inputValue(),'');
 }finally{await context.close();await browser.close();await proof.close();}
});
