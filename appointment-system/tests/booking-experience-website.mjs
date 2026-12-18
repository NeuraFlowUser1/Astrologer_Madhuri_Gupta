/** Actual built pages, local signed OFF boundary and synthetic API/provider contracts. The engine answers in settings
 * format 3 (the only format since 073; build map section 15, VB-3): the website's own format 3 settings, as the policy.
 * Drives the neutral proof website (chunk 07 section 5.2) in the layout BOOKING_PROOF_LAYOUT names (`single-form`: the
 * birth details with the year jump; `stepped`: the service choice, Enter to the next step and the sticky step strip). */
import assert from 'node:assert/strict';
import {readFileSync,writeFileSync,mkdirSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {randomUUID} from 'node:crypto';
import {tmpdir} from 'node:os';
import {displayProof} from '../tools/checks/website-display.mjs';
import {localDate} from '../browser/display-formatting.mjs';
import {receipt} from './booking-browser-format-3-fixture.mjs';
import {projectServices,projectDay} from './booking-project-format-3.mjs';
import {proofWebsite,words,freshPolicy} from './proof-website-fixture.mjs';

const website=proofWebsite();
if(!website)throw Error('Explicit local project and built website required.');
const {root:project,site,layout}=website,single=layout==='single-form',w=words.booking;
const {chromium}=await import(pathToFileURL(resolve(process.env.BOOKING_BROWSER_NODE_MODULES||resolve(site,'node_modules'),'playwright-core/index.mjs')).href);
const headed=process.env.BOOKING_EXPERIENCE_HEADED==='1';
const browser=await chromium.launch({headless:!headed,executablePath:process.env.BOOKING_CHROME_EXECUTABLE,args:['--no-sandbox']});
const proof=await displayProof(project,site,{enabled:true});
const evidence=resolve(process.env.BOOKING_EXPERIENCE_EVIDENCE||resolve(tmpdir(),'booking-experience-browser'));mkdirSync(evidence,{recursive:true});
const business=website.business;
const otp=process.env.BOOKING_EXPERIENCE_OTP!=='off';
business.booking_verification.email=otp;business.required_contacts=otp?['email','phone']:['phone'];
const offered=freshPolicy(business);
const errors=[],calls=[],assets=[],checks=[],now=new Date(),tomorrow=new Date(now);tomorrow.setUTCDate(tomorrow.getUTCDate()+1);
const day=localDate(tomorrow,business.timezone),id=layout;
const binding=offered.booking_verification_policy_hash,operation=randomUUID();let status=null;
const check=(label)=>{checks.push(label);console.log(label);},accessibility=[];
const context=await browser.newContext({viewport:{width:1440,height:900}});
await context.addInitScript(()=>{window.__testPayment={opened:0};window.Razorpay=function(options){this.open=()=>{window.__testPayment.opened++;window.__testPayment.options=options;};this.close=()=>{};};});
await context.route('**/*',async route=>{
 const request=route.request(),url=new URL(request.url());
 if(url.origin!==proof.origin)return route.abort();
 if(!url.pathname.startsWith('/api/')){assets.push(url.pathname);return route.continue();}
 if(url.pathname==='/api/service-state')return route.continue();
 const body=request.postData()?request.postDataJSON():null;calls.push({path:url.pathname,body});
 let reply;
 if(url.pathname==='/api/booking-policy')reply=offered;
 else if(url.pathname==='/api/availability'){
  const date=url.searchParams.get('day'),starts=date+'T06:00:00Z';
  reply=projectDay(offered,url,Date.parse(starts)>Date.now()?undefined:[]);
 }else if(url.pathname==='/api/checkout-context')reply={ready:true,renewed:false};
 else if(url.pathname.startsWith('/api/booking-verification/'))reply=url.pathname.endsWith('verify')?
  {code:'ok',state:'verified',booking_verification_policy_hash:binding,verification_grant:'bv1.current.'+'a'.repeat(43),expires_at:new Date(Date.now()+300000).toISOString()}:
  {code:'ok',state:'awaiting_verification',challenge_id:operation,generation:1,booking_verification_policy_hash:binding,expires_at:new Date(Date.now()+300000).toISOString()};
 else if(url.pathname==='/api/checkout/status')reply=status;
 else if(url.pathname==='/api/checkout'){
  // The format 3 receipt facts (format-3-records.md); the route is the provider's, the promise the one shown with the time.
  const booked=projectServices(offered).find(s=>s.id===body.service_id),amount=booked.pricing.amount_paise*body.questions;
  assert.equal(body.promise,booked.promise);
  status=receipt(body.request_id,{service_id:booked.id,service_name:booked.names.en,resource_id:booked.provider.id,resource_name:booked.provider.names.en,
   amount_paise:amount,amount_due_paise:amount,starts_at:body.starts_at,ends_at:new Date(Date.parse(body.starts_at)+booked.duration_minutes*60000).toISOString(),
   timezone:offered.read.site.timezone,server_now:new Date().toISOString(),hold_expires_at:new Date(Date.now()+900000).toISOString(),
   next_actions:['resume_payment','check_status']});
  reply={receipt:status,checkout:{key_id:'rzp_test_synth',order_id:'order_synthetic',amount_paise:amount,currency:'INR',mode:'test',email_optional:body.email===null}};
 }else if(url.pathname==='/api/checkout/verify-payment'){
  status={...status,appointment_state:'confirmed',payment_state:'captured',captured_paise:status.amount_paise,amount_due_paise:0,
   paid_at:new Date().toISOString(),payment_reference:'pay_synthetic',receipt_number:'KR/26-27/0001',customer_message_code:'confirmed',
   meeting_state:'ready',meet_url:'https://meet.google.com/abc-defg-hij',next_actions:['check_status']};reply={receipt:status};
 }else return route.fulfill({status:404,contentType:'application/json',body:'{"code":"fixture_route_unavailable"}'});
 return route.fulfill({status:200,contentType:'application/json',headers:{'cache-control':'no-store'},body:JSON.stringify(reply)});
});
const page=await context.newPage();if(headed)await (await context.newCDPSession(page)).send('Emulation.setFocusEmulationEnabled',{enabled:false});page.on('pageerror',error=>errors.push(error.message));
async function pickerFits(label){
 const caption=label==='birth-date'?w.birthDate:label==='birth-time'?w.birthTime:w.date;
 for(const [width,height] of [[320,740],[390,844],[768,1024],[1440,900]]){
  await page.keyboard.press('Escape');await page.locator('.abs-booking-picker').waitFor({state:'hidden'});
  await page.setViewportSize({width,height});
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await page.waitForTimeout(200);
  await page.locator('.abs-date-picker').filter({has:page.getByText(caption,{exact:true})}).locator('.abs-date-group').click();
  await page.waitForTimeout(180);
  writeFileSync(resolve(evidence,label+'-'+width+'-geometry.json'),JSON.stringify(await page.evaluate(()=>({
   picker:{rect:document.querySelector('.abs-booking-picker')?.getBoundingClientRect().toJSON(),style:document.querySelector('.abs-booking-picker')?.getAttribute('style')},
   portal:document.querySelector('.abs-booking-picker')?.offsetParent?.getBoundingClientRect().toJSON(),
   viewport:{width:innerWidth,height:innerHeight,visual:visualViewport.height,y:scrollY}})),null,2));
  await page.waitForFunction(()=>{
   const node=document.querySelector('.abs-booking-picker');if(!node)return false;
   const r=node.getBoundingClientRect();
   return r.width>0 && r.left>=11 && r.right<=innerWidth-11 && r.top>=11 && r.bottom<=innerHeight-11;
  },null,{timeout:3000});
  const r=await page.locator('.abs-booking-picker').boundingBox();
  assert.ok(r.x>=11 && r.x+r.width<=width-11 && r.y>=11 && r.y+r.height<=height-11,label+' stays in the viewport');
  await page.screenshot({path:resolve(evidence,id+'-'+label+'-'+width+'.png'),fullPage:false});
 }
}
async function a11y(label,selectors){
 if(!process.env.BOOKING_EXPERIENCE_AXE)return;
 await page.waitForFunction(()=>[...document.querySelectorAll('.abs-booking-picker')].every(n=>parseFloat(getComputedStyle(n).opacity)>.99 && n.getAnimations().every(a=>a.playState!=='running')));
 if(!await page.evaluate(()=>!!window.axe))await page.addScriptTag({path:process.env.BOOKING_EXPERIENCE_AXE});
 const result=await page.evaluate(async selectors=>window.axe.run({include:selectors},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa','wcag22aa']}}),selectors);
 accessibility.push({label,violations:result.violations.map(v=>({id:v.id,impact:v.impact,nodes:v.nodes.map(n=>({target:n.target,summary:n.failureSummary}))})),incomplete:result.incomplete.map(v=>v.id)});
 assert.deepEqual(result.violations.map(v=>v.id),[],label+' accessibility');
}
try{
 await page.goto(proof.origin+'/booking');await page.locator('#full_name,#name').waitFor();
 await page.locator('#full_name,#name').fill('Uncommitted synthetic draft');await page.reload();
 await page.locator('#full_name,#name').waitFor();assert.equal(await page.locator('#full_name,#name').inputValue(),'');
 check('Deliberate refresh starts an empty draft');
 if(single)await page.waitForFunction(()=>[...document.querySelectorAll('.proof-booking-form > *')].every(n=>parseFloat(getComputedStyle(n).opacity)>.99));
 for(const width of [390,1440]){
  await page.setViewportSize({width,height:width===390?844:900});
  await page.screenshot({path:resolve(evidence,id+'-'+width+'-form.png'),fullPage:true});
 }
 await a11y('Unfilled booking form',['#booking-form','.proof-stepped form','.proof-stepped .journey-nav']);
 if(!single){
  const radios=page.locator('input[name="service"]');await radios.first().focus();const initial=await page.evaluate(()=>window.scrollY);
  await radios.first().press('ArrowRight');await page.waitForTimeout(300);assert.ok(Math.abs(await page.evaluate(()=>window.scrollY)-initial)<10);
  const selected=page.locator('input[name="service"]:checked');await selected.press('Enter');await page.waitForTimeout(350);
  assert.equal(await page.locator('#appointment-title').evaluate(n=>document.activeElement===n),true);
  assert.ok(await page.locator('.journey-nav').evaluate(n=>Math.abs(n.getBoundingClientRect().top-parseFloat(getComputedStyle(n).top))<2));
  check('Arrow navigation stays in services; deliberate Enter advances with the strip below the header');
 }
 // The birth details are the single-form layout's, when the website's settings ask them.
 if(single && website.settings.birth_details){
  await page.locator('.abs-date-picker').filter({has:page.getByText(w.birthDate,{exact:true})}).locator('.abs-date-group').click();
  const jump=page.locator('.abs-calendar-jump');await jump.waitFor();
  await jump.getByLabel('Year',{exact:true}).fill('2000');
  await jump.getByLabel('Month',{exact:true}).selectOption('2');
  await pickerFits('birth-date');
  writeFileSync(resolve(evidence,'picker-geometry.json'),JSON.stringify(await page.evaluate(()=>({
   picker:{rect:document.querySelector('.abs-booking-picker')?.getBoundingClientRect().toJSON(),style:document.querySelector('.abs-booking-picker')?.getAttribute('style')},
   anchor:document.querySelector('.abs-date-group')?.getBoundingClientRect().toJSON(),viewport:{height:innerHeight,visual:visualViewport.height,y:scrollY},
   body:{rect:document.body.getBoundingClientRect().toJSON(),position:getComputedStyle(document.body).position}})),null,2));
  await page.screenshot({path:resolve(evidence,id+'-birth-date-open.png'),fullPage:false});
  await page.locator('.abs-calendar-cell:not([data-outside-month])').filter({hasText:/^29$/}).click();
   await page.locator('.abs-date-picker').filter({has:page.getByText(w.birthTime,{exact:true})}).locator('.abs-date-group').click();
  assert.equal(await page.getByLabel('Minute',{exact:true}).locator('option').count(),60);
  await pickerFits('birth-time');
  await page.getByLabel('Hour',{exact:true}).selectOption('12');await page.getByLabel('Minute',{exact:true}).selectOption('59');await page.getByLabel('AM / PM',{exact:true}).selectOption('AM');
  await a11y('Open birth time',['.abs-booking-picker']);
  await page.screenshot({path:resolve(evidence,id+'-birth-time-open.png'),fullPage:false});
  await page.getByRole('button',{name:'Apply',exact:true}).click();check('Birth controls support a direct year jump, leap day and all 60 minutes');
 }
 await page.locator('.abs-date-picker').filter({has:page.getByText(w.date,{exact:true})}).locator('.abs-date-group').click();
 const cells=page.getByRole('gridcell');await cells.first().waitFor();
 await a11y('Open calendar',['.abs-booking-picker']);
 await pickerFits('appointment-date');check('Date and time menus remain fully within phone, tablet and desktop screens');
 await page.screenshot({path:resolve(evidence,id+'-appointment-date-open.png'),fullPage:false});
 const targetDay=Number(day.slice(-2));const cell=page.locator('.abs-calendar-cell').filter({hasText:new RegExp('^'+targetDay+'$')}).filter({visible:true});
 if(!await cell.count()||await cell.first().getAttribute('data-disabled')!==null)await page.getByRole('button',{name:'Next month',exact:true}).click();
 await page.locator('.abs-calendar-cell').filter({hasText:new RegExp('^'+targetDay+'$')}).filter({visible:true}).first().click();
 await page.locator('input[name="time"],button[data-booking-time]').first().waitFor();check('Whole-field date control opens and selects an authoritative day');
 await page.locator('#full_name,#name').fill('Synthetic Customer');if(otp)await page.locator('#email').fill('Customer@example.test');await page.locator('#phone').fill('9876543210');
 assert.equal(await page.locator('#email').evaluate(n=>n.required),otp);
 // Rule 10.11: a required field carries the star and an optional one carries nothing (the word "Optional" is never written).
 assert.equal(await page.locator('#email').evaluate(n=>n.closest('.proof-field').classList.contains('proof-required')),otp);
 const slot=page.locator('input[name="time"],button[data-booking-time]').first();if(await slot.evaluate(node=>node.tagName==='INPUT'))await slot.check();else await slot.click();
 if(otp){await page.getByRole('button',{name:'Send email code',exact:true}).click();await page.getByLabel('Email verification code',{exact:true}).fill('123456');}
 const selectedBefore=await page.evaluate(()=>({day:document.querySelector('input[name="bookingDate"],input[name="appointmentDate"]')?.value,
  slot:document.querySelector('input[name="time"]:checked')?.value||document.querySelector('button[data-booking-time][aria-pressed="true"]')?.dataset.bookingTime}));
 assert.equal(selectedBefore.day,day);assert.equal(typeof selectedBefore.slot,'string');assert.ok(selectedBefore.slot.length>0);
 if(headed)await (await context.newCDPSession(page)).send('Emulation.setFocusEmulationEnabled',{enabled:false});
 await page.evaluate(()=>{window.__tabEvents=[];window.addEventListener('focus',()=>window.__tabEvents.push('focus'));
  document.addEventListener('visibilitychange',()=>window.__tabEvents.push(document.visibilityState));});
 const tab=await context.newPage();if(headed)await (await context.newCDPSession(tab)).send('Emulation.setFocusEmulationEnabled',{enabled:false});await tab.goto('about:blank');if(headed)await (await context.newCDPSession(tab)).send('Emulation.setFocusEmulationEnabled',{enabled:false});await tab.bringToFront();await page.waitForTimeout(300);await page.bringToFront();await page.waitForTimeout(300);await tab.close();
 const nativeEvents=await page.evaluate(()=>window.__tabEvents);
 if(headed)assert.ok(nativeEvents.length>0,'A visible Chrome tab change must emit native browser events');
 const reads=calls.length;await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
 await page.waitForTimeout(600);if(otp)assert.equal(await page.getByLabel('Email verification code',{exact:true}).inputValue(),'123456');
 assert.equal(await page.locator('#full_name,#name').inputValue(),'Synthetic Customer');assert.equal(await page.locator('#email').inputValue(),otp?'Customer@example.test':'');
 assert.equal(await page.locator('#phone').inputValue(),'9876543210');
 assert.deepEqual(await page.evaluate(()=>({day:document.querySelector('input[name="bookingDate"],input[name="appointmentDate"]')?.value,
  slot:document.querySelector('input[name="time"]:checked')?.value||document.querySelector('button[data-booking-time][aria-pressed="true"]')?.dataset.bookingTime})),selectedBefore);
 assert.ok(calls.slice(reads).filter(c=>c.path==='/api/booking-policy').length<=1);check('Focus return preserves personal details, chosen time and typed email code');
 if(otp){await page.getByRole('button',{name:'Verify code',exact:true}).click();await page.getByText('Your email address is verified.',{exact:true}).waitFor();}
 await page.locator('input[type="checkbox"]').check();await page.locator('button[type="submit"]').click();await page.waitForFunction(()=>window.__testPayment.opened===1);
 if(!otp){assert.equal(calls.find(c=>c.path==='/api/checkout').body.email,null);assert.equal(await page.evaluate(()=>window.__testPayment.options.hidden.email),true);}
 await page.evaluate(()=>window.__testPayment.options.handler({razorpay_order_id:'order_synthetic',razorpay_payment_id:'pay_synthetic',razorpay_signature:'a'.repeat(64)}));
 await page.getByRole('heading',{name:'Your appointment is confirmed',exact:true}).waitFor();check('The real page completes its booking using the shared contract');
 assert.equal(await page.getByRole('link',{name:'Open Google Meet ↗',exact:true}).getAttribute('rel'),'noopener noreferrer');
 // A format 3 receipt's PDF is not drawn by the package (receipt-fields.mjs: her seller details and receipt number are
 // not on it): no document button, and no PDF code or font is ever loaded. The PDF itself is proven on the lookup of a
 // booking saved before the move (project-booking-states-native.test.mjs), where the package draws it.
 assert.equal(await page.getByRole('button',{name:'Download appointment PDF',exact:true}).count(),0);
 assert.equal(assets.filter(path=>/fontkit|receipt-pdf|\.ttf$/i.test(path)).length,0,'A format 3 receipt loads no PDF code or font');
 check('A format 3 receipt offers no PDF and loads no document tools');
 // Format 3 has no "email me the details" call (the engine refuses it, copy_unavailable): the receipt offers none.
 assert.equal(await page.getByRole('button',{name:'Email appointment details',exact:true}).count(),0);
 assert.equal(calls.filter(c=>c.path==='/api/checkout/email-details').length,0);check('A format 3 receipt offers no email copy and sends none');
 for(const width of [320,390,768,1440,1920]){
  await page.setViewportSize({width,height:900});await page.waitForTimeout(100);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  await page.screenshot({path:resolve(evidence,id+'-'+width+'-receipt.png'),fullPage:false});
 }
 check('Receipt layout fits 320, 390, 768, 1440 and 1920 pixel widths');
 await a11y('Confirmation',['.abs-receipt']);
 proof.setEnabled(false);await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
 await page.waitForFunction(()=>!document.body.innerText.includes('Your appointment is confirmed'));
 assert.equal(await page.locator('a[href^="blob:"]').count(),0);check('OFF removes the receipt and prepared document links');
 // Every booking-only document asset of the build (the PDF code and the rupee font) is absent while booking is OFF.
 const documents=Object.entries(proof.manifest.assets).filter(([path,kind])=>kind==='booking' && /fontkit|receipt-pdf|\.ttf$/i.test(path));
 assert.ok(documents.length>0,'The build declares its document assets');
 for(const [path] of documents){
  const response=await context.request.get(proof.origin+path);assert.equal(response.status(),404,'OFF guards document asset '+path);
 }
 assert.equal(await page.locator('.abs-picker-portal').count(),0,'OFF disposes the calendar portal containers');
 assert.deepEqual(errors,[]);
 writeFileSync(resolve(evidence,id+'-result.json'),JSON.stringify({project:id,otp,checks,passed:checks.length,browser_errors:errors,accessibility,headed,native_tab_events:nativeEvents,handler_injection:true,assets:[...new Set(assets)],real_provider_calls:0},null,2)+'\n');
 console.log(JSON.stringify({project:id,passed:checks.length,errors:0,evidence}));
}catch(error){
 writeFileSync(resolve(evidence,id+'-failure.json'),JSON.stringify({error:error.message,checks,browser_errors:errors,
  page_text:await page.locator('body').innerText(),calls,accessibility},null,2)+'\n');
 await page.screenshot({path:resolve(evidence,id+'-failure.png'),fullPage:true});throw error;
}finally{await context.close();await browser.close();await proof.close();}
