// Chunk 04 D1: the JavaScript half of the shared cases (`tests/fixtures/surfaces/vectors.json`, also read by
// `tests/test_surfaces_split.py`). `classify` matches the application's; `classifyPrebuilt` adds the page addresses for
// websites with prebuilt page variants (routing.mjs, the React bindings).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {classify,classifyPrebuilt} from '../hosting/surface-policy.mjs';

const vectors=JSON.parse(readFileSync(new URL('./fixtures/surfaces/vectors.json',import.meta.url)));
const answer=(classifier,path)=>{try{return classifier(path,vectors.surfaces);}catch(error){
 assert.equal(error.message,'invalid_address');return 'invalid';}};

test('both classifiers answer every shared case',()=>{
 for(const [path,shared,prebuilt] of vectors.cases){
  assert.equal(answer(classify,path),shared,path);
  assert.equal(answer(classifyPrebuilt,path),prebuilt,path);
 }
});

test('a declared surface never reopens a page address on a prebuilt website, and only a protected one outranks it',()=>{
 const surfaces=[{path:'/booking/staff',class:'company'},{path:'/book/notes',class:'enquiry'}];
 assert.equal(classifyPrebuilt('/booking/staff',surfaces),'booking');
 assert.equal(classifyPrebuilt('/book/notes/one',surfaces),'booking');
 assert.equal(classify('/book/notes/one',surfaces),'enquiry');
 assert.equal(classifyPrebuilt('/api/plug/v1/x',surfaces),'private');
});
