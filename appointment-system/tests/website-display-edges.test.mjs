// The display proof's own refusals and its command line: a website outside its project, a linked project, a missing
// file, a mode that is not true or false, and the loopback server started, switched and stopped from the command line.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawn,spawnSync} from 'node:child_process';
import {mkdtempSync,mkdirSync,cpSync,writeFileSync,rmSync,symlinkSync} from 'node:fs';
import {createInterface} from 'node:readline';
import {tmpdir} from 'node:os';
import {resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {displayProof} from '../tools/checks/website-display.mjs';

const packageRoot=fileURLToPath(new URL('../',import.meta.url)),tool=resolve(packageRoot,'tools/checks/website-display.mjs');

function project(){
 const root=mkdtempSync(resolve(tmpdir(),'abs-display-edges-'));
 mkdirSync(resolve(root,'appointment-settings'));mkdirSync(resolve(root,'dist'),{recursive:true});
 for(const shelf of ['hosting','worker','contracts'])cpSync(resolve(packageRoot,shelf),resolve(root,'appointment-system',shelf),{recursive:true});
 const facts={installation_id:'891d05ec-8ab2-4a87-b537-1c30f2b694b6',project_id:'display-fixture',environment:'test',
  origin:'https://practice.example.test',aliases:[],worker:{origin:'https://worker.example.test'},surfaces:[{path:'/',class:'general'}]};
 writeFileSync(resolve(root,'appointment-settings/project.json'),JSON.stringify(facts));
 writeFileSync(resolve(root,'dist/appointment-surface-manifest.json'),JSON.stringify({version:1,installation_id:facts.installation_id,
  public_paths:['/'],booking_paths:['/booking'],backend_paths:[],assets:{'/mark.svg':'general','/gone.svg':'general'}}));
 writeFileSync(resolve(root,'dist/mark.svg'),'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>');
 return root;
}

test('the website must sit inside its own project and neither may be a link',async()=>{
 const root=project(),other=mkdtempSync(resolve(tmpdir(),'abs-display-other-'));
 try{
  await assert.rejects(displayProof(root,other),/Website must be inside its own project/);
  symlinkSync(root,resolve(other,'linked'));
  await assert.rejects(displayProof(resolve(other,'linked'),resolve(other,'linked')),/Proof target links are forbidden/);
 }finally{rmSync(root,{recursive:true,force:true});rmSync(other,{recursive:true,force:true});}
});

test('a declared file that is missing is not found, HEAD carries no body, and the mode is only true or false',async()=>{
 const root=project(),proof=await displayProof(root,root);
 try{
  const missing=await fetch(proof.origin+'/gone.svg');assert.equal(missing.status,404);assert.equal(await missing.text(),'Page not found');
  const head=await fetch(proof.origin+'/mark.svg',{method:'HEAD'});assert.equal(head.status,200);assert.equal(await head.text(),'');
  for(const value of ['on',1,null])assert.throws(()=>proof.setEnabled(value),/Boolean mode required/);
  assert.equal(proof.state().enabled,false);
 }finally{await proof.close();rmSync(root,{recursive:true,force:true});}
});

test('the command line needs its flag and both folders',()=>{
 for(const args of [[],['--isolated-display-proof'],['--other',packageRoot,packageRoot]]){
  const result=spawnSync(process.execPath,[tool,...args],{encoding:'utf8',timeout:20000});
  assert.notEqual(result.status,0,args.join(' '));assert.match(result.stderr,/Use --isolated-display-proof PROJECT_ROOT SITE_ROOT/);
 }
});

test('from the command line the loopback proof starts OFF, switches on and off, and stops on request',async()=>{
 const root=project(),child=spawn(process.execPath,[tool,'--isolated-display-proof',root,root],{stdio:['pipe','pipe','inherit']});
 try{
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const started=JSON.parse((await lines.next()).value);
  assert.equal(started.status,'loopback-display-only');assert.equal(started.enabled,false);assert.match(started.origin,/^http:\/\/127\.0\.0\.1:\d+$/);
  assert.equal((await fetch(started.origin+'/mark.svg')).status,200);
  child.stdin.write('maybe\non\n');assert.deepEqual(JSON.parse((await lines.next()).value),{enabled:true,reads:0});
  child.stdin.write('off\n');assert.equal(JSON.parse((await lines.next()).value).enabled,false);
  const exited=new Promise(resolve=>child.once('exit',(code,signal)=>resolve({code,signal})));
  child.kill('SIGTERM');assert.deepEqual(await exited,{code:0,signal:null});
 }finally{if(child.exitCode===null)child.kill('SIGKILL');rmSync(root,{recursive:true,force:true});}
});
