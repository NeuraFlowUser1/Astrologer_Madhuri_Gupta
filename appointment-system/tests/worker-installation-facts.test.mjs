// The worker's declared installation: each fact is checked on its own, and the website address must be a bare https
// origin (plain http only for the local machine outside production).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {facts} from '../worker/installation.mjs';

const env={BOOKING_INSTALLATION_ID:'891d05ec-8ab2-4a87-b537-1c30f2b694b6',BOOKING_PROJECT_ID:'example-practice',
 BOOKING_ENVIRONMENT:'test',BOOKING_PUBLIC_ORIGIN:'https://practice.example.test'};

test('a complete declaration is returned as the worker reads it',()=>{
 assert.deepEqual(facts(env),{installation_id:env.BOOKING_INSTALLATION_ID,project:'example-practice',environment:'test',origin:'https://practice.example.test'});
 for(const origin of ['http://localhost:8787','http://127.0.0.1:8787'])
  assert.equal(facts({...env,BOOKING_ENVIRONMENT:'development',BOOKING_PUBLIC_ORIGIN:origin}).origin,origin);
});

test('every missing or malformed fact is refused as a configuration error',()=>{
 const broken=[{BOOKING_INSTALLATION_ID:undefined},{BOOKING_INSTALLATION_ID:'00000000-0000-0000-0000-000000000000'},
  {BOOKING_INSTALLATION_ID:'891D05EC-8AB2-4A87-B537-1C30F2B694B6'},{BOOKING_PROJECT_ID:undefined},{BOOKING_PROJECT_ID:'Example'},
  {BOOKING_PROJECT_ID:'-practice'},{BOOKING_ENVIRONMENT:'preview'},{BOOKING_PUBLIC_ORIGIN:undefined},{BOOKING_PUBLIC_ORIGIN:7},
  {BOOKING_PUBLIC_ORIGIN:'https://practice.example.test/ '},{BOOKING_PUBLIC_ORIGIN:'not a url'},{BOOKING_PUBLIC_ORIGIN:'practice'},
  {BOOKING_PUBLIC_ORIGIN:'https://practice.example.test/'},{BOOKING_PUBLIC_ORIGIN:'https://user:secret@practice.example.test'},
  {BOOKING_PUBLIC_ORIGIN:'https://practice.example.test/path'},{BOOKING_PUBLIC_ORIGIN:'https://practice.example.test?x=1'},
  {BOOKING_PUBLIC_ORIGIN:'https://practice.example.test#top'},{BOOKING_PUBLIC_ORIGIN:'http://practice.example.test'},
  {BOOKING_ENVIRONMENT:'production',BOOKING_PUBLIC_ORIGIN:'http://localhost:8787'},{BOOKING_PUBLIC_ORIGIN:'http://192.0.2.1'}];
 for(const change of broken)assert.throws(()=>facts({...env,...change}),/state_configuration/,JSON.stringify(change));
});
