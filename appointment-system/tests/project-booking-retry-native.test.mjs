// Real website controls must recover read failures without creating a payable request. The engine answers in settings
// format 3 (the only format since 073; build map section 15, VB-3): the website's own format 3 settings, as the policy.
// Drives the neutral proof website (chunk 07 section 5.2) in the layout BOOKING_PROOF_LAYOUT names: `single-form` or
// `stepped`; a website with several providers offers the choice of who you see in either layout.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {displayProof} from '../tools/checks/website-display.mjs';
import {proofWebsite,chrome,words,freshPolicy,freshDay,aheadClock,projectServices} from './proof-website-fixture.mjs';
const website=proofWebsite(),w=words.booking;
test('actual booking form retries failed policy and schedule reads without starting checkout',{skip:!website && 'The run names no built proof website'},async()=>{
 const {root,site,layout,business,several}=website,stepped=layout==='stepped';
 const browser=await chrome(site),proof=await displayProof(root,site,{enabled:true});
 const context=await browser.newContext({viewport:{width:1280,height:900},reducedMotion:'reduce'});
 const page=await context.newPage();page.setDefaultTimeout(10000);
 // The page's clock is a minute into tomorrow, so the first day it offers always has its time ahead.
 const now=aheadClock(business.timezone),offered=freshPolicy(business,now),services=projectServices(offered);
 let policyFailure=true,schedule='failed';const calls=[],errors=[];
 page.on('pageerror',error=>errors.push(error.message));
 await context.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin!==proof.origin)return route.abort();
  if(!url.pathname.startsWith('/api/')||url.pathname==='/api/service-state')return route.continue();
  calls.push(url.pathname);const send=(body,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  if(url.pathname==='/api/booking-policy')return policyFailure?send({code:'temporarily_unavailable'},503):send(offered);
  if(url.pathname==='/api/availability'){
   if(schedule==='failed')return send({code:'temporarily_unavailable'},503);
   return send(freshDay(offered,url,now,schedule==='empty'?[]:undefined));
  }
  return send({code:'unexpected_fixture_request'},500);
 });
 try{
  await page.goto(proof.origin+'/booking');
  await page.locator('[role=alert]').filter({hasText:/\S/}).first().waitFor();
  assert.equal(await page.locator('main').getAttribute('data-layout'),layout);
  const submit=page.locator('button[type=submit]'),slots=page.locator(stepped?'button[data-booking-time]':'.slot-choices input[name=time]');
  assert.equal(await submit.isDisabled(),true);
  policyFailure=false;
  await page.getByRole('button',{name:w.reloadPolicy,exact:true}).click();
  const retry=page.getByRole('button',{name:w.retryTimes,exact:true});
  await retry.waitFor();
  assert.equal(await slots.count(),0);
  assert.equal(await submit.isDisabled(),true);
  schedule='empty';await retry.click();
  await page.getByText(w.noTimes,{exact:true}).waitFor();
  assert.equal(await submit.isDisabled(),true);
  // A fresh page visit checks the same saved business rules; no fake receipt is introduced.
  schedule='ready';await page.reload();
  const slot=slots.first();await slot.waitFor();
  // Every service (with several providers: each person's own) can be chosen, and the free times follow it.
  for(const service of services){
   const choice=page.locator((several?'.provider-choices':'.service-choices')+' input[type=radio][value="'+service.id+'"]');
   if(several || stepped){await choice.check();assert.equal(await choice.isChecked(),true);}
   else await page.locator('#service').selectOption(service.id);
   await slot.waitFor();
   if(stepped)assert.equal(await page.locator('.selected-service').innerText(),service.names.en);
   else if(!several)assert.equal(await page.locator('#service').inputValue(),service.id);
  }
  if(await slot.evaluate(node=>node.tagName==='INPUT'))await slot.check();else await slot.click();
  if(stepped){
   await page.getByRole('button',{name:w.toDetails,exact:true}).click();
   await page.getByRole('button',{name:w.toReview,exact:true}).click();
   assert.equal(await page.locator('#full_name').evaluate(node=>node.validity.valueMissing),true);
   assert.equal(await page.locator('#full_name').evaluate(node=>document.activeElement===node),true,'Review waits for the details');
  }
  await page.locator('#full_name').fill('Synthetic Customer');
  await page.locator('#email').fill('customer@example.com');await page.locator('#phone').fill('+919876543210');
  await page.locator('#notes').fill('A synthetic appointment question.');
  if(stepped){
   await page.getByLabel(w.country,{exact:true}).selectOption('other');
   assert.equal(await page.locator('#phone').evaluate(node=>node.checkValidity()),true);
   await page.getByRole('button',{name:w.toReview,exact:true}).click();
   assert.equal(await page.locator('#review-title').evaluate(node=>document.activeElement===node),true);
   for(const button of await page.getByRole('button',{name:w.edit,exact:true}).all())await button.click();
   assert.equal(await page.locator('#full_name').inputValue(),'Synthetic Customer');
   assert.equal(await page.locator('#notes').inputValue(),'A synthetic appointment question.');
   for(const button of await page.locator('.journey-nav button').all())await button.click();
   await page.getByRole('button',{name:w.backDate,exact:true}).click();
   await page.getByRole('button',{name:w.backService,exact:true}).click();
   await page.getByRole('button',{name:w.toDate,exact:true}).click();
  }
  assert.equal(await submit.isDisabled(),true,'An unchecked acknowledgement must prevent submission');
  await page.locator('input[type=checkbox]').check();
  assert.equal(await submit.isDisabled(),false);
  await page.locator('input[type=checkbox]').uncheck();
  assert.equal(await submit.isDisabled(),true);
  assert.ok(calls.filter(path=>path==='/api/booking-policy').length>=3);
  assert.ok(calls.every(path=>['/api/booking-policy','/api/availability'].includes(path)),'Read retry must never create a context, order, verification send or payment');
  assert.deepEqual(errors,[]);
 }finally{await context.close();await browser.close();await proof.close();}
});
