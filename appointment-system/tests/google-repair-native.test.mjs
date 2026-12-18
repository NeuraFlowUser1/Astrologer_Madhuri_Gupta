import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
// The one-time Google approval page (contract §22): neutral words, its own style, no issuing section, no links;
// a repair link (#link=…) or a connect link (#connect=…) starts Google's consent through its own step.
const assets=fileURLToPath(new URL('../engine/appointment_system/company_assets/',import.meta.url));
const available=Boolean(process.env.BOOKING_CHROME_EXECUTABLE&&process.env.BOOKING_BROWSER_NODE_MODULES);
const operation='11111111-1111-4111-8111-111111111111',secret='a'.repeat(64);
const ASK='Approve this permission with the named Google account. The link works once and expires after ten minutes.';
const RECEIVED='Your approval was received. You can close this page.';
const FAILED='The approval was not saved. Please ask for a new link.';
const GOOGLE='https://accounts.google.com/o/oauth2/v2/auth?client_id=synthetic';
function within(promise){let timer;return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Expected local request did not arrive within ten seconds')),10000);})]).finally(()=>clearTimeout(timer));}
async function fixture(fragment,run){
 const {chromium}=await import(pathToFileURL(resolve(process.env.BOOKING_BROWSER_NODE_MODULES,'playwright-core/index.mjs')).href);
 const state={calls:[],other:[],answer:GOOGLE,status:200};let origin;
 const server=createServer(async(req,res)=>{
  const path=new URL(req.url,'http://fixture.invalid').pathname;res.setHeader('cache-control','no-store');
  const file={'/company/google-repair':'google-repair.html','/api/company/google-repair.js':'google-repair.js'}[path];
  if(file){res.setHeader('content-type',file.endsWith('.js')?'text/javascript':'text/html');
   return res.end((await readFile(resolve(assets,file),'utf8')).replace('CLIENT_NAME','Synthetic Practice'));}
  res.setHeader('content-type','application/json');let raw='';for await(const part of req)raw+=part;
  if(!['/api/company/resources/owner-start','/api/company/resources/connect-start'].includes(path)){state.other.push(path);res.writeHead(404);return res.end('{}');}
  state.calls.push({path,method:req.method,body:raw?JSON.parse(raw):null,csrf:req.headers['x-company-csrf'],type:req.headers['content-type']});
  res.writeHead(state.status);res.end(JSON.stringify({authorization_url:state.answer}));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));origin='http://127.0.0.1:'+server.address().port;
 const browser=await chromium.launch({headless:true,executablePath:process.env.BOOKING_CHROME_EXECUTABLE,args:['--no-sandbox']});
 try{const page=await browser.newPage(),errors=[];page.setDefaultTimeout(10000);
  page.on('pageerror',error=>errors.push(error.message));
  // No real account approval or outside network traffic is permitted.
  await page.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort());
  await page.goto(origin+'/company/google-repair'+fragment);await run(page,state,origin);
  assert.deepEqual(errors,[]);assert.deepEqual(state.other,[]);
 }finally{await browser.close();await new Promise(resolve=>server.close(resolve));}
}
const message=page=>page.locator('#message').textContent();

test('the page carries only its own words, style and script, and links to nothing',{skip:!available},()=>fixture('',async page=>{
 await page.waitForFunction(text=>document.querySelector('#message').textContent===text,FAILED);
 assert.equal(await page.locator('a, nav, form, input, select, link[rel=stylesheet]').count(),0);
 assert.equal(await page.locator('script').count(),1);assert.equal(await page.locator('style').count(),1);
 const text=await page.locator('body').innerText();
 for(const word of ['Company','company','support','record copy','dashboard','sign-in','Sign in','controls'])assert.ok(!text.includes(word),word);
 assert.equal(await page.title(),'Google permission');assert.equal(await page.locator('#approve').isVisible(),false);
}));

for(const [kind,step] of [['link','/api/company/resources/owner-start'],['connect','/api/company/resources/connect-start']]){
 test(`a ${kind} link removes its private fragment and starts Google's consent through its own step`,{skip:!available},()=>fixture('#'+kind+'='+operation+'.'+secret,async(page,state,origin)=>{
  await page.locator('#approve').waitFor({state:'visible'});assert.equal(await message(page),ASK);
  assert.equal(page.url(),origin+'/company/google-repair');assert.equal(state.calls.length,0);
  await page.route('https://accounts.google.com/**',route=>route.fulfill({status:200,contentType:'text/html',body:'Local synthetic consent page'}));
  await page.click('#approve');await page.waitForURL(GOOGLE);
  assert.deepEqual(state.calls,[{path:step,method:'POST',body:{operation_id:operation,secret},csrf:undefined,type:'application/json'}]);
 }));
}

test('a refused start, a failed answer or a foreign address shows the failure words and never retries',{skip:!available},async()=>{
 for(const change of [{status:401},{status:503},{answer:'https://foreign.example.test/collect'},{answer:'https://accounts.google.com/other'},{answer:'not an address'}]){
  await fixture('#link='+operation+'.'+secret,async(page,state,origin)=>{
   Object.assign(state,change);await page.click('#approve');
   await page.waitForFunction(text=>document.querySelector('#message').textContent===text,FAILED);
   assert.equal(await page.locator('#approve').isVisible(),false);assert.equal(page.url(),origin+'/company/google-repair');
   await page.evaluate(()=>document.querySelector('#approve').dispatchEvent(new Event('click')));
   assert.equal(state.calls.length,1);
  });
 }
});

test('a double press sends one start',{skip:!available},()=>fixture('#connect='+operation+'.'+secret,async(page,state)=>{
 const received=Promise.withResolvers(),release=Promise.withResolvers();let calls=0;
 await page.route('**/api/company/resources/connect-start',async route=>{calls++;received.resolve();await release.promise;
  await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({authorization_url:'https://foreign.example.test'})});});
 await page.click('#approve');await within(received.promise);
 await page.evaluate(()=>document.querySelector('#approve').dispatchEvent(new Event('click')));
 release.resolve();await page.waitForFunction(text=>document.querySelector('#message').textContent===text,FAILED);
 assert.equal(calls,1);assert.equal(state.calls.length,0);
}));

test('the answer Google brings back says received or not saved, and nothing else',{skip:!available},async()=>{
 for(const [fragment,expected] of [['#approved=installed',RECEIVED],['#approved=pending',RECEIVED],['#approved=failed',FAILED],
  ['#approved=denied',FAILED],['#approved=installed.x',FAILED],['#link=bad',FAILED],['#link='+operation+'.'+'A'.repeat(64),FAILED],
  ['#connect=AAAAAAAA-1111-4111-8111-111111111111.'+secret,FAILED],['#other',FAILED]]){
  await fixture(fragment,async(page,state,origin)=>{
   await page.waitForFunction(text=>document.querySelector('#message').textContent===text,expected);
   assert.equal(page.url(),origin+'/company/google-repair');assert.equal(state.calls.length,0);
   assert.equal(await page.locator('#approve').isVisible(),false);
  });
 }
});

test('the page reads well on a phone and in the dark',{skip:!available},()=>fixture('#link='+operation+'.'+secret,async page=>{
 for(const scheme of ['light','dark']){
  await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width:360,height:740});
  const box=await page.locator('main').boundingBox();assert.ok(box.x>=16 && box.x+box.width<=360-16,scheme);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
  const button=await page.locator('#approve').boundingBox();assert.ok(button.height>=44,scheme);
 }
}));
