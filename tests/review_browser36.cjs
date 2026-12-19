// Run from the plugin directory with playwright-core and Chrome. All tools are mocked.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright-core');

function host() {
  const a = 'D:/项目/A', b = 'D:/项目/B';
  const make = (id, project, tree = false) => ({
    session_id: id, title: '会话 ' + id, project_name: project.slice(-1), project_dir: project,
    execution_dir: project + '/src', originator: tree ? 'Review' : 'Codex Desktop',
    isolation_mode: tree ? 'worktree' : 'read-only', is_delegated: tree,
    worktree_path: tree ? 'D:/trees/' + id : undefined,
    status: 'completed', round_count: 26, updated_at: new Date().toISOString(),
    command_count: 0, changed_file_count: 0,
  });
  const projects = [a,b].map(project_dir => ({project_name: project_dir.slice(-1), project_dir}));
  let rows = [make('A',a), make('B',b), make('C',b,true), make('D',b,true)];
  const settings = {
    ui_locale:'zh-CN', routing_mode:'ask', default_model:'base', escalation_model:'extra',
    quota_guardrail_enabled:true, quota_guardrail_threshold_pct:15, available_models:[],
  };
  const list = sessions => ({sessions,projects,settings,sessions_dir_exists:true,sessions_dir:'mock',running_ids:[]});
  localStorage.setItem('review:35:draft:A','旧版待核对草稿');
  window.calls = [];
  let delay = true;
  async function respond(name,args) {
    window.calls.push({name,args});
    switch (name) {
      case 'review_bootstrap': return list(rows);
      case 'review_list_sessions': {
        let visible = rows.filter(r => !args.project_dir || args.project_dir === r.project_dir);
        if (args.project_dir === b && delay) {
          delay = false;
          await new Promise(resolve => { window.releaseList = resolve; });
        }
        if (args.query?.includes('needle')) visible = visible.filter(r => r.session_id === 'B')
          .map(r => ({...r, match_round:2}));
        return list(visible);
      }
      case 'review_get_session_detail': {
        const summary = rows.find(r => r.session_id === args.session_id);
        if (!summary) return {found:false};
        const end = (args.before_round || 27)-1;
        const turns = Array.from({length:end}, (_,i) => ({
          turn_id:'t'+(i+1), round_index:i+1, status:'completed', prompt:'提问 '+(i+1),
          assistant_messages:[{phase:'final', text: i===1 ? '历史 needle 命中' : '测试回答'}],
          reasoning_summaries:[], commands:[], changed_files:[], command_count:0, changed_file_count:0,
        })).slice(-args.turn_limit);
        return {found:true, meta_ts:'rev-'+summary.session_id, detail:{
          summary, turns, cursor:10, total_commands:0,total_changed_files:0,all_changed_files:[],
        }};
      }
      case 'review_get_quota': return {codex:{available:true,plan_type:'plus',primary:{window_minutes:300,remaining_percent:80}}};
      case 'review_preview_route': return {model:'base',effort:'high',reason:'test'};
      case 'review_poll_session_delta': return {found:true,meta_ts:args.after_meta_ts,delta:{changed:false}};
      case 'review_send_followup': return {started:true,session_id:args.session_id};
      case 'review_prune_worktrees': return args.paths ? {removed:args.paths,errors:[]} : {
        errors:[],items:['dirty','running','unmerged','unknown','clean'].map(status => ({
          status,path:'D:/trees/'+status,changes:status==='dirty'?1:0,
        })),
      };
      case 'review_delete_session':
        rows = rows.filter(row => row.session_id !== args.session_id);
        return {ok:true,deleted:true};
      default: return {};
    }
  }
  window.addEventListener('message',async e => {
    const {id,method,params} = e.data || {};
    if(id === undefined || !method) return;
    const result = method === 'ui/initialize'
      ? {protocolVersion:params.protocolVersion,hostInfo:{name:'ReviewTest',version:'1'},hostCapabilities:{},
        hostContext:{theme:'light',locale:'zh-CN'}}
      : {content:[{type:'text',text:'ok'}],structuredContent:await respond(params.name,params.arguments || {})};
    e.source.postMessage({id,jsonrpc:'2.0',result},'*');
  });
}

