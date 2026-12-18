(() => {
 'use strict';
 // The one-time Google approval page: a repair link (#link=…), a connect link (#connect=…) or the answer the
 // callback brings back (#approved=…). It calls only its own two start steps and links to nothing else.
 const $=id=>document.getElementById(id);
 const ASK='Approve this permission with the named Google account. The link works once and expires after ten minutes.';
 const RECEIVED='Your approval was received. You can close this page.';
 const FAILED='The approval was not saved. Please ask for a new link.';
 const say=value=>{$('message').textContent=value;};
 const fragment=location.hash;history.replaceState(null,'',location.pathname);
 const link=/^#(link|connect)=([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\.([a-f0-9]{64})$/.exec(fragment);
 if(!link){say(/^#approved=(installed|pending)$/.test(fragment)?RECEIVED:FAILED);return;}
 const step=link[1]==='link'?'/api/company/resources/owner-start':'/api/company/resources/connect-start';
 let access={operation_id:link[2],secret:link[3]},busy=false;
 say(ASK);$('approve').hidden=false;
 $('approve').addEventListener('click',async()=>{
  if(busy||!access)return;busy=true;$('approve').disabled=true;
  try{
   const response=await fetch(step,{method:'POST',credentials:'same-origin',cache:'no-store',redirect:'error',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(access),signal:AbortSignal.timeout(15000)});
   if(!response.ok)throw new Error('refused');
   const target=new URL((await response.json()).authorization_url);
   if(target.origin!=='https://accounts.google.com'||target.pathname!=='/o/oauth2/v2/auth')throw new Error('refused');
   access=null;location.assign(target.href);
  }catch{access=null;$('approve').hidden=true;say(FAILED);}
 });
})();
