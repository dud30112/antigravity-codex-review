"""Review 0.3.6 session regressions. No Codex process or user data required."""
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest

from server.delegation_store import DelegationStore
from server.models import DelegationRoundRecord, DelegationSessionRecord
from server.reading import compact
from server.rollout_parser import PARSER_VERSION, RolloutParseState
from server.session_search import SearchCancelled
from server.session_store import (
    SessionStore, _merge_summary_with_delegation, _merge_turns_with_delegation,
    _synthetic_detail_from_delegation,
)


def store_at(root):
    return SessionStore(root / "sessions", delegation_store=DelegationStore(root / "data"))


def append(path, kind, **payload):
    with path.open("a", encoding="utf8") as f:
        f.write(json.dumps({"type": kind, "payload": payload}, ensure_ascii=False) + "\n")


def sample(root, sid="test"):
    path = root / "sessions" / f"rollout-{sid}.jsonl"
    path.parent.mkdir(exist_ok=True)
    append(path, "session_meta", id=sid, cwd=str(root), originator="Codex Desktop")
    append(path, "turn_context", turn_id="one", cwd=str(root / "子目录"),
           sandbox_policy={"type": "workspace-write"})
    append(path, "event_msg", type="task_started", turn_id="one")
    return path


@pytest.mark.parametrize("mode, expected", [
    ("read-only", "read-only"), ("workspace-write", "workspace-write"),
    ("danger-full-access", "read-only"), ("unknown", "read-only"), (None, "read-only"),
])
def test_last_permission_keeps_original_project(tmp_path, mode, expected):
    path = sample(tmp_path)
    append(path, "turn_context", turn_id="two", cwd=str(tmp_path / "different"),
           sandbox_policy={"type": mode} if mode else None)
    (tmp_path / "session_index.jsonl").write_text(
        json.dumps({"id": "test", "thread_name": "agy: Unrelated name"}) + "\n", encoding="utf8")
    store = store_at(tmp_path)
    [row] = store.list_sessions()
    assert row.project_dir == str(tmp_path)
    assert row.execution_dir == str(tmp_path / "different")
    assert row.isolation_mode == expected
    assert not row.is_delegated
    assert store.get_session_detail("test")[0].summary == row


@pytest.mark.parametrize("waiting", [True, False])
def test_pending_and_quiet_never_become_cleanup_candidates(tmp_path, waiting):
    path = sample(tmp_path)
    if waiting:
        append(path, "response_item", type="function_call", name="request_user_input", call_id="q")
    store = store_at(tmp_path)
    assert store.list_sessions()[0].status == ("idle" if waiting else "running")
    old = time.time() - 610
    os.utime(path, (old, old))
    assert not store.find_invalid_sessions()
    [row] = store.listing()[0]
    assert row.status == "idle"
    assert row.activity == ("waiting" if waiting else "unknown")
    assert store.get_session_detail("test")[0].summary == row
    assert store_at(tmp_path).list_sessions()[0] == row
    append(path, "event_msg", type="task_complete", turn_id="one", last_agent_message="done")
    done = store.get_session_detail("test")[0].summary
    assert done.status == "completed" and done.activity is None


def test_mixed_messages_replay_through_index(tmp_path):
    path = sample(tmp_path)
    append(path, "response_item", type="message", role="assistant", content="旧回答")
    append(path, "event_msg", type="task_complete", turn_id="one")
    append(path, "turn_context", turn_id="two")
    append(path, "event_msg", type="item_completed", turn_id="two",
           item={"type": "AgentMessage", "phase": "commentary", "content": "进度"})
    append(path, "event_msg", type="task_complete", turn_id="two", last_agent_message="最终答复")
    append(path, "turn_context", turn_id="three")
    append(path, "response_item", type="message", role="assistant", content="重复")
    append(path, "event_msg", type="item_completed", turn_id="three",
           item={"type": "AgentMessage", "phase": "final", "content": "重复"})
    append(path, "event_msg", type="task_complete", turn_id="three", last_agent_message="重复")
    store = store_at(tmp_path)
    detail, rev = store.page("test", 3, 0)
    assert [[msg.text for msg in turn.assistant_messages] for turn in compact(detail.turns)] == [
        ["旧回答"], ["最终答复"], ["重复"]]
    indexed = store_at(tmp_path)
    assert indexed.page("test", 3, 0) == (detail, rev)
    assert not indexed._states_by_path
    assert indexed.list_sessions(query="in:body 最终答复")[0].match_round == 2

    with closing(sqlite3.connect(store.pages.path)) as db, db:
        version, spans = json.loads(db.execute("SELECT spans FROM pages").fetchone()[0])
        assert version == PARSER_VERSION
        db.execute("UPDATE pages SET spans=?", (json.dumps([True, spans]),))
    assert store.pages.read(path, 3, 0) is None
    assert store_at(tmp_path).page("test", 3, 0) == (detail, rev)


