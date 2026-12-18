// The OFF boundary's remaining refusals and its plain shapes: chunks Vite writes without import lists or metadata,
// a public folder that is itself a link or holds something that is not a file, and the one generated public file.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,mkdirSync,writeFileSync,symlinkSync,rmSync} from 'node:fs';
import {createServer} from 'node:net';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {bundleSurfaces,publicFiles,writeSurfaceManifest} from '../tools/build/surfaces.mjs';

const bare=(fileName,module,extra={})=>({type:'chunk',fileName,isEntry:false,...(module?{modules:{[module]:{}}}:{}),...extra});

test('chunks without import lists, module maps or Vite metadata are walked as having none',()=>{
 const bundle={'assets/site.js':bare('assets/site.js','/site/src/App.jsx',{isEntry:true,dynamicImports:['assets/booking.js','assets/empty.js']}),
  'assets/booking.js':bare('assets/booking.js','/site/src/Booking.jsx'),'assets/empty.js':bare('assets/empty.js',null),
  'index.html':{type:'asset',fileName:'index.html',source:'<!doctype html>'}};
 const result=bundleSurfaces(bundle,['/site/src/Booking.jsx']);
 assert.deepEqual(result.assets,{'/assets/site.js':'general','/assets/booking.js':'booking','/assets/empty.js':'general'});
 for(const modules of [[],'/site/src/Booking.jsx',['/site/src/Booking.jsx','/site/src/Booking.jsx']])
  assert.throws(()=>bundleSurfaces(bundle,modules),/Explicit exclusive booking modules are required/);
});

test('a public folder that is a link, or holds a socket, is refused',async()=>{
 const root=mkdtempSync(join(tmpdir(),'abs-public-edges-'));
 try{
  const real=join(root,'real');mkdirSync(real);writeFileSync(join(real,'guide.pdf'),'synthetic guide');
  symlinkSync(real,join(root,'linked'));
  assert.throws(()=>publicFiles(join(root,'linked')),/Public asset links are forbidden/);
  assert.deepEqual(publicFiles(real),['/guide.pdf']);
  const server=createServer();await new Promise(resolve=>server.listen(join(real,'socket'),resolve));
  try{assert.throws(()=>publicFiles(real),/Unexpected public asset type/);}
  finally{await new Promise(resolve=>server.close(resolve));}
 }finally{rmSync(root,{recursive:true,force:true});}
});

test('only the sitemap may be generated, and a file that is not served stays out of the manifest',()=>{
 const root=mkdtempSync(join(tmpdir(),'abs-public-generated-'));
 try{
  const dist=join(root,'dist'),publicDirectory=join(root,'public');mkdirSync(dist);mkdirSync(publicDirectory);
  for(const name of ['sitemap.xml','robots.txt','old-notes.txt'])writeFileSync(join(publicDirectory,name),'synthetic '+name);
  writeFileSync(join(dist,'appointment-bundle-surfaces.json'),JSON.stringify({assets:{'/assets/site.js':'general'}}));
  const input={dist,publicDirectory,project:{installation_id:'891d05ec-8ab2-4a87-b537-1c30f2b694b6'},publicPaths:['/'],
   bookingPaths:['/booking'],backendPaths:[],publicAssets:{'/sitemap.xml':'generated','/robots.txt':'general','/old-notes.txt':'not-served'}};
  assert.deepEqual(writeSurfaceManifest(input).assets,{'/assets/site.js':'general','/robots.txt':'general'});
  assert.throws(()=>writeSurfaceManifest({...input,publicAssets:{...input.publicAssets,'/robots.txt':'generated'}}),
   /Only the declared sitemap is replaced by generated display variants/);
 }finally{rmSync(root,{recursive:true,force:true});}
});
