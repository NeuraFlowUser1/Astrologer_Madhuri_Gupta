// Finding F11-2 (chunk 07) in Chrome, on the neutral proof website in the layout BOOKING_PROOF_LAYOUT names: "Send
// email code" asks the engine for its context first, and when the page's periodic display check started during that
// read, the click ended without a word: no code was sent and the "Email verification code" field never came (VB's
// experience script failed once in ten runs this way). The page must send the code once the check admits again
// (browser/booking/controller.mjs, `admitted`; the controller-level proof, also for verifying the code, booking and
// choosing a new time, is tests/booking-controller-checks-during-actions.test.mjs). No timer in the test decides the
// order: the context answer is held until the periodic check has started, and the check's answer until the context
// answer has reached the page.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {displayProof} from '../tools/checks/website-display.mjs';
import {proofWebsite,chrome,freshPolicy,freshDay} from './proof-website-fixture.mjs';
const website=proofWebsite(),skip=!website && 'The run names no built proof website';
const deferred=()=>{let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};
const pause=ms=>new Promise(done=>setTimeout(done,ms));

test('an email code asked for as a periodic display check starts is sent, and its field appears',{skip},async()=>{
 const {root,site,business}=website,settings=structuredClone(business);
 settings.booking_verification.email=true;settings.required_contacts=['email','phone'];
 const browser=await chrome(site),proof=await displayProof(root,site,{enabled:true});
 const context=await browser.newContext({viewport:{width:1280,height:900},reducedMotion:'reduce'}),page=await context.newPage();
 page.setDefaultTimeout(10000);
 const offered=freshPolicy(settings),errors=[],states=[],starts=[],checkStarted=deferred(),contextDelivered=deferred();
 let holding=false;
 page.on('pageerror',error=>errors.push(error.message));
 await context.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin!==proof.origin)return route.abort();
  const send=body=>route.fulfill({status:200,contentType:'application/json',headers:{'cache-control':'no-store'},body:JSON.stringify(body)});
  if(url.pathname==='/api/service-state'){
   states.push(Date.now());
   // The first check after the click is the one the email code must survive.
   if(holding){holding=false;checkStarted.resolve();await contextDelivered.promise;await pause(200);}
   return route.continue();
  }
  if(!url.pathname.startsWith('/api/'))return route.continue();
  if(url.pathname==='/api/booking-policy')return send(offered);
  if(url.pathname==='/api/availability')return send(freshDay(offered,url));
  if(url.pathname==='/api/checkout-context'){holding=true;await checkStarted.promise;await send({ready:true});contextDelivered.resolve();return;}
  if(url.pathname==='/api/booking-verification/start'){
   starts.push(request.postDataJSON());
   return send({code:'ok',state:'awaiting_verification',challenge_id:'b5e1c2d3-4f5a-4b6c-8d7e-9f0a1b2c3d4e',generation:1,
    booking_verification_policy_hash:offered.booking_verification_policy_hash,expires_at:new Date(Date.now()+300000).toISOString()});
  }
  return route.fulfill({status:500,contentType:'application/json',body:'{"code":"unexpected_fixture_request"}'});
 });
 try{
  await page.goto(proof.origin+'/booking');
  await page.locator('#email').fill('customer@example.test');
  const send=page.getByRole('button',{name:'Send email code',exact:true});
  await send.click();
  // One periodic check (5 s apart) at most, then the field is on the page.
  await page.getByLabel('Email verification code',{exact:true}).waitFor({timeout:15000});
  assert.ok(states.length>=2,'a periodic display check ran during the request');
  assert.equal(starts.length,1,'the code is asked for once');
  assert.equal(starts[0].email,'customer@example.test');
  assert.equal(await send.count(),0);
  assert.deepEqual(errors,[]);
 }finally{await context.close();await browser.close();await proof.close();}
});
