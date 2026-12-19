import json
from pathlib import Path

import pytest

from server.delegation_store import DelegationStore
from server.main import create_server
from server.session_store import SessionStore
from server.routing_policy import load_settings, save_settings
from server.delegate_cli import effective_selection, _resolve_settings_route


def rollout(root, sid="native", running=False):
    path = root / ("rollout-"+sid+".jsonl")
    root.mkdir(exist_ok=True)
    records = []
    def add(kind, **body):
        records.append(json.dumps(dict(timestamp="2026-12-19T00:00:00Z",type=kind,payload=body),ensure_ascii=False))
    add("session_meta",id=sid,originator="Codex Desktop",cwd=str(root/"项目"))
    for n in range(3):
        tid = str(n)
        add("turn_context",turn_id=tid,model="example",effort="high")
        add("event_msg",type="task_started",turn_id=tid)
        add("event_msg",type="item_completed",turn_id=tid,item=dict(id="u",type="UserMessage",content=[{"type":"input_text","text":"问题🚀"*5000}]))
        add("event_msg",type="item_completed",turn_id=tid,item=dict(id="cmd",type="CommandExecution",
            command="echo test",aggregated_output="输出"*4000+"END"))
        if n<2 or not running:
            add("event_msg",type="task_complete",turn_id=tid,last_agent_message="答案"+("中"*51000 if n==2 else "ok"))
    path.write_text("\n".join(records)+"\n",encoding="utf8")
    return path


def test_offset_index_search_and_chunk_roundtrip(tmp_path):
    root=tmp_path/"sessions"
    data=tmp_path/"data"
    path=rollout(root)
    def store():
        return SessionStore(sessions_dir=root,delegation_store=DelegationStore(data))
    first=store()
    original,rev=first.page("native",2,0)
    assert len(original.turns[-1].prompt)==15000
    second=store()
    assert second.page("native",2,0)==(original,rev)
    assert not second._states_by_path
    assert not second.poll_session_delta("native",original.cursor,after_meta_ts=rev)[0].changed
    assert second.page("native",2,3)[0].turns[-1].turn_id=="1"
    assert not second._states_by_path
    server=create_server(sessions_dir=root,data_dir=data,warmup=False)
    tools={t.name:t.fn for t in server._tool_manager.list_tools()}
    result=tools["review_get_session_detail"](session_id="native",turn_limit=12,lightweight=True).structured_content
    assert len(json.dumps(result,ensure_ascii=False).encode())<512*1024
    assert result["detail"]["turns"][-1]["preview_only"]
    rebuilt=tools["review_get_session_detail"](session_id="native",turn_limit=12,lightweight=True,rebuild=True)
    assert rebuilt.structured_content==result
    result_text=""
    pos=0
    while True:
        chunk=tools["review_read_turn"]("native",3,"2",rev,pos).structured_content
        result_text+=chunk["part"]
        pos=chunk["next"]
        if not pos:
            break
    turn=json.loads(result_text)
    assert turn["commands"][0]["output_preview"].endswith("END")
    assert turn["assistant_messages"][-1]["text"]=="答案"+"中"*51000
    assert second.list_sessions(query="source:native model:example project:项目 after:2026-12-18 status:completed in:body 答案")
    assert not second.list_sessions(query="source:mixed")
    assert not second.list_sessions(query="in:body 输出输出")
    with path.open("ab") as f:
        f.write(b'{"type":"event_msg"')
    with pytest.raises(ValueError):
        second.expand("native",3,"2",rev)
    error=tools["review_send_followup"]("native","test").structured_content
    assert error["busy"] and not error["started"]


def test_global_activity_uses_one_catalog_and_ignores_filters(tmp_path,monkeypatch):
    root=tmp_path/"sessions"
    rollout(root,"a",True)
    rollout(root,"b")
    s=SessionStore(sessions_dir=root,delegation_store=DelegationStore(tmp_path/"data"))
    calls=[]
    scan=s._catalog
    def count():
        calls.append(1)
        return scan()
    monkeypatch.setattr(s,"_catalog",count)
    rows,_,ids=s.listing(query="never-matches",limit=1,archived=True)
    assert rows==[] and ids==["a"] and len(calls)==1


def test_weekly_migration_and_boundaries(tmp_path):
    (tmp_path/"settings.json").write_text('{"quota_warn_7d":27}',encoding="utf8")
    assert load_settings(tmp_path).quota_guard_7d==27
    saved=save_settings(tmp_path,quota_warn_7d=90,quota_warn_5h=5,quota_guardrail_threshold_pct=90)
    assert saved.quota_guard_7d==27 and saved==load_settings(tmp_path)
    with pytest.raises(ValueError):
        save_settings(tmp_path,quota_guard_7d=91)
    settings=save_settings(tmp_path,weekly_guardrail=True)
    route=_resolve_settings_route(settings,"silent_best","standard","read-only")
    for period,n in [(300,90),(10080,27)]:
        q={"codex":{"primary":{"window_minutes":period,"remaining_percent":n}}}
        selection=effective_selection(settings,route,"prior",None,"read-only",[],[],previous=True,quota=q)
        assert selection[0]==settings.default_model
        assert effective_selection(settings,route,"prior",None,"read-only",[],[],quota=q)[0]=="prior"


def test_preview_uses_stored_settings_and_tier(tmp_path):
    save_settings(tmp_path,default_model="base",escalation_model="upgrade")
    srv=create_server(sessions_dir=tmp_path/"sessions",data_dir=tmp_path,warmup=False)
    tool=next(t.fn for t in srv._tool_manager.list_tools() if t.name=="review_preview_route")
    plan=tool(task_tier="complex").structured_content
    assert plan["confirm"] and plan["upgrade"]=="upgrade"
    assert tool(model="prior",previous_model=True).structured_content["model"]=="prior"
