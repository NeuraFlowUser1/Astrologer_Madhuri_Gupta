// Run from the frontend folder: node --test tests/hosting-safety.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
const site=resolve(import.meta.dirname,'../..');
const read=path=>readFileSync(resolve(site,path),'utf8');

test('every page and answer refuses to be shown inside another website',()=>{
 const rules=JSON.parse(read('vercel.json')).headers.filter(rule=>rule.source==='/(.*)');
 assert.equal(rules.length,1);
 const headers=Object.fromEntries(rules[0].headers.map(({key,value})=>[key.toLowerCase(),value]));
 assert.equal(headers['x-frame-options'],'DENY');
 assert.equal(headers['content-security-policy'],"frame-ancestors 'none'");
});

test('robots.txt names no retired or internal address and still keeps /api/ out',()=>{
 const text=read('frontend/public/robots.txt');
 const retired=[...JSON.parse(read('appointment-system/contracts/surfaces.json')).retired_prefixes,'/__booking_display'];
 const values=text.split('\n').filter(line=>/^(dis)?allow:/i.test(line)).map(line=>line.split(':').slice(1).join(':').trim().replace(/\/+$/,''));
 assert.deepEqual(values.filter(value=>retired.some(prefix=>value===prefix || value.startsWith(prefix+'/'))),[]);
 assert.match(text,/^Disallow: \/api\/$/m);
 assert.match(text,/^Sitemap: https:\/\/www\.sarsajyotishsansthan\.com\/sitemap\.xml$/m);
});

test('the policy pages speak for the practice and name no outside company',()=>{
 const text=read('frontend/src/pages/PolicyPage.jsx')+read('frontend/src/site/page-metadata.mjs');
 assert.doesNotMatch(text,/neura|agency/i);
 assert.match(text,/A technology partner that runs the website keeps a separate record copy for operation and recovery/);
 assert.match(text,/the technology partner that runs the website keeps a separate copy for operation and recovery/);
});
