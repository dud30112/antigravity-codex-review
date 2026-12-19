import sqlite3

import pytest

from server.delegation_store import DelegationStore
from server.models import DelegationSessionRecord
from server.organization import Organizer


@pytest.fixture
def organizer(tmp_path):
    db = sqlite3.connect(tmp_path / "state_5.sqlite")
    db.executescript("""
        CREATE TABLE projects(id TEXT,name TEXT);
        CREATE TABLE project_roots(project_id TEXT,path TEXT);
        CREATE TABLE threads(id TEXT,cwd TEXT,project_id TEXT,thread_section_id TEXT,
                             archived INTEGER,source TEXT,name TEXT);
        CREATE TABLE thread_sections(id TEXT,name TEXT);
        INSERT INTO projects VALUES ('p','demo');
        INSERT INTO thread_sections VALUES ('s','demo');
    """)
    db.execute("INSERT INTO project_roots VALUES ('p',?)", (str(tmp_path),))
    db.execute("INSERT INTO threads VALUES ('a',?,NULL,'s',1,'exec','test')", (str(tmp_path),))
    db.commit()
    db.close()
    store = DelegationStore(tmp_path / "data")
    for sid in ("a", "missing"):
        store._save(DelegationSessionRecord(record_id=sid, session_id=sid, workspace_dir=str(tmp_path), updated_at=""))
    return Organizer(tmp_path, store)


def test_preview_one_shot_and_persistent_undo(organizer):
    o = organizer
    initial = o.run("scan", "a")["rows"][0]
    assert set(initial["choices"]) == {"archive", "bind", "ungroup"}
    plan = o.run("preview", "a", [{"id": "a", "choice": "archive"}])
    assert o.run("scan", "a")["rows"][0] == initial
    o.run("apply", token=plan["token"])
    with pytest.raises(ValueError):
        o.run("apply", token=plan["token"])
    o = Organizer(o.home, o.store)
    after = o.run("scan", "a")["rows"][0]
    assert after["review_archived"]
    undo = next(k for k in after["choices"] if k.startswith("undo:"))
    plan = o.run("preview", "a", [{"id": "a", "choice": undo}])
    o.run("apply", token=plan["token"])
    assert o.run("scan", "a")["rows"][0] == initial


def test_external_change_blocks_apply_and_ambiguous_bind(organizer):
    o = organizer
    plan = o.run("preview", "a", [{"id": "a", "choice": "bind"}])
    with sqlite3.connect(o.home / "state_5.sqlite") as db:
        db.execute("INSERT INTO projects VALUES ('q','second')")
        db.execute("INSERT INTO project_roots VALUES ('q',?)", (str(o.home),))
    with pytest.raises(ValueError):
        o.run("apply", token=plan["token"])
    assert "bind" not in o.run("scan", "a")["rows"][0]["choices"]
    with pytest.raises(ValueError):
        o.run("preview", "a", [{"id": "a", "choice": "undo:forged"}])


def test_missing_record_only_offers_reversible_local_archive(organizer):
    row = organizer.run("scan", "missing")["rows"][0]
    assert list(row["choices"]) == ["hide"]
    assert not row["review_archived"]


def test_chinese_subject_and_waiting_event(tmp_path):
    from server.codex_desktop import prompt_title
    from server.rollout_parser import RolloutParseState

    assert prompt_title("任务：请详细检查天线模型，并给出建议。") == "检查天线模型"
    parser = RolloutParseState(path=tmp_path / "sample.jsonl")
    parser._apply_record({"type": "event_msg", "payload": {"type": "task_started", "turn_id": "a"}})
    parser._apply_record({"type": "response_item", "payload": {
        "type": "function_call", "name": "request_user_input", "call_id": "question"}})
    assert parser.build_summary().activity == "waiting"
    parser._apply_record({"type": "response_item", "payload": {
        "type": "function_call_output", "call_id": "question", "output": "yes"}})
    assert parser.build_summary().activity == "running"


def test_latest_desktop_turn_keeps_its_title_and_status():
    from server.models import DelegationRoundRecord, SessionSummary
    from server.session_store import _merge_summary_with_delegation

    summary = SessionSummary(session_id="s", title="手动标题", indexed_title=True, project_dir="p", project_name="p",
                             status="completed", task_started_at="2026-02-03T10:00:00Z")
    record = DelegationSessionRecord(record_id="s", session_id="s", title="agy: 旧标题", workspace_dir="p",
                                     updated_at="2026-01-01", rounds=[DelegationRoundRecord(
                                         round_index=1, run_id="r", status="cancelled", started_at="2026-01-01")])
    updated = _merge_summary_with_delegation(summary, record, 2)
    assert updated.title == "手动标题"
    assert updated.status == "completed"


def test_same_clock_tick_still_reports_new_round(organizer, monkeypatch):
    import os
    from server.session_store import SessionStore

    monkeypatch.setattr("server.delegation_store.utc_now_iso", lambda: "2026-01-01T01:00:00+00:00")
    store = SessionStore(sessions_dir=organizer.home / "sessions", delegation_store=organizer.store)
    for i in (1, 2):
        organizer.store.start_round(run_id=f"run-{i}", session_id="a", workspace_dir=str(organizer.home),
                                    prompt="test", isolation_mode="read-only", source_model="Codex Review", pid=os.getpid())
        if i == 1:
            organizer.store.update_round("run-1", status="completed", ended=True)
            detail, revision = store.get_session_detail("a")
    delta, new = store.poll_session_delta("a", detail.cursor, after_meta_ts=revision)
    assert revision != new and delta.changed and delta.summary.status == "running"


def test_same_clock_tick_reports_thread_binding(organizer, monkeypatch):
    import os
    from server.session_store import SessionStore

    monkeypatch.setattr("server.delegation_store.utc_now_iso", lambda: "2026-01-01T01:00:00+00:00")
    store = SessionStore(sessions_dir=organizer.home / "sessions", delegation_store=organizer.store)
    organizer.store.start_round(run_id="run-pending", workspace_dir=str(organizer.home),
                                prompt="test", isolation_mode="read-only", source_model="Codex Review", pid=os.getpid())
    detail, revision = store.get_session_detail("run-pending")
    organizer.store.bind_session_id("run-pending", "canonical")
    delta, current = store.poll_session_delta("run-pending", detail.cursor, after_meta_ts=revision)
    assert revision != current and delta.changed and delta.reset and delta.session_id == "canonical"