async function test(page) {
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(5000);
  const ui = fs.readFileSync(process.env.UI_FILE || 'dist/index.html');
  await page.route('**/*', r => r.fulfill({contentType:'text/html; charset=utf-8',
    body:r.request().url().endsWith('/ui') ? ui :
      '<script>('+host.toString()+')()</script><iframe src="/ui" style="position:fixed;inset:0;width:100vw;height:100vh;border:0"></iframe>'}));
  await page.goto('https://review.test/');
  const f = page.frames()[1];
  const a = 'D:/项目/A', b = 'D:/项目/B';
  const calls = name => page.evaluate(n => window.calls.filter(c => c.name === n).map(c => c.args), name);
  const row = id => f.locator('.session-row').filter({hasText:'会话 '+id});
  const input = f.locator('.composer textarea');
  const send = f.locator('.composer-bar .btn-primary');
  const access = f.getByLabel('续聊权限');
  const project = f.getByLabel('全部项目');
  const modal = f.getByRole('dialog');
  const button = (root, name) => root.getByRole('button',{name,exact:true});
  const sendTool = 'review_send_followup';
  await button(f,'已核对').waitFor();
  assert.equal(await input.inputValue(),'旧版待核对草稿');
  assert(await send.isDisabled());
  await input.press('Control+Enter');
  assert.deepEqual(await calls(sendTool),[]);
  await button(f,'已核对').click();
  assert(await send.isEnabled());
  assert.equal(await access.inputValue(),'read-only');
  await access.selectOption('workspace-write');
  assert.equal(await modal.locator('.confirm-msg').innerText(),a+'/src');
  await button(modal,'取消').click();
  assert.equal(await access.inputValue(),'read-only');
  await access.selectOption('workspace-write');
  await button(modal,'确认').click();
  assert.equal(await access.inputValue(),'workspace-write');
  await send.click();
  await page.waitForFunction(n => window.calls.some(c => c.name===n),sendTool);
  const [sent] = await calls(sendTool);
  assert.equal(sent.prompt,'旧版待核对草稿');
  assert.equal(sent.expected_revision,'rev-A');
  assert.equal(sent.expected_workspace,a+'/src');
  assert.equal(sent.session_id,'A');
  assert.equal(sent.mode,'workspace-write');
  assert.equal(sent.confirm_write,true);
  assert.match(sent.request_id,/^[\da-f-]{36}$/);
  console.log('legacy draft review and explicit write confirmation OK');

  // Keep the old list visible while the new filter is pending. Reopening A under B must not dispatch.
  await input.fill('A 草稿');
  await project.selectOption(b);
  await input.waitFor({state:'detached'});
  await page.waitForFunction(() => !!window.releaseList);
  await row('A').click();
  await f.getByText(/会话不属于当前项目/).waitFor();
  assert.equal(await input.inputValue(),'A 草稿');
  assert(await send.isDisabled());
  await input.press('Control+Enter');
  await page.evaluate(() => window.releaseList());
  await row('A').waitFor({state:'detached'});
  await row('B').click();
  await f.locator('h2.dh-title',{hasText:'会话 B'}).waitFor();
  assert.equal(await input.inputValue(),'');
  assert.equal(await access.inputValue(),'read-only');
  assert.equal(await f.locator('.composer .destination').getAttribute('title'),b+'/src');
  assert.equal((await calls(sendTool)).length,1);
  console.log('cross-project stale target blocked OK');

  const newTask = button(f,'新建复核');
  await newTask.click();
  const workspace = modal.locator('input[list="saved-projects"]');
  const title = modal.getByPlaceholder('可选标题',{exact:false});
  const text = modal.locator('textarea');
  assert.equal(await workspace.inputValue(),b);
  await title.fill('B 标题');
  await text.fill('B 任务');
  await button(modal,'工作区写入').click();
  await workspace.fill(a);
  assert.equal(await text.inputValue(),'');
  assert.equal(await title.inputValue(),'');
  assert.equal(await modal.locator('.filter-pills .active').innerText(),'只读复核');
  await text.fill('A 任务');
  await button(modal,'取消').click();
  await newTask.click();
  assert.equal(await title.inputValue(),'B 标题');
  assert.equal(await text.inputValue(),'B 任务');
  await workspace.fill(a);
  assert.equal(await text.inputValue(),'A 任务');
  await button(modal,'取消').click();
  assert.deepEqual(await calls('review_create_session'),[]);
  console.log('per-project new session drafts and permission reset OK');

  const search = f.locator('.search-box input');
  await search.fill('in:body needle');
  await row('B').locator('.match-hit').waitFor();
  await row('B').click();
  await f.locator('#round-2.match-focus').waitFor();
  assert(await f.evaluate(() => !('highlights' in CSS) || CSS.highlights.get('review-match')?.size > 0));
  assert((await calls('review_get_session_detail')).some(c =>
    c.session_id==='B' && c.turn_limit===1 && c.before_round===3));
  assert((await calls('review_list_sessions')).some(c=>c.query.includes('needle') && /:\d+$/.test(c.query_token)));
  await search.fill('');
  await row('C').waitFor();
  console.log('remote search hit positioning and highlight OK');

  await button(f,'设置').click();
  await button(modal,'清理闲置 Worktree').click();
  const preview = modal.filter({has:f.locator('.btn-danger')});
  const checks = preview.getByRole('checkbox');
  await checks.last().waitFor();
  assert.equal(await checks.count(),5);
  assert.deepEqual(await checks.evaluateAll(xs=>xs.map(x=>[x.disabled,x.checked])),
    [[true,false],[true,false],[true,false],[true,false],[false,false]]);
  assert(await preview.locator('.btn-danger').isDisabled());
  await checks.last().check();
  await preview.locator('.btn-danger').click();
  await preview.waitFor({state:'detached'});
  assert.deepEqual(await calls('review_prune_worktrees'),[{}, {paths:['D:/trees/clean']}]);
  await button(modal,'取消').click();
  for (const [id,remove] of [['C',false],['D',true]]) {
    await row(id).click();
    await f.locator('h2.dh-title',{hasText:'会话 '+id}).waitFor();
    await button(f.locator('.dh-actions'),'删除').click();
    const options = modal.getByRole('checkbox');
    assert.equal(await options.count(),2);
    assert(!(await options.first().isChecked()) && !(await options.last().isChecked()));
    if (remove) await options.first().check();
    await button(modal,'确认').click();
    await row(id).waitFor({state:'detached'});
    await page.waitForFunction(sid => window.calls.some(c => c.name==='review_delete_session' &&
      c.args.session_id===sid),id);
  }
  assert.deepEqual(await calls('review_delete_session'),[
    {session_id:'C',remove_worktree:false,remove_outputs:false},
    {session_id:'D',remove_worktree:true,remove_outputs:false},
  ]);
  assert.deepEqual(errors,[]);
  console.log('worktree preview and independent deletion options OK');
}

(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try { await test(await browser.newPage({viewport:{width:1220,height:900}})); }
  finally { await browser.close(); }
})().catch(e => {console.error(e); process.exitCode=1;});
