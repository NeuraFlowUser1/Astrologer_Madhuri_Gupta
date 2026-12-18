// Finding F-N1 (chunk 07, part B5) in Chrome, on the neutral proof website in the layout BOOKING_PROOF_LAYOUT names: a
// day's free times that come back while the page's periodic display check runs, or just after one failed, were dropped
// and never read again, so the form stayed on "Finding free times…". The page must show the day's times once booking is
// verified ON again, by reading them once more (browser/booking/controller.mjs, `slotsOwed`; the controller-level proof is
// tests/booking-controller-owed-times.test.mjs). No timer in the test decides the order: the free-times answer is held
// until the periodic check releases it, either while the check is still waiting for its own answer or after it failed.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {displayProof} from '../tools/checks/website-display.mjs';
import {proofWebsite,chrome,words,freshPolicy,freshDay,aheadClock} from './proof-website-fixture.mjs';
const website=proofWebsite(),w=words.booking,skip=!website && 'The run names no built proof website';
const deferred=()=>{let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};
const pause=ms=>new Promise(done=>setTimeout(done,ms));

async function heldAnswer(check){
 const {root,site,layout,business}=website,stepped=layout==='stepped';
 const browser=await chrome(site),proof=await displayProof(root,site,{enabled:true});
 const context=await browser.newContext({viewport:{width:1280,height:900},reducedMotion:'reduce'}),page=await context.newPage();
 page.setDefaultTimeout(10000);
 const now=aheadClock(business.timezone),offered=freshPolicy(business,now),errors=[],reads=[],states=[];
 const release=deferred(),delivered=deferred();let holding=true;
 page.on('pageerror',error=>errors.push(error.message));
 await context.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin!==proof.origin)return route.abort();
  const send=(body,status=200)=>route.fulfill({status,contentType:'application/json',headers:{'cache-control':'no-store'},body:JSON.stringify(body)});
  if(url.pathname==='/api/service-state'){
   states.push(Date.now());
   // The first check opens the page; the next one is the periodic check the free times must survive.
   if(states.length===2)return check(route,send,{release,delivered});
   return route.continue();
  }
  if(!url.pathname.startsWith('/api/'))return route.continue();
  if(url.pathname==='/api/booking-policy')return send(offered);
  if(url.pathname==='/api/availability'){
   reads.push(url.searchParams.get('day'));
   const answer=freshDay(offered,url,now);
   if(holding){holding=false;await release.promise;await send(answer);delivered.resolve();return;}
   return send(answer);
  }
  return send({code:'unexpected_fixture_request'},500);
 });
 try{
  await page.goto(proof.origin+'/booking');
  assert.equal(await page.locator('main').getAttribute('data-layout'),layout);
  await page.getByText(w.loadingTimes,{exact:true}).waitFor();
  const slots=page.locator(stepped?'button[data-booking-time]':'.slot-choices input[name=time]');
  // Two periodic checks (5 s apart) at most, then the times are on the page.
  await slots.first().waitFor({timeout:15000});
  assert.equal(await page.getByText(w.loadingTimes,{exact:true}).count(),0);
  assert.equal(reads.length,2,'The day\'s free times are read once more, and only once');
  assert.equal(reads[0],reads[1]);
  assert.deepEqual(errors,[]);
 }finally{await context.close();await browser.close();await proof.close();}
}

test('free times answered while a periodic display check runs are shown once booking is verified ON',{skip},()=>heldAnswer(
 async(route,_send,{release,delivered})=>{release.resolve();await delivered.promise;await pause(200);return route.continue();}));

test('free times answered just after a periodic display check failed are shown once the next check passes',{skip},()=>heldAnswer(
 async(_route,send,{release})=>{await send({code:'state_unavailable'},503);await pause(200);release.resolve();}));
