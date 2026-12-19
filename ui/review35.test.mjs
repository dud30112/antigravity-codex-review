import {test} from 'node:test';
import assert from 'node:assert/strict';
import {draft} from './src/drafts.ts';
import {projectKey} from './src/projects.ts';
test('offline drafts and pending sends are isolated by conversation',()=>{
  draft('甲',true).write('原文');
  draft('甲').write('新草稿🚀');
  draft('乙').write('another');
  assert.equal(draft('甲',true).read(),'原文');
  assert.equal(draft('甲').read(),'新草稿🚀');
  draft('甲').write('');
  assert.equal(draft('乙').read(),'another');
});
test('aliases respect full Windows paths and case-sensitive Linux paths',()=>{
  assert.equal(projectKey('D:/CST/项目/'),projectKey('d:\\cst\\项目'));
  assert.notEqual(projectKey('D:/CST/项目'),projectKey('E:/CST/项目'));
  assert.notEqual(projectKey('/Root/a'),projectKey('/root/a'));
});
