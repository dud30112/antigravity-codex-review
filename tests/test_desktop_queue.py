"""Cross-process dispatch tests use a fake RPC peer and a private Codex home."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest

from server import delegate_cli as cli, desktop_queue as queue
from server.delegation_store import DelegationStore
from server.execution import request_run_id
from server.main import create_server
from server.models import DesktopReceipt, TurnDetail
from server.process_control import cancel_delegation
from server.session_store import SessionStore, _merge_turns_with_delegation, _synthetic_summary_from_delegation


@pytest.fixture
def setup(tmp_path, monkeypatch):
    sid = str(uuid.uuid4())
    home = tmp_path / "codex"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.delenv("CODEX_REVIEW_SESSIONS_DIR", raising=False)
    monkeypatch.delenv("CODEX_REVIEW_SNAPSHOT", raising=False)
    path = home / "sessions" / f"rollout-2026-12-29T12-25-24-{sid}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"type": "session_meta", "payload": {"id": sid, "cwd": str(tmp_path)}}) + "\n")
    model, effort = "gpt-6.3-astra", "medium"
    policy = {"type": "managed", "network": "restricted",
              "file_system": {"type": "restricted", "entries": [{"access": "read"}]}}
    with closing(sqlite3.connect(home / "state_5.sqlite")) as db:
        db.execute("CREATE TABLE threads(id, archived, model, reasoning_effort, sandbox_policy, approval_mode, cwd, rollout_path)")
        db.execute("INSERT INTO threads VALUES (?,0,?,?,?,'on-request',?,?)",
                   (sid, model, effort, json.dumps(policy), str(tmp_path), str(path)))
        db.commit()
    store = DelegationStore(tmp_path / "data")
    def prior(run):
        store.start_round(run_id=run, workspace_dir=str(tmp_path), prompt="previous",
                          isolation_mode="read-only", session_id=sid)
    prior("first")
    store.update_round("first", turn_id="first", status="completed", ended=True)
    prior("draft")
    store.update_round("draft", status="failed", error_code="thread_writer_busy", ended=True)
    env = SimpleNamespace(home=home, path=path, sid=sid, store=store, calls=[], attempts=[],
                          model=model, effort=effort, pending=[], client_id=None,
                          info=dict(id=sid, model=model, reasoningEffort=effort, cwd=str(tmp_path),
                                    path=str(path), modelProvider="openai"), behavior="normal")

    def append(client, tid="mine", *, trigger="queue", terminal="task_complete"):
        events = [
            ("event_msg", dict(type="task_started", turn_id=tid, turn_attribution={"turn_trigger": trigger})),
            ("turn_context", dict(turn_id=tid, model=env.model, effort=env.effort, cwd=str(tmp_path),
                                  sandbox_policy={"type": "read-only"})),
            ("event_msg", dict(type="user_message", client_id=client)),
            ("event_msg", dict(type=terminal, turn_id=tid)),
        ]
        if env.behavior == "desktop":
            events[2] = ("event_msg", dict(type="item_completed", turn_id=tid,
                                          item=dict(type="UserMessage", client_id=client)))
        with path.open("a", encoding="utf-8") as fh:
            for kind, payload in events:
                fh.write(json.dumps(dict(type=kind, payload=payload)) + "\n")
    env.append = append

    class Peer:
        def __init__(self, *args, **kwargs):
            assert kwargs["codex_home"] == home

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def renew_deadline(self):
            pass

        def call(self, method, params):
            env.calls.append(method)
            assert params["threadId"] == sid
            if method == "thread/read":
                if env.behavior == "changed":
                    append("other")
                return {"thread": env.info}
            if method == "thread/queue/list":
                return {"data": env.pending}
            if method == "thread/turns/list":
                return {"data": [{"id": "mine", "status": "completed", "items": [
                    {"type": "userMessage", "clientId": "wrong" if env.behavior == "wrong" else env.client_id},
                    {"type": "agentMessage", "phase": "final_answer", "text": "reviewed"}]}]}
            if method == "thread/queue/add":
                env.client_id = params["clientUserMessageId"]
                assert "Gemini" in params["input"][0]["text"]
                assert set(params) == {"threadId", "clientUserMessageId", "input"}
                row = store.get_by_session_id(sid).rounds[-1]
                assert row.desktop.client_id == env.client_id and row.child_pid is None
                assert not cancel_delegation(store, session_id=sid).cancelled
                if env.behavior == "lost":
                    raise TimeoutError()
                append("other", "theirs")
                append(env.client_id, "direct", trigger="user")
                append(env.client_id, terminal="turn_aborted" if env.behavior == "abort" else "task_complete")
                return {"queuedSubmission": dict(id="receipt", **params)}
            raise AssertionError(method)

    def reject(**kwargs):
        env.attempts.append(kwargs["run_id"])
        return cli._Attempt(dict(session_id=sid, command_count=0, last_agent_message="",
                                 error="already has an active writer", changed_files=set()), 1, writer_busy=True)

    env.argv = ["--data-dir", str(store.data_dir), "--session-id", sid, "--prompt", "review",
                "--codex-bin", sys.executable, "--model", model, "--reasoning-effort", effort,
                "--mode", "read-only", "--timeout", "4"]

    def run(*flags):
        env.exit_code, result = cli.run_delegation(cli.parse_args([*env.argv, *flags]))
        return result

    monkeypatch.setattr(queue, "desktop_writer", lambda lock: (23, "start"))
    monkeypatch.setattr(queue, "_AppServerSession", Peer)
    monkeypatch.setattr(cli, "_run_codex_attempt", reject)
    monkeypatch.setattr(cli, "read_codex_model_catalog", lambda: [])
    monkeypatch.setattr(cli, "ensure_codex_project_and_bind", lambda *a, **kw: pytest.fail("Desktop sync"))
    env.run = run
    return env


@pytest.mark.parametrize("variant", ["normal", "desktop"])
def test_desktop_queue_matches_only_our_turn(setup, variant):
    env = setup
    env.behavior = variant
    out = env.run()
    assert out["dispatch"] == "desktop_queue" and out["queued_submission_id"] == "receipt"
    assert out["turn_id"] == "mine" and out["final_summary"] == "reviewed" and out["status"] == "completed"
    assert env.calls.count("thread/queue/add") == len(env.attempts) == 1
    record = env.store.get_by_session_id(env.sid)
    assert record.rounds[-1].turn_id == "mine" and record.rounds[1].error_code == "thread_writer_busy"
    merged = _merge_turns_with_delegation(
        [TurnDetail(turn_id=tid, round_index=i) for i, tid in enumerate(("first", "theirs", "mine"), 1)], record)
    assert [t.delegation_round for t in merged] == [1, None, 2, 3]
    assert merged[-1].turn_id == "mine"


@pytest.mark.parametrize(("flags", "reason"), [
    (("--model", "gpt-6.2-astra"), "模型不一致"),
    (("--reasoning-effort", "high"), "推理强度不一致"),
    (("--model", "gpt-6.2-astra", "--reasoning-effort", "high"), "模型和推理强度不一致"),
])
def test_mismatch_keeps_draft_without_sending(setup, flags, reason):
    out = setup.run(*flags)
    assert setup.exit_code == 0 and out["status"] == "awaiting_confirmation"
    assert out["requires_confirmation"] is True and out["queued"] is False
    assert out["message"] == out["error"] and out["status_label"] == "等待确认"
    assert out["session_id"] == setup.sid and out["dispatch"] == "desktop_preflight"
    assert not out["turn_id"] and not out["queued_submission_id"] and not out["final_summary"]
    assert out["error_code"] == "desktop_profile_mismatch"
    assert reason in out["error"] and "等待确认" in out["error"]
    assert flags[1] in out["error"] and "gpt-6.3-astra / medium" in out["error"]
    assert "thread/queue/add" not in setup.calls
    record = setup.store.get_by_session_id(setup.sid)
    assert record.rounds[-1].status == out["status"] and record.rounds[-1].ended_at
    assert record.rounds[-1].exit_code == 0 and not record.rounds[-1].waiting_for_writer
    assert record.rounds[-1].prompt == "review" and not record.rounds[-1].desktop
    sessions = SessionStore(delegation_store=setup.store)
    detail, _ = sessions.get_session_detail(setup.sid)
    for summary in (_synthetic_summary_from_delegation(record), detail.summary, sessions.list_sessions()[0]):
        assert summary.status == summary.activity == "awaiting_confirmation"
        assert not summary.active_run_id
    draft = detail.turns[-1]
    assert draft.status == "awaiting_confirmation" and detail.turns[-2].status == "aborted"
    assert (draft.model, draft.effort) == (out["requested_model"], out["requested_reasoning_effort"])
    assert (draft.desktop_model, draft.desktop_reasoning_effort) == (setup.model, setup.effort)
    assert not sessions.find_invalid_sessions()


def test_reserved_confirmation_cli_and_duplicate_receipts(setup, capsys):
    env = setup
    key = str(uuid.uuid4())
    rid = request_run_id(key)
    env.store.start_round(run_id=rid, session_id=env.sid, workspace_dir=env.info["cwd"],
                          prompt="review", isolation_mode="read-only", source_model="Codex Review")
    with pytest.raises(SystemExit) as exited:
        cli.main([*env.argv, "--run-id", rid, "--reasoning-effort", "high"])
    output = capsys.readouterr().out
    assert exited.value.code == 0 and len(output.splitlines()) == 1
    data = json.loads(output)
    assert data["status"] == "awaiting_confirmation" and data["status_label"] == "等待确认"
    assert data["error_code"] == "desktop_profile_mismatch" and data["queued"] is False
    server = create_server(sessions_dir=env.home / "sessions", data_dir=env.store.data_dir, write_pointer=False)
    for name, fields in [("review_request_status", {}),
                         ("review_send_followup", {"session_id": env.sid, "prompt": "review"})]:
        result = asyncio.run(server.call_tool(name, dict(request_id=key, **fields))).structured_content
        assert result["started"] is True and result["run_id"] == rid
        for field in ("status", "requires_confirmation", "queued", "message", "desktop_model", "requested_model"):
            assert result[field] == data[field]
    assert len(env.store.get_by_session_id(env.sid).rounds) == 3 and len(env.attempts) == 1
    assert "thread/queue/add" not in env.calls


def test_legacy_mismatch_still_needs_confirmation_without_rewriting_history(setup):
    env = setup
    env.store.update_round("draft", status="failed", error_code="desktop_profile_mismatch", ended=True)
    last = env.store.get_by_session_id(env.sid).rounds[-1]
    assert last.status == "failed" and last.result_status == "awaiting_confirmation"
    assert last.confirmation_fields()["queued"] is False
    detail, _ = SessionStore(delegation_store=env.store).get_session_detail(env.sid)
    assert detail.summary.activity == detail.turns[-1].status == "awaiting_confirmation"


def test_cancellation_wins_during_confirmation_save(setup, monkeypatch):
    original = DelegationStore.update_round
    def cancel_first(store, run_id, **kwargs):
        if kwargs.get("status") == "awaiting_confirmation":
            original(store, run_id, status="cancelled", error_summary="stopped", ended=True)
        return original(store, run_id, **kwargs)
    monkeypatch.setattr(DelegationStore, "update_round", cancel_first)
    out = setup.run("--reasoning-effort", "high")
    assert setup.exit_code != 0 and out["status"] == "cancelled" and not out.get("requires_confirmation")
    assert setup.store.get_by_session_id(setup.sid).rounds[-1].status == "cancelled"
    assert "thread/queue/add" not in setup.calls


def test_confirmation_does_not_block_or_mask_next_review(setup):
    setup.run("--reasoning-effort", "high")
    assert setup.run()["status"] == "completed"
    detail, _ = SessionStore(delegation_store=setup.store).get_session_detail(setup.sid)
    assert detail.summary.status == detail.summary.activity == "completed"
    assert detail.turns[-1].turn_id == "mine"
    assert detail.turns[-2].status == "awaiting_confirmation"
    assert setup.calls.count("thread/queue/add") == 1


@pytest.mark.parametrize("kind", ["changed", "directory", "provider", "busy", "writable", "missing"])
def test_unverified_never_queues(setup, kind):
    env = setup
    if kind == "directory":
        env.info["cwd"] = "elsewhere"
    if kind == "provider":
        env.info["modelProvider"] = "custom"
    if kind == "busy":
        env.pending.append({"id": "other"})
    if kind == "writable":
        with closing(sqlite3.connect(env.home / "state_5.sqlite")) as db:
            db.execute("UPDATE threads SET sandbox_policy=?", [json.dumps({"type": "workspace-write"})])
            db.commit()
    if kind == "missing":
        env.info.pop("reasoningEffort")
    env.behavior = kind
    out = env.run()
    assert out["error_code"] in {"thread_changed", "desktop_unverified"}
    assert env.exit_code == 1 and out["status"] == "failed" and not out.get("requires_confirmation")
    assert "thread/queue/add" not in env.calls


def test_lost_receipt_blocks_retry_and_recovers_on_late_completion(setup):
    env = setup
    env.behavior = "lost"
    out = env.run()
    assert out["status"] == "desktop_pending" and env.exit_code == 1 and not out.get("requires_confirmation")
    assert env.run()["error_code"] == "session_busy"
    assert len(env.attempts) == 1 and env.calls.count("thread/queue/add") == 1
    env.append(env.client_id)
    last = env.store.get_by_session_id(env.sid).rounds[-1]
    assert last.status == "completed" and last.turn_id == "mine" and last.error_summary is None


def test_profile_change_after_preflight_visible_in_result_and_panel(setup):
    setup.effort = "high"
    out = setup.run()
    assert out["reasoning_effort"] == "high" and out["requested_reasoning_effort"] == "medium"
    assert "medium" in out["warning"] and "high" in out["warning"]
    assert setup.store.get_by_session_id(setup.sid).rounds[-1].desktop_warning == out["warning"]


@pytest.mark.parametrize("behavior,code", [("abort", "desktop_aborted"), ("wrong", "desktop_result_unavailable")])
def test_wrong_message_or_interruption_never_returns_success(setup, behavior, code):
    setup.behavior = behavior
    out = setup.run()
    assert out["error_code"] == code and out["status"] == "failed" and not out["final_summary"]
    assert len(setup.attempts) == 1


def test_timeout_only_removes_the_original_unchanged_item(setup):
    receipt = DesktopReceipt(client_id="id", offset=0, submission_id="mine", requested_model="m", requested_effort="e")
    item = {"id": "mine", "clientUserMessageId": "other", "input": [{"text": "task"}]}
    calls = []
    def call(method, params):
        calls.append(method)
        return {"data": [item], "deleted": True}
    peer = SimpleNamespace(call=call)
    assert not queue._withdraw(peer, setup.sid, receipt, "task")
    item["clientUserMessageId"] = "id"
    assert not queue._withdraw(peer, setup.sid, receipt, "edited")
    assert queue._withdraw(peer, setup.sid, receipt, "task")
    assert calls.count("thread/queue/delete") == 1


def test_opt_out_uses_normal_retry_path(setup, monkeypatch):
    monkeypatch.setattr(cli, "_wait_for_writer", lambda *_: False)
    assert setup.run("--no-desktop-queue")["error_code"] == "thread_writer_busy"
    assert setup.run("--web-search")["error_code"] == "thread_writer_busy"
    monkeypatch.setattr(queue, "desktop_writer", lambda lock: None)
    assert setup.run()["error_code"] == "thread_writer_busy"
    assert not setup.calls


def test_manual_removal_requires_empty_queue_and_never_submits(setup):
    env = setup
    env.behavior = "lost"
    out = env.run()
    env.pending.append({"id": "other"})
    assert env.run("--ack-desktop-removed", out["run_id"])["status"] == "failed"
    env.pending.clear()
    assert env.run("--ack-desktop-removed", out["run_id"])["status"] == "acknowledged"
    assert env.store.get_by_session_id(env.sid).rounds[-1].error_code == "desktop_removed"
    assert env.calls.count("thread/queue/add") == len(env.attempts) == 1


def test_dead_observer_cannot_cancel_or_replay_desktop_turn(setup):
    env = setup
    receipt = DesktopReceipt(client_id="late", offset=env.path.stat().st_size,
                             requested_model=env.model, requested_effort=env.effort)
    env.store.start_round(run_id="lost", workspace_dir=str(env.path.parent), prompt="review",
                          isolation_mode="read-only", session_id=env.sid)
    env.store.update_round("lost", pid=-1, desktop=receipt)
    assert env.store.get_by_session_id(env.sid).rounds[-1].status == "desktop_pending"
    assert not cancel_delegation(env.store, session_id=env.sid).cancelled
    env.behavior = "desktop"
    env.append("late")
    assert env.store.get_by_session_id(env.sid).rounds[-1].status == "completed"
    assert not env.calls
