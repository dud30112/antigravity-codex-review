import {test} from 'node:test';
import assert from 'node:assert/strict';
import {clearDrafts, draft, migrateDrafts, needsReview} from './src/drafts.ts';
import {projectKey} from './src/projects.ts';
import {dispatch, requestId} from './src/dispatch.ts';

function storage() {
  const map = new Map();
  Object.defineProperty(globalThis, 'localStorage', {configurable:true, value:{
    getItem: key => map.get(key) ?? null,
    setItem: (key,value) => map.set(key,value),
    removeItem: key => map.delete(key),
  }});
  return map;
}

test('old drafts survive switching, keep their base revision and require review after external turns', () => {
  const data = storage();
  data.set('review:35:draft:A','legacy');
  const a = draft('A');
  assert.equal(a.read(),'legacy');
  assert.ok(needsReview(a.get(),'v1'));
  const base = {text:'你好',revision:'v1',round:3,savedAt:Date.now()};
  assert.ok(a.save(base));
  assert.ok(!data.has(a.legacy));
  draft('B').write('independent','v2');
  assert.deepEqual(draft('A').get(),base);
  assert.ok(needsReview(draft('A').get(),'v2'));
  assert.ok(!needsReview(draft('A').get(),'v1'));
});

test('quota failure keeps the latest edit, and external deletion never falls back to stale memory', () => {
  const map = storage();
  const slot = draft('quota');
  slot.write('older');
  const set = localStorage.setItem;
  localStorage.setItem = () => { throw new Error('quota exceeded'); };
  assert.equal(slot.write('newer'),false);
  assert.equal(slot.read(),'newer');
  assert.equal(slot.volatile(),true);
  localStorage.setItem = set;
  slot.write('saved');
  assert.equal(slot.volatile(),false);
  map.delete(slot.key);
  assert.equal(slot.read(),'');
});

test('temporary IDs preserve unsent and pending records, project drafts and other sessions survive cleanup', () => {
  storage();
  const a = 'project:' + projectKey('D:/项目');
  const b = 'project:' + projectKey('E:/项目');
  draft(a).save({title:'标题',text:'草稿',revision:''});
  draft(b).write('另一份');
  draft('run-a').write('new input','older');
  draft('run-a',true).save({text:'pending',revision:'older',requestId:'receipt'});
  migrateDrafts('run-a','canonical');
  assert.equal(draft('run-a').read(),'');
  assert.equal(draft('canonical').get().revision,'older');
  assert.equal(draft('canonical',true).get().requestId,'receipt');
  clearDrafts('canonical');
  assert.equal(draft('canonical').read(),'');
  assert.equal(draft('canonical',true).read(),'');
  assert.equal(draft(a).get().title,'标题');
  assert.equal(draft(b).read(),'另一份');
});

test('lost launch receipt checks the same request id without dispatching twice', async () => {
  const calls = [];
  const bridge = {async callTool(name,args) {
    calls.push([name,args.request_id]);
    if (name === 'review_request_status') return {started:true,run_id:'task'};
    throw new Error('timeout');
  }};
  const id = requestId();
  assert.notEqual(id, requestId());
  const result = await dispatch(bridge,'review_create_session',{prompt:'P'},id);
  assert.equal(result.run_id,'task');
  assert.deepEqual(calls,[['review_create_session',id],['review_request_status',id]]);
});

test('an explicit rejection stays rejected, missing receipts stay unresolved', async () => {
  let count = 0;
  const busy = {async callTool() { count++; return {started:false,workspace_busy:true}; }};
  assert.ok((await dispatch(busy,'review_send_followup',{},requestId())).workspace_busy);
  assert.equal(count,1);
  const offline = {async callTool() { count++; throw new Error('lost'); }};
  assert.ok((await dispatch(offline,'review_send_followup',{},requestId())).uncertain);
  assert.equal(count,3);
});
