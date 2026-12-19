const {chromium}=require('playwright-core');
const fs=require("fs");
const assert=require('node:assert/strict');
(async()=>{
const browser=await chromium.launch({channel:'chrome',headless:true});
try {
const page=await browser.newPage({viewport:{width:1040,height:800}});
page.setDefaultTimeout(3500);
const errors=[];page.on("pageerror",e=>errors.push(e.message));
page.on('console',msg=>{if(msg.type()==='error') console.log(msg.text().slice(0,100))});
await page.route('https://orbit.test/**', r=>r.fulfill({contentType:'text/html; charset=utf-8',body:r.request().url().endsWith('ui')?fs.readFileSync(process.env.UI_FILE||'dist/index.html'):('<script>('+host.toString()+')()</script><iframe src="/ui" style="width:100vw;height:100vh;position:fixed;inset:0;border:0"></iframe>')}));
function host(){
const summary={session_id:'s',title:'测试任务',project_name:'Orbit',project_dir:'D:/项目/中文目录',isolation_mode:'workspace-write',is_delegated:true,status:'completed',round_count:1,updated_at:new Date().toISOString(),command_count:0,changed_file_count:0};
const list={sessions:[summary],projects:[],sessions_dir_exists:true,sessions_dir:'test'};
const settings={ui_locale:'zh-CN',routing_mode:'ask',default_model:'default',escalation_model:'extra',quota_guardrail_enabled:true,quota_guardrail_threshold_pct:15,sync_codex_desktop_sqlite:true,available_models:[]};
const responses={review_bootstrap:{...list,settings},review_list_sessions:list,
  review_get_quota:{codex:{available:true,plan_type:"pro",primary:{window_minutes:10080,remaining_percent:61},source:"app_server"}},
  review_get_session_detail:{found:true,detail:{summary,turns:[{turn_id:'1',round_index:1,status:'completed',prompt:'test',
    assistant_messages:[{text:'中文🚀',phase:'final'}],commands:[],changed_files:[],reasoning_summaries:[],command_count:0,changed_file_count:0}],
    total_commands:0,total_changed_files:0,all_changed_files:[]}}};
const a=summary,b={...summary,session_id:'b',title:'会话 B'};
list.sessions=[a,b];responses.review_bootstrap.sessions=[a,b];
settings.available_models=[{slug:'sol',efforts:['high']}];
responses.review_preview_route={model:'sol',effort:'high',reason:'previous'};
let fail=true;
window.addEventListener("message",async e=>{
const {method,params,id}=e.data;
if(params?.name==='review_get_session_detail'){
const d=responses.review_get_session_detail.detail;
d.summary=params.arguments.session_id==='b'?b:a;
d.summary.model='sol';d.summary.reasoning_effort='high';
if(fail){fail=false;e.source.postMessage({id,jsonrpc:"2.0",result:{content:[],structuredContent:{found:false}}},"*");return;}
const end=(params.arguments.before_round||27)-1;
d.summary.originator="Codex Desktop";d.summary.round_count=26;
d.rollout_path='C:/test/rollout-abc.jsonl';d.path_source='sqlite';d.candidate_count=2;
const base=d.turns[0];
d.turns=Array.from({length:end},(_,i)=>({...base,deferred:true,turn_id:'id'+i,round_index:i+1,compacted:i===25})).slice(-params.arguments.turn_limit);
responses.review_get_session_detail.meta_ts='rev';
}
if(params?.name==='review_poll_session_delta') responses.review_poll_session_delta={found:true,meta_ts:'rev',delta:{changed:false}};
if(params?.name==='review_send_followup'){
window.req=params.arguments; await new Promise(r=>setTimeout(r,520));
responses.review_send_followup={started:false,error:'conflict'};
}
if(params?.name==='review_read_turn'){
responses.review_read_turn={part:JSON.stringify({...responses.review_get_session_detail.detail.turns[0],turn_id:params.arguments.turn_id,round_index:params.arguments.number,assistant_messages:[{phase:'final',text:'完整记录'}],deferred:false}),next:0};
}
if(id===undefined||!method)return;
const result=method==="ui/initialize"?{protocolVersion:params.protocolVersion,hostInfo:{name:'OrbitTest',version:'1'},hostCapabilities:{},hostContext:{theme:'light',locale:'zh-CN'}}:{content:[{type:'text',text:'ok'}],structuredContent:params.arguments?.action==='preview'?{token:'preview',lines:['移出分组']}:responses[params.name]||{}};
e.source.postMessage({id,jsonrpc:"2.0",result},"*");
});
}
try{
await page.goto('https://orbit.test/');
const f=page.frames()[1];

await f.waitForSelector('.session-row');

await f.locator('.detail-empty button').first().waitFor();
await f.evaluate(()=>window.dispatchEvent(new Event('focus')));
await f.locator('.detail-head').waitFor();
await f.locator('.route-hint').getByText(/sol/).waitFor();
await f.locator('.turn-section .fold-chip').last().click();
await f.locator('.turn-section').getByText('完整记录',{exact:true}).first().waitFor();
const input=f.locator('.composer textarea');
await input.fill('draft A');
await f.locator('.composer-bar .btn-primary').click();
await input.fill('new draft 🚀');
await page.waitForFunction(()=>window.req);
assert.equal(await page.evaluate(()=>window.req.model),'sol');
assert.equal(await page.evaluate(()=>window.req.reasoning_effort),'high');
await f.getByText('恢复待核对消息').click();
assert.equal(await input.inputValue(),'new draft 🚀\n\ndraft A');
await input.fill('send two');
await f.locator('.composer-bar .btn-primary').click();
await f.locator('.session-row').filter({hasText:'会话 B'}).click();
await input.fill('B content');
await page.waitForTimeout(750);
assert.equal(await input.inputValue(),'B content');
assert.equal(await f.locator('h2.dh-title').innerText(),'会话 B');
await f.locator('.session-row').filter({hasText:'测试任务'}).click();
await f.getByText('恢复待核对消息').click();
assert.equal(await input.inputValue(),'send two');
await f.getByText('清空草稿').click();
await f.getByText('只看问答').click();
await f.getByText('全部折叠').click();
await f.locator('.reading-bar select').selectOption('18');
await f.locator('.quota-pill').click();
await f.locator('dialog[open]').getByText('关闭').click();
console.log('snapshot retry, expansion, inheritance, recovery, switching and reading OK');
for(const width of [380,320,740,1280]){
 await page.setViewportSize({width,height:800});
 await page.waitForTimeout(150);
 const sizes=await f.evaluate(()=>['body','.topbar','.dh-actions','.composer','.detail-head','.turns-scroll'].map(s=>{const e=document.querySelector(s);return [s,e.scrollWidth-e.clientWidth]}));
 console.log(width,sizes);
 assert(sizes.every(([,delta])=>delta<=1));
}
assert.deepEqual(errors,[]);console.log('UI OK')
}catch(e){console.log(errors);throw e}
}finally{await browser.close()}
})().catch(e=>{console.error(e.message.slice(0,600));process.exitCode=1})
