// Owed by the format 3 panel session (tests-owed.md B9, its live half; the byte-identical half is void, ledger row BP B9):
// the four format 3 browser modules bundled as a website takes them (docs/format-3-browser.md, "How a website takes
// them": one esbuild alias '@booking-package' to the package root, format 'iife', target 'es2019', minified) build with
// no warning, take nothing from outside browser/, carry no forbidden string, and run.
// esbuild is found, in this order: BOOKING_ESBUILD_MODULE naming its main file (as BOOKING_MINIFLARE_MODULE does for
// miniflare), tools/checks' own packages, or a bare 'esbuild'. Without it the three tests are skipped with that reason,
// never failing to load. Run from the release folder:
// BOOKING_ESBUILD_MODULE=<…/node_modules/esbuild/lib/main.js> node --test tests/owed-panel-bundle.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
import {INSTALLATION,ENVIRONMENT,FORM,SERVICE_ID,TODAY,createEngine,memoryStorage} from './owed-panel-fixture.mjs';

async function loadEsbuild(){
 if(process.env.BOOKING_ESBUILD_MODULE)return import(pathToFileURL(process.env.BOOKING_ESBUILD_MODULE).href);
 for(const from of [new URL('../tools/checks/package.json',import.meta.url),import.meta.url]){
  try{return await import(pathToFileURL(createRequire(from).resolve('esbuild')).href);}
  catch(error){if(error?.code!=='MODULE_NOT_FOUND')throw error;}
 }
 return null;
}
const esbuild=await loadEsbuild();
const SKIP=esbuild?false:'esbuild is not installed: set BOOKING_ESBUILD_MODULE to its lib/main.js';
const ROOT=fileURLToPath(new URL('..',import.meta.url)).replace(/\/$/,'');
const FILES=['browser/booking/format-3.mjs','browser/booking/format-3-phone-code.mjs','browser/booking/format-3-lookup.mjs',
 'browser/enquiry/interest.mjs'];
// The website's own import lines (docs/format-3-browser.md, "How a website takes them").
const ENTRY=`import {createFormat3Booking,Format3Error} from '@booking-package/browser/booking/format-3.mjs';
import {createPhoneCode} from '@booking-package/browser/booking/format-3-phone-code.mjs';
import {createLookup} from '@booking-package/browser/booking/format-3-lookup.mjs';
import {createInterestSender} from '@booking-package/browser/enquiry/interest.mjs';
globalThis.__owedFormat3={createFormat3Booking,Format3Error,createPhoneCode,createLookup,createInterestSender};`;

const result=esbuild?(esbuild.buildSync ?? esbuild.default.buildSync)({stdin:{contents:ENTRY,resolveDir:ROOT,
 sourcefile:'owed-entry.mjs',loader:'js'},bundle:true,write:false,format:'iife',target:'es2019',minify:true,legalComments:'none',
 charset:'utf8',logLevel:'silent',metafile:true,alias:{'@booking-package':ROOT}}):null;
const text=result?.outputFiles[0].text ?? '';

test('B9 the es2019 IIFE bundle builds with no error and no warning, from browser/ files only',{skip:SKIP},()=>{
 assert.deepEqual(result.errors,[]);
 assert.deepEqual(result.warnings,[],'no warning');
 const inputs=Object.keys(result.metafile.inputs).filter(name=>name!=='owed-entry.mjs').map(name=>name.replace(/^.*?(browser\/)/,'$1')).sort();
 assert.deepEqual(inputs,[...FILES,'browser/booking/credentials.mjs','browser/display-formatting.mjs','browser/enquiry/credentials.mjs',
  'browser/transport.mjs'].sort(),'exactly the four modules and the files they reuse');
 assert.ok(text.length>10000 && text.length<60000,'about the measured size ('+text.length+' bytes)');
 assert.ok(text.trimStart().startsWith('(()=>{'),'one immediately run function');
});

test('B9 the bundle carries no forbidden string',{skip:SKIP},()=>{
 const forbidden={
  'the email copy call':/email-details/,'the package\'s public folder':/\/assets\/appointment-system/,
  'require()':/\brequire\(/,'process':/\bprocess\./,'import.meta':/import\.meta/,'window':/\bwindow\b/,
  'localStorage named in the package':/localStorage/,'nullish coalescing (not es2019)':/\?\?/,
  'optional chaining (not es2019)':/\?\.[a-zA-Z_$(\[]/,'an import or export statement':/(?:^|[;}])\s*(?:import|export)\s*[{*]/,
  'the control room':/control[- ]room/i,'her own area\'s address':/\/studio(?![a-z0-9-])/,
  'unfinished words':/Private preview|not the real|owner review|this preview|Switches panel|lorem ipsum|placeholder/i,
  'a payment key value':/rzp_(?:test|live)_[A-Za-z0-9]{2,}/,'a receipt secret value':/r1\.[a-z0-9][a-z0-9_-]{0,31}\.[A-Za-z0-9_-]{43}/,
 };
 for(const [name,pattern] of Object.entries(forbidden))assert.doesNotMatch(text,pattern,name);
 // The modules themselves use no Object.hasOwn (older Safari), as the guide says.
 for(const file of FILES)assert.doesNotMatch(readFileSync(new URL('../'+file,import.meta.url),'utf8'),/Object\.hasOwn\(/,file);
});

test('B9 the bundle runs: free times, a checkout, the phone code, the lookup and the interest',{skip:SKIP},async()=>{
 delete globalThis.__owedFormat3;
 vm.runInThisContext(text,{filename:'owed-format-3-bundle.js'});
 const bundle=globalThis.__owedFormat3;
 delete globalThis.__owedFormat3;
 assert.equal(typeof bundle?.createFormat3Booking,'function');
 const engine=createEngine();
 const booking=bundle.createFormat3Booking({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 assert.equal((await booking.times({service_id:SERVICE_ID,from:TODAY,days:3})).days.length,3);
 const done=await booking.checkout(FORM);
 assert.equal(done.kind,'direct');booking.settle(done.credential);
 const error=await booking.checkout({...FORM,full_name:'N'}).catch(value=>value);
 assert.ok(error instanceof bundle.Format3Error && error.code==='invalid_request' && error.fields.join()==='full_name');
 const code=bundle.createPhoneCode({fetcher:engine.fetcher});
 assert.equal((await code.start({phone:FORM.phone,language:'en',turnstile_token:null})).code,'code_sent');
 assert.equal((await bundle.createLookup({fetcher:engine.fetcher}).list({full_name:FORM.full_name,phone:FORM.phone})).items.length,1);
 const sender=bundle.createInterestSender({installation_id:INSTALLATION,environment:ENVIRONMENT,storage:memoryStorage(),fetcher:engine.fetcher});
 assert.equal((await sender.send({teacher_id:'tara',offer_id:null,name:'Nila Varma',phone:FORM.phone,email:null,topics:[],note:'',
  consent:true,language:'en',turnstile_token:null})).state,'received');
});
