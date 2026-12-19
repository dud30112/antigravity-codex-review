"""Cross-tool regression cases with isolated stores and simulated process failures."""
import asyncio
import json
import os
import uuid
from unittest.mock import Mock

import pytest

from server.delegation_store import DelegationStore
from server.execution import process_identity
from server.main import create_server
from server.process_control import cancel_delegation


def test_failure_retains_slot_and_refuses_recycled_pid(tmp_path, monkeypatch):
    store = DelegationStore(tmp_path)
    store.start_round(run_id="run-1", prompt="x", workspace_dir=str(tmp_path), isolation_mode="workspace-write")
    store.update_round("run-1", child_pid=999999, status="running")
    assert process_identity(os.getpid())
    monkeypatch.setattr("server.process_control.is_process_alive", lambda pid: pid == 999999)
    monkeypatch.setattr("server.process_control.process_identity", lambda pid: "original")
    kill = Mock(return_value=False)
    monkeypatch.setattr("server.process_control.terminate_process_tree", kill)
    result = cancel_delegation(store, run_id="run-1")
    kill.assert_not_called()
    assert not result.cancelled
    rec = store.get_by_run_id("run-1")
    assert rec.rounds[0].status == "stop_failed" and not rec.rounds[0].ended_at
    rec.rounds[0].child_identity = "original"
    store._save(rec)
    assert not cancel_delegation(store, run_id="run-1").cancelled
    kill.assert_called_once()
    assert store.get_by_run_id("run-1").rounds[0].status == "stop_failed"
    monkeypatch.setattr("server.process_control.is_process_alive", lambda pid: False)
    assert cancel_delegation(store, run_id="run-1").cancelled


@pytest.mark.parametrize("remove", [False, True])
def test_output_cleanup_requires_opt_in(tmp_path, remove):
    store = DelegationStore(tmp_path)
    store.outputs_dir.mkdir()
    output = store.outputs_dir / "log.md"
    output.write_text("saved")
    store.start_round(run_id="run-x", prompt="x", workspace_dir=str(tmp_path), isolation_mode="read-only")
    store.update_round("run-x", status="completed", full_output_path=str(output), ended=True)
    store.delete_record("run-x", remove_outputs=remove)
    assert output.exists() != remove


def test_workspace_guards_and_receipt(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    root.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    path = root / "rollout-native.jsonl"
    records = [
        ("session_meta", dict(id="native", cwd=str(tmp_path))),
        ("turn_context", dict(turn_id="turn", cwd=str(target), sandbox_policy={"type":"read-only"})),
        ("event_msg", dict(type="task_complete", turn_id="turn", last_agent_message="done")),
    ]
    path.write_text("".join(json.dumps(dict(type=k,payload=v))+chr(10) for k,v in records))
    data = tmp_path / "data"
    srv = create_server(sessions_dir=root, data_dir=data)
    def call(name, **kw):
        return asyncio.run(srv.call_tool("review_"+name,kw)).structured_content
    monkeypatch.setattr("server.main.subprocess.Popen", spawn := Mock())
    base = dict(session_id="native", prompt="test", mode="workspace-write", request_id=str(uuid.uuid4()))
    assert not call("send_followup", **base)["started"]
    assert not call("send_followup", **base, expected_workspace=str(tmp_path),confirm_write=True)["started"]
    spawn.assert_not_called()
    result = call("send_followup", **base, expected_workspace=str(target),confirm_write=True)
    assert result["started"]
    cmd = spawn.call_args.args[0]
    assert cmd[cmd.index("--cwd")+1] == str(target)
    assert cmd[cmd.index("--mode")+1] == "workspace-write"
    assert call("request_status", request_id=base["request_id"])["run_id"] == result["run_id"]
    assert call("send_followup", **base, confirm_write=True)["run_id"] == result["run_id"]
    assert call("create_session", workspace_dir=str(target), prompt="other")["workspace_busy"]
    assert call("workspace_status", workspace_dir=str(target))["busy"]
    spawn.assert_called_once()
    assert call("create_session",workspace_dir=str(target),prompt="read",mode="read-only")["warning"]


def test_superseded_search(tmp_path):
    srv = create_server(sessions_dir=tmp_path/"sessions", data_dir=tmp_path/"data")
    async def run():
        await srv.call_tool("review_list_sessions", {"query_token":"a:2"})
        stale = await srv.call_tool("review_list_sessions", {"query_token":"a:1"})
        assert stale.structured_content["cancelled"]
    asyncio.run(run())


def test_missing_tree_never_recreated_on_resume(tmp_path, monkeypatch):
    store = DelegationStore(tmp_path / "data")
    store.start_round(run_id="run-removed", session_id="task", workspace_dir=str(tmp_path),
                      prompt="first", isolation_mode="worktree", worktree_path=str(tmp_path / "missing"))
    store.update_round("run-removed", status="completed", ended=True)
    srv = create_server(sessions_dir=tmp_path/"sessions", data_dir=store.data_dir)
    monkeypatch.setattr("server.main.subprocess.Popen", spawn := Mock())
    res = asyncio.run(srv.call_tool("review_send_followup", {"session_id":"task", "prompt":"resume"}))
    assert not res.structured_content["started"] and "工作树" in res.structured_content["error"]
    spawn.assert_not_called()


def test_new_desktop_turn_supersedes_delegated_permissions(tmp_path):
    from server.models import SessionSummary
    from server.session_store import _merge_summary_with_delegation
    store = DelegationStore(tmp_path / "data")
    store.start_round(run_id="run-old", session_id="task", workspace_dir=str(tmp_path),
                      prompt="first", isolation_mode="workspace-write")
    rec = store.update_round("run-old", status="completed", ended=True)
    newer = SessionSummary(session_id="task", title="new", task_started_at="2099-01-01T11:11:11Z",
                           originator="Codex Desktop", project_name="test", project_dir=str(tmp_path),
                           execution_dir=str(tmp_path/"child"), isolation_mode="read-only")
    merged = _merge_summary_with_delegation(newer,rec,2)
    assert merged.isolation_mode == "read-only" and merged.execution_dir == str(tmp_path/"child")