def test_search_caches_locations_and_preselects_fields(tmp_path, monkeypatch):
    path = sample(tmp_path)
    append(path, "event_msg", type="item_completed", turn_id="one",
           item={"type": "FileChange", "changes": {"src\\file.py": {}}})
    append(path, "event_msg", type="task_complete", turn_id="one", last_agent_message="needle")
    sample(tmp_path, "other")
    store = store_at(tmp_path)
    store.list_sessions()
    store = store_at(tmp_path)  # Cold process, warm disk summary
    visited = []
    original = RolloutParseState.feed_file

    def count(state, **kw):
        visited.append(state.path)
        return original(state, **kw)

    monkeypatch.setattr(RolloutParseState, "feed_file", count)
    assert store.listing(query="file:src/file.py")[0][0].match_round == 1
    assert not store.listing(query="in:body never source:review")[0]
    assert not visited
    for _ in range(2):
        assert store.listing(query="in:body needle")[0][0].match_round == 1
        assert len(visited) == 2
    assert all(s.match_round is None for s in store.list_sessions())
    visited.clear()
    append(path, "event_msg", type="task_complete", turn_id="two", last_agent_message="needle")
    assert store.listing(query="in:body needle")[0][0].match_round == 2
    assert set(visited) == {path}


def test_first_body_search_commits_only_summary(tmp_path):
    path = sample(tmp_path)
    append(path, "event_msg", type="task_complete", turn_id="one", last_agent_message="private_reply")
    row = store_at(tmp_path).listing(query="in:body private_reply")[0][0]
    assert row.match_round == 1
    cache = (tmp_path / "data" / "session_summary_cache.json").read_text(encoding="utf8")
    assert "private_reply" not in cache
    [entry] = json.loads(cache)["entries"].values()
    assert entry["summary"]["match_round"] is None


def test_no_implicit_write_permission_on_later_legacy_turn(tmp_path):
    path = sample(tmp_path)
    append(path, "event_msg", type="task_complete", turn_id="one")
    store = store_at(tmp_path)
    assert store.list_sessions()[0].isolation_mode == "workspace-write"
    append(path, "event_msg", type="task_started", turn_id="two")
    append(path, "event_msg", type="task_complete", turn_id="two")
    assert store.list_sessions()[0].isolation_mode == "read-only"


def test_search_cancels_by_panel_without_blocking_polls(tmp_path, monkeypatch):
    sample(tmp_path)
    store = store_at(tmp_path)
    store.list_sessions()
    store = store_at(tmp_path)
    started, release = Event(), Event()
    original = RolloutParseState.feed_file

    def delayed(state, **kw):
        if kw.get("checkpoint"):
            started.set()
            assert release.wait(5)
        return original(state, **kw)

    monkeypatch.setattr(RolloutParseState, "feed_file", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        search = pool.submit(store.listing, query="in:body needle", query_token="a:1")
        try:
            assert started.wait(3)
            assert pool.submit(store.poll_session_delta, "test").result(3)[0].changed
            check = store.begin_search("a:1")
            store.begin_search("b:5")
            check()
            store.listing(query_token="a:2")
        finally:
            release.set()
        with pytest.raises(SearchCancelled):
            search.result(3)
    with pytest.raises(SearchCancelled):
        store.begin_search("a:1")


@pytest.mark.parametrize("status", ["cancelling", "stop_failed"])
def test_busy_delegation_and_file_provenance(tmp_path, status):
    sample(tmp_path)
    detail = store_at(tmp_path).get_session_detail("test")[0]
    record = DelegationSessionRecord(
        record_id="test", workspace_dir=str(tmp_path / "子目录"), updated_at="2026-01-01",
        rounds=[DelegationRoundRecord(round_index=1, run_id="r", turn_id="one", status=status,
            started_at="2026-01-01", changed_files=["confirmed"], workspace_changes=["other"],
            preexisting_changes=["old"])])
    merged = _merge_turns_with_delegation(detail.turns, record)
    summary = _merge_summary_with_delegation(detail.summary, record, 1, merged)
    assert summary.project_dir == str(tmp_path)
    synthetic = _synthetic_detail_from_delegation(record)
    for item in (summary, synthetic.summary):
        assert item.status == "running" and item.activity == status and item.active_run_id == "r"
        assert item.execution_dir == str(tmp_path / "子目录")
        assert item.changed_file_count == 1
    for turn in (merged[0], synthetic.turns[0]):
        assert turn.status == "running"
        assert [f.path for f in turn.changed_files] == ["confirmed"]
        assert turn.workspace_changes == ["other"] and turn.preexisting_changes == ["old"]
