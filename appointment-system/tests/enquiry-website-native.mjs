/** Actual website enquiry forms, booking OFF, real local HTTP/SQL and synthetic mail codes. Drives the neutral proof
 * website (chunk 07 section 5.2): one question form (the `field` setting) or several on different pages (the `digits`
 * setting); the parent names the pages it expects (`test:settings`), and screenshots go to the run's scratch folder. */
import {createInterface} from 'node:readline';
import assert from 'node:assert/strict';
import {mkdirSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {resolve} from 'node:path';
import {displayProof} from '../tools/checks/website-display.mjs';
import {proofWebsite,chrome,words} from './proof-website-fixture.mjs';
const website=proofWebsite(),w=words.enquiry;
if(!website)throw Error('Explicit isolated project and site required');
const {root,site,settings:proofSettings}=website,digits=proofSettings.enquiry.style==='digits';
const evidence=resolve(process.env.BOOKING_EXPERIENCE_EVIDENCE || resolve(tmpdir(),'booking-enquiry-website'));mkdirSync(evidence,{recursive:true});
const lines=createInterface({input:process.stdin,crlfDelay:Infinity}),pending=new Map();let sequence=0;
lines.on('line',line=>{const value=JSON.parse(line),resolve=pending.get(value.id);pending.delete(value.id);resolve(value);});
const bridge=(path,options={})=>new Promise(resolve=>{const id=++sequence;pending.set(id,resolve);process.stdout.write(JSON.stringify({id,path,...options})+'\n');});
const browser=await chrome(site),proof=await displayProof(root,site);
const settings=(await bridge('test:settings')).body,paths=settings.forms;
assert.deepEqual([...paths].sort(),proofSettings.enquiry.forms.map(form=>form.path).sort(),'The parent expects exactly the website\'s question pages');
try{
 proof.setEnabled(false);
 for(const path of paths){
  const context=await browser.newContext({viewport:{width:path==='/'?800:1440,height:1000},reducedMotion:'reduce'}),errors=[];
  let requestID,starts=0,page;const outcomes=[];
  try{
   await context.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());
    if(url.origin!==proof.origin)return route.abort();
    if(!url.pathname.startsWith('/api/') || url.pathname==='/api/service-state')return route.continue();
    if(!url.pathname.startsWith('/api/contact/'))return route.abort();
    const body=request.postDataJSON(),secret=request.headers()['x-enquiry-receipt'];
    const result=await bridge(url.pathname,{...(body?{body}:{}),headers:secret?{'X-Enquiry-Receipt':secret}:{}});
    outcomes.push({path:url.pathname,status:result.status,code:result.body.code});
    if(url.pathname.endsWith('/start') && result.status===200){requestID=result.body.request_id;starts++;}
    return route.fulfill({status:result.status,contentType:'application/json',headers:{'cache-control':'no-store',...result.headers},body:JSON.stringify(result.body)});
   });
   page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));await page.goto(proof.origin+path);
   await page.locator('#contact-name,#name').first().waitFor();
   const codeInput=digits?'input[aria-label="'+w.digit+'1"]':'#contact-code';
   if(!digits){
    const form=page.locator('[data-contact-form]');
    await form.locator('#contact-name').fill('Synthetic Customer');await form.locator('#contact-email').fill('customer@example.com');
    assert.equal(await form.locator('#contact-phone').getAttribute('required'),null,'The mobile number stays optional in this setting');
    await form.locator('#contact-phone').fill('+919876543210');await form.locator('#contact-message').fill('A synthetic website enquiry.');
    assert.equal(await form.locator('input[name="subject"]').count(),0,'The website supplies its fixed subject');
    await form.locator('button[type="submit"]').click();
   }else{
    await page.locator('#name').fill('Synthetic Customer');await page.locator('#email').fill('customer@example.com');
    await page.locator('#phone').fill('+919876543210');await page.locator('#message').fill('A synthetic website enquiry.');
    await page.getByRole('button',{name:w.send,exact:true}).click();
   }
   await page.locator(codeInput).waitFor();
   assert.ok(requestID,'The form must save its owned enquiry before asking for a code');
   // A reload loses all draft fields but retains only the owned reference.
   await page.reload();await page.locator(codeInput).waitFor();
   if(digits){
    // A lost draft must not prevent reopening a saved enquiry after dismissal.
    await page.getByRole('button',{name:w.close,exact:true}).click();
    await page.getByRole('dialog',{name:w.dialogTitle}).waitFor({state:'hidden'});
    await page.getByRole('button',{name:w.continue,exact:true}).click();
    await page.getByLabel(w.digit+'1',{exact:true}).waitFor();
    assert.equal(starts,1,'Reopening must not create another enquiry');
   }
   const code=(await bridge('test:code',{request_id:requestID})).body.value;
   if(!digits){
    await page.locator('#contact-code').fill(code);await page.locator('[data-contact-verify]').click();
    await page.waitForFunction(text=>document.querySelector('[data-contact-status]')?.textContent===text,w.received);
   }else{
    for(let index=0;index<6;index++)await page.getByLabel(w.digit+(index+1),{exact:true}).fill(code[index]);
    await page.getByRole('button',{name:w.verify,exact:true}).click();
    await page.getByRole('dialog',{name:w.dialogTitle}).waitFor({state:'hidden'});
    await page.getByRole('heading',{name:w.receivedTitle,exact:true}).waitFor();
   }
   assert.equal(starts,1,'Reload must not create a second enquiry');assert.deepEqual(errors,[]);
   await page.screenshot({path:resolve(evidence,'enquiry-'+proofSettings.enquiry.style+'-'+(path.replaceAll('/','-').replace(/^-/,'')||'home')+'.png'),fullPage:false});
  }catch(error){
   if(page)await page.screenshot({path:resolve(evidence,'enquiry-website-failure.png'),fullPage:false}).catch(()=>{});
   throw new Error(JSON.stringify({page:path,outcomes,errors,visibleStatus:page?await page.locator('[role="status"],[role="alert"]').allTextContents():[]})+' '+error.message);
  }finally{await context.close();}
 }
 await bridge('test:finished');
}finally{lines.close();await browser.close();await proof.close();}
