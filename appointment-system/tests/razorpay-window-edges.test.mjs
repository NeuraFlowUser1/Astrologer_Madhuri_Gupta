// The payment window adapter's remaining paths: its settings are checked before anything loads, a loaded provider is
// reused, a failed page insert or a late load event settles once, the optional email is hidden only when the checkout
// says so, a dismissal after success is ignored, and a window that cannot open is the ordinary payment refusal.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRazorpay} from '../browser/booking/razorpay.mjs';

const settings={name:'Example Practice',description:'Consultation',color:'#26483d'};
const checkout={key_id:'rzp_test_A1',order_id:'order_A1',amount_paise:210000,currency:'INR'};

test('the name, description and colour are checked before the adapter exists',()=>{
 for(const change of [{name:''},{name:7},{name:'x'.repeat(151)},{description:null},{description:'x'.repeat(201)},{color:'red'},{color:'#26483'}])
  assert.throws(()=>createRazorpay({...settings,...change,windowObject:{},documentObject:{}}),error=>error.code==='invalid_configuration');
});

test('a provider already on the page is used as it is, and a script settles only once',async()=>{
 const ready=createRazorpay({...settings,windowObject:{Razorpay:function(){}},documentObject:{createElement(){throw Error('no script needed');}}});
 await ready.load();
 const scripts=[],timers=[];
 const documentObject={createElement:()=>{const script={remove(){script.removed=true;}};scripts.push(script);return script;},head:{append(){throw Error('Synthetic blocked insert');}}};
 const blocked=createRazorpay({...settings,windowObject:{},documentObject,setTimer:fn=>{timers.push(fn);return timers.length;},clearTimer:()=>{}});
 await assert.rejects(blocked.load(),error=>error.code==='payment_unavailable');
 assert.equal(scripts[0].removed,true);
 timers[0]();scripts[0].onload?.();assert.equal(scripts.length,1);
});

test('the email is hidden only for a checkout that makes it optional, and a dismissal after success is ignored',()=>{
 const seen=[];let options;
 const windowObject={Razorpay:function(value){options=value;seen.push(value);this.open=()=>{};this.close=()=>{};}};
 const adapter=createRazorpay({...settings,windowObject,documentObject:{}});
 for(const email_optional of [true,false,'true',undefined])adapter.open({...checkout,email_optional},{onSuccess(){},onClose(){}});
 assert.deepEqual(seen.map(value=>value.hidden),[{email:true},undefined,undefined,undefined]);
 assert.equal(seen[0].key,'rzp_test_A1');assert.deepEqual(seen[0].theme,{color:'#26483d'});
 let closed=0,paid=[];
 adapter.open(checkout,{onSuccess:value=>paid.push(value),onClose:()=>closed++});
 options.handler({razorpay_order_id:'order_A1',razorpay_payment_id:'pay_A1',razorpay_signature:'a.b',extra:'dropped'});
 options.modal.ondismiss();options.modal.ondismiss();
 assert.deepEqual(paid,[{razorpay_order_id:'order_A1',razorpay_payment_id:'pay_A1',razorpay_signature:'a.b'}]);assert.equal(closed,0);
 adapter.open(checkout,{onSuccess(){},onClose:()=>closed++});options.modal.ondismiss();options.modal.ondismiss();assert.equal(closed,1);
});

test('a window that cannot be made or opened is the ordinary payment refusal',()=>{
 for(const windowObject of [{},{Razorpay:function(){throw Error('Synthetic provider failure');}},
  {Razorpay:function(){this.open=()=>{throw Error('Synthetic open failure');};}}]){
  const adapter=createRazorpay({...settings,windowObject,documentObject:{}});
  assert.throws(()=>adapter.open(checkout,{onSuccess(){},onClose(){}}),error=>error.code==='payment_unavailable');
 }
});
