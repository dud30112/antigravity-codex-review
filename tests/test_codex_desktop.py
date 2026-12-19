"""Unit tests for Codex Desktop project sync, `agy:` thread naming, and quota parsing."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from server import codex_desktop
from server.codex_desktop import (
    ensure_codex_project_and_bind,
    format_agy_title,
    query_codex_quota,
    read_cached_codex_quota,
    read_rollout_fallback_quota_status,
    set_codex_thread_name,
    write_cached_codex_quota,
)


def _init_fake_codex_home(tmp_path: Path) -> Path:
    codex_home = tmp_path / ".codex"
    codex_home.mkdir(parents=True)

    # Create synthetic state_5.sqlite matching Codex Desktop schema
    db_path = codex_home / "state_5.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            metadata TEXT,
            position INTEGER NOT NULL,
            created_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL
        );
        CREATE TABLE project_roots (
            project_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            path TEXT NOT NULL
        );
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            name TEXT,
            project_id TEXT,
            source TEXT,
            rollout_path TEXT
        );
        """
    )
    rollout1 = codex_home / "sessions" / "rollout-sess-1.jsonl"
    rollout1.parent.mkdir(parents=True, exist_ok=True)
    rollout1.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "sess-1", "source": "exec"}})
        + "\n"
        + json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}})
        + "\n",
        encoding="utf-8",
    )
    conn.execute(
        "INSERT INTO threads (id, name, project_id, source, rollout_path) VALUES (?, ?, ?, ?, ?)",
        ("sess-1", "", None, "exec", str(rollout1)),
    )
    conn.execute(
        "INSERT INTO threads (id, name, project_id, source, rollout_path) VALUES (?, ?, ?, ?, ?)",
        ("sess-2", "", None, "exec", None),
    )
    conn.commit()
    conn.close()

    # Create synthetic .codex-global-state.sqlite (current Codex Desktop store)
    gs_db_path = codex_home / ".codex-global-state.sqlite"
    gs_conn = sqlite3.connect(str(gs_db_path))
    gs_conn.executescript(
        """
        CREATE TABLE settings (
            scope TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (scope, key)
        );
        """
    )
    gs_conn.execute("INSERT INTO settings VALUES ('global', 'local-projects', '{}')")
    gs_conn.execute("INSERT INTO settings VALUES ('global', 'project-order', '[]')")
    gs_conn.execute("INSERT INTO settings VALUES ('global', 'thread-project-assignments', '{}')")
    gs_conn.execute("INSERT INTO settings VALUES ('global', 'thread-project-membership-host-ids', '{}')")
    gs_conn.execute("INSERT INTO settings VALUES ('global', 'projectless-thread-ids', '[\"sess-1\"]')")
    gs_conn.execute(
        "INSERT INTO settings VALUES ('global', 'app-server-project-id-by-legacy-project-id-by-host', ?)",
        (json.dumps({f"local:{codex_home}": {}}),),
    )
    gs_conn.commit()
    gs_conn.close()

    # Create synthetic .codex-global-state.json (legacy fallback)
    gs = {
        "local-projects": {},
        "project-order": [],
        "thread-project-assignments": {},
        "projectless-thread-ids": ["sess-1"],
    }
    (codex_home / ".codex-global-state.json").write_text(json.dumps(gs, indent=2), encoding="utf-8")
    return codex_home


def test_format_agy_title_normalizes_prefix() -> None:
    assert format_agy_title("Build parser API") == "agy: Build parser API"
    assert format_agy_title("agy: Build parser API") == "agy: Build parser API"
    assert format_agy_title("AGY:   Fix   spacing  ") == "agy: Fix spacing"
    assert format_agy_title("") == "agy: Codex Task"


def test_ensure_codex_project_creates_reuses_and_backs_up(tmp_path: Path) -> None:
    codex_home = _init_fake_codex_home(tmp_path)
    workspace = tmp_path / "my-backend-app"
    workspace.mkdir()

    # First call: project missing -> creates project, backs up JSON, binds sess-1
    res1 = ensure_codex_project_and_bind(workspace, "sess-1", codex_home=codex_home, allow_create=True)
    assert res1["created"] is True
    assert res1["bound"] is True
    assert res1["sqlite_synced"] and res1["sync_status"] == "ok"
    assert res1["project_id"] is not None
    assert (codex_home / ".codex-global-state.json.agy-orbit.bak").is_file()

    gs_data = json.loads((codex_home / ".codex-global-state.json").read_text(encoding="utf-8"))
    pid = res1["project_id"]
    assert pid in gs_data["local-projects"]
    assert pid in gs_data["project-order"]
    assert gs_data["thread-project-assignments"]["sess-1"] == {"projectKind": "local", "projectId": pid}
    assert "sess-1" not in gs_data["projectless-thread-ids"]

    conn = sqlite3.connect(str(codex_home / "state_5.sqlite"))
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
    assert conn.execute("SELECT position FROM projects WHERE id = ?", (pid,)).fetchone()[0] == 0
    assert conn.execute("SELECT project_id, source FROM threads WHERE id = 'sess-1'").fetchone() == (pid, "vscode")
    conn.close()
    rollout1_lines = (codex_home / "sessions" / "rollout-sess-1.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(rollout1_lines[0])["payload"]["source"] == "vscode"
    assert len(rollout1_lines) == 2

    # Verify .codex-global-state.sqlite synced & backed up cleanly
    assert (codex_home / ".codex-global-state.sqlite.agy-orbit.bak").is_file()
    gs_conn = sqlite3.connect(str(codex_home / ".codex-global-state.sqlite"))
    lp = json.loads(gs_conn.execute("SELECT value FROM settings WHERE scope='global' AND key='local-projects'").fetchone()[0])
    po = json.loads(gs_conn.execute("SELECT value FROM settings WHERE scope='global' AND key='project-order'").fetchone()[0])
    ta = json.loads(gs_conn.execute("SELECT value FROM settings WHERE scope='global' AND key='thread-project-assignments'").fetchone()[0])
    pl = json.loads(gs_conn.execute("SELECT value FROM settings WHERE scope='global' AND key='projectless-thread-ids'").fetchone()[0])
    idmap = json.loads(gs_conn.execute("SELECT value FROM settings WHERE scope='global' AND key='app-server-project-id-by-legacy-project-id-by-host'").fetchone()[0])
    gs_conn.close()
    assert pid in lp
    assert po[0] == pid
    assert ta["sess-1"] == {"projectKind": "local", "projectId": pid}
    assert "sess-1" not in pl
    assert any(m.get(pid) == pid for m in idmap.values())

    # Creating a second new project places it at position 0 (top of sidebar) and shifts older ones down
    workspace2 = tmp_path / "second-project"
    workspace2.mkdir()
    res_new = ensure_codex_project_and_bind(workspace2, None, codex_home=codex_home, allow_create=True)
    assert res_new["created"] is True
    pid2 = res_new["project_id"]
    conn = sqlite3.connect(str(codex_home / "state_5.sqlite"))
    assert conn.execute("SELECT position FROM projects WHERE id = ?", (pid2,)).fetchone()[0] == 0
    assert conn.execute("SELECT position FROM projects WHERE id = ?", (pid,)).fetchone()[0] == 1
    conn.close()
    gs_after = json.loads((codex_home / ".codex-global-state.json").read_text(encoding="utf-8"))
    assert gs_after["project-order"][0] == pid2

    # Second call with same workspace (different case on Windows) -> reuses project, no duplicate
    workspace_again = str(workspace).upper() if sys.platform == "win32" else workspace
    res2 = ensure_codex_project_and_bind(workspace_again, "sess-2", codex_home=codex_home, allow_create=True)
    assert res2["created"] is False
    assert res2["bound"] is True
    assert res2["project_id"] == pid

    conn = sqlite3.connect(str(codex_home / "state_5.sqlite"))
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 2
    assert conn.execute("SELECT project_id FROM threads WHERE id = 'sess-2'").fetchone()[0] == pid
    conn.close()


def test_ensure_codex_project_degrades_gracefully_on_schema_drift(tmp_path: Path) -> None:
    codex_home = tmp_path / ".codex"
    codex_home.mkdir(parents=True)
    (codex_home / ".codex-global-state.json").write_text('{"local-projects": "unexpected-type"}', encoding="utf-8")

    workspace = tmp_path / "drift-repo"
    workspace.mkdir()
    res = ensure_codex_project_and_bind(workspace, "sess-x", codex_home=codex_home)
    assert res["created"] is False
    assert "warnings" in res and len(res["warnings"]) >= 1
    # Original file must remain intact
    assert (codex_home / ".codex-global-state.json").read_text(encoding="utf-8") == '{"local-projects": "unexpected-type"}'


def test_set_thread_name_fallback_and_quota_rollout_fallback(tmp_path: Path, monkeypatch) -> None:
    codex_home = _init_fake_codex_home(tmp_path)
    res = set_codex_thread_name("sess-1", "后端权限重构", codex_home=codex_home, use_rpc=False)
    assert res["title"] == "agy: 后端权限重构"
    index_lines = (codex_home / "session_index.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(index_lines[-1])["thread_name"] == "agy: 后端权限重构"

    conn = sqlite3.connect(str(codex_home / "state_5.sqlite"))
    assert conn.execute("SELECT name FROM threads WHERE id = 'sess-1'").fetchone()[0] == "agy: 后端权限重构"
    conn.close()

    # Rollout cache fallback for quota when codex binary is unavailable
    day_dir = codex_home / "sessions" / "2026" / "11" / "26"
    day_dir.mkdir(parents=True)
    rollout = day_dir / "rollout-2026-11-26T10-00-00-11111111-2222-3333-4444-555555555555.jsonl"
    rollout.write_text(
        json.dumps(
            {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "plan_type": "plus",
                        "primary": {"used_percent": 15.0, "window_minutes": 300, "resets_at": 1800000000},
                        "secondary": {"used_percent": 22.5, "window_minutes": 10080, "resets_at": 1800500000},
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    data_dir = tmp_path / "data"
    quota = query_codex_quota(codex_bin=tmp_path / "missing-codex.exe", codex_home=codex_home, data_dir=data_dir)
    assert quota["codex"]["available"] is True
    assert quota["codex"]["source"] == "rollout_cache"
    assert quota["codex"]["primary"]["remaining_percent"] == 85.0
    assert quota["codex"]["secondary"]["remaining_percent"] == 77.5
    assert quota["antigravity"]["available"] is False
    assert not (data_dir / "quota_cache.json").exists()

    def unexpected_binary_lookup(*args, **kwargs):
        pytest.fail("Rollout fallback must not locate or launch Codex.")

    monkeypatch.setattr(codex_desktop, "locate_codex_binary", unexpected_binary_lookup)
    fallback = read_rollout_fallback_quota_status(str(codex_home))
    assert fallback is not None
    assert fallback["codex"]["source"] == "rollout_cache"
    assert fallback["codex"]["primary"]["remaining_percent"] == 85.0
    assert fallback["antigravity"] == quota["antigravity"]
    assert read_rollout_fallback_quota_status(tmp_path / "missing-home") is None


def test_quota_disk_cache_freshness_and_unavailable_write(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("CODEX_REVIEW_DATA_DIR", str(data_dir))
    monkeypatch.setattr(codex_desktop.time, "time", lambda: 400.0)
    data = {"codex": {"available": True, "source": "app_server"}, "antigravity": {"available": False}}

    write_cached_codex_quota({"codex": {"available": False}})
    path = data_dir / "quota_cache.json"
    assert not path.exists()
    write_cached_codex_quota(data)
    assert json.loads(path.read_text(encoding="utf-8")) == {"fetched_at": 400.0, "data": data}
    assert read_cached_codex_quota(data_dir=str(data_dir)) == (data, True)

    monkeypatch.setattr(codex_desktop.time, "time", lambda: 460.0)
    write_cached_codex_quota({"codex": {"available": False}})
    assert read_cached_codex_quota() == (data, True)
    assert read_cached_codex_quota(max_age_seconds=59.0) is None

    monkeypatch.setattr(codex_desktop.time, "time", lambda: 461.0)
    assert read_cached_codex_quota() is None
    assert read_cached_codex_quota(allow_stale=True) == (data, False)


@pytest.mark.parametrize(
    "payload",
    [
        "bad JSON",
        "[]",
        '{"fetched_at": "invalid", "data": {"codex": {"available": true}}}',
        '{"fetched_at": true, "data": {"codex": {"available": true}}}',
        '{"fetched_at": NaN, "data": {"codex": {"available": true}}}',
        '{"fetched_at": 123, "data": {"codex": {"available": false}}}',
        '{"fetched_at": 123, "data": {"codex": []}}',
    ],
)
def test_quota_disk_cache_ignores_invalid_entries(tmp_path: Path, payload: str) -> None:
    (tmp_path / "quota_cache.json").write_text(payload, encoding="utf-8")
    assert read_cached_codex_quota(data_dir=tmp_path, allow_stale=True) is None


def test_quota_query_uses_fresh_disk_cache_and_replaces_it_after_live_query(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    codex_home = tmp_path / "codex-home"
    binary = tmp_path / "codex"
    calls = []
    monkeypatch.setattr(codex_desktop, "locate_codex_binary", lambda explicit: binary)

    def read_rate_limits(codex_bin, method, params, *, timeout, codex_home):
        assert codex_bin == binary
        assert method == "account/rateLimits/read"
        calls.append(codex_home)
        return {"rateLimits": {"primary": {"usedPercent": 10 * len(calls)}}}

    monkeypatch.setattr(codex_desktop, "_call_app_server_rpc", read_rate_limits)
    monkeypatch.setattr(codex_desktop.time, "time", lambda: 100.0)

    first = query_codex_quota(codex_home=codex_home, data_dir=data_dir, use_cache=True)
    assert first["codex"]["primary"]["remaining_percent"] == 90.0
    assert read_cached_codex_quota(data_dir=data_dir) == (first, True)
    assert query_codex_quota(codex_home=codex_home, data_dir=data_dir, use_cache=True) == first
    assert calls == [codex_home]

    second = query_codex_quota(codex_home=codex_home, data_dir=data_dir)
    assert second["codex"]["primary"]["remaining_percent"] == 80.0
    assert calls == [codex_home, codex_home]
    assert read_cached_codex_quota(data_dir=data_dir) == (second, True)

    monkeypatch.setattr(codex_desktop.time, "time", lambda: 130.0)
    third = query_codex_quota(codex_home=codex_home, data_dir=data_dir, use_cache=True, max_age_seconds=10)
    assert third["codex"]["primary"]["remaining_percent"] == 70.0
    assert calls == [codex_home, codex_home, codex_home]


def test_quota_query_keeps_live_result_when_cache_write_fails(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    previous = {"codex": {"available": True}}
    write_cached_codex_quota(previous, data_dir=data_dir)

    def replace(source, destination):
        raise PermissionError("quota cache replacement failed")

    monkeypatch.setattr(codex_desktop.os, "replace", replace)
    monkeypatch.setattr(codex_desktop, "locate_codex_binary", lambda explicit: tmp_path / "codex")
    monkeypatch.setattr(codex_desktop, "_call_app_server_rpc", lambda *a, **kw: {"rateLimits": {"primary": {"usedPercent": 5}}})

    quota = query_codex_quota(data_dir=data_dir, codex_home=tmp_path)
    assert quota["codex"]["source"] == "app_server"
    assert read_cached_codex_quota(data_dir=data_dir) == (previous, True)
    assert list(data_dir.iterdir()) == [data_dir / "quota_cache.json"]


def test_desktop_sync_batches_rpcs_into_single_session_and_respects_sync_sqlite_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex_home = _init_fake_codex_home(tmp_path)
    workspace = tmp_path / "batched-proj"
    workspace.mkdir()
    stub = tmp_path / "app_server_stub.py"
    stub.write_text(
        f"""
import json, os, sys

assert os.environ.get("CODEX_HOME") == {str(codex_home)!r}
for raw in sys.stdin:
    msg = json.loads(raw)
    with open({str(tmp_path / "rpc.jsonl")!r}, "a", encoding="utf8") as log:
        print(json.dumps(msg), file=log)
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
    elif method == "initialized":
        continue
    elif method == "thread/name/set":
        print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
    elif method == "project/list":
        print(json.dumps({{"id": mid, "result": {{"projects": []}}}}), flush=True)
    elif method == "project/create":
        print(json.dumps({{"id": mid, "result": {{"project": {{"id": "rpc-proj-1"}}}}}}), flush=True)
    elif method == "thread/metadata/update":
        print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
    elif method == "thread/read":
        print(json.dumps({{"id": mid, "result": {{"thread": {{"id": "sess-1", "projectId": "rpc-proj-1"}}}}}}), flush=True)
    else:
        raise AssertionError(method)
""",
        encoding="utf-8",
    )
    spawn_count = 0
    real_popen = codex_desktop.subprocess.Popen

    def counting_popen(cmd, **kwargs):
        nonlocal spawn_count
        if len(cmd) >= 2 and cmd[1] == "app-server":
            spawn_count += 1
            return real_popen([sys.executable, "-u", str(stub)], **kwargs)
        return real_popen(cmd, **kwargs)

    monkeypatch.setattr(codex_desktop.subprocess, "Popen", counting_popen)

    res = ensure_codex_project_and_bind(
        workspace,
        "sess-1",
        codex_bin=sys.executable,
        codex_home=codex_home,
        use_rpc=True,
        sync_sqlite=False,
        thread_title="批处理测试",
    )
    assert spawn_count == 1
    assert res["via_rpc"] is True
    assert res["project_id"] == "rpc-proj-1"
    calls = [json.loads(line) for line in (tmp_path / "rpc.jsonl").read_text("utf8").splitlines()]
    assert [call["method"] for call in calls] == [
        "initialize", "initialized", "thread/name/set", "project/list", "project/create", "thread/metadata/update", "thread/read",
    ]
    assert res["rpc_verified"] is True
    assert calls[-2]["params"] == {"threadId": "sess-1", "projectId": "rpc-proj-1"}
    assert res["sqlite_synced"] is False
    assert res["title_sync"]["via_rpc"] is True
    # Verify SQLite and rollout were NOT mutated when sync_sqlite=False
    conn = sqlite3.connect(str(codex_home / "state_5.sqlite"))
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    assert conn.execute("SELECT source FROM threads WHERE id = 'sess-1'").fetchone()[0] == "exec"
    conn.close()
    first_line = json.loads((codex_home / "sessions" / "rollout-sess-1.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert first_line["payload"]["source"] == "exec"


def test_app_server_mid_session_eof_fails_fast_and_bound_reflects_rpc_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    codex_home = _init_fake_codex_home(tmp_path)
    workspace = tmp_path / "eof-proj"
    workspace.mkdir()
    crash_stub = tmp_path / "crash_stub.py"
    crash_stub.write_text(
        """
import json, sys
for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        print(json.dumps({"id": mid, "result": {}}), flush=True)
    elif method == "initialized":
        continue
    elif method == "thread/name/set":
        sys.exit(1)
""",
        encoding="utf-8",
    )
    real_popen = codex_desktop.subprocess.Popen
    monkeypatch.setattr(
        codex_desktop.subprocess,
        "Popen",
        lambda cmd, **kwargs: (
            real_popen([sys.executable, "-u", str(crash_stub)], **kwargs)
            if len(cmd) >= 2 and cmd[1] == "app-server"
            else real_popen(cmd, **kwargs)
        ),
    )

    t0 = time.monotonic()
    res = ensure_codex_project_and_bind(
        workspace,
        "sess-1",
        codex_bin=sys.executable,
        codex_home=codex_home,
        use_rpc=True,
        sync_sqlite=False,
        thread_title="崩盘测试",
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 5.0
    assert res["bound"] is False
    assert res["warnings"]
    assert res["title_sync"]["via_rpc"] is False

    # Standard mode reports failure without mutating the local session index.
    missing_res = ensure_codex_project_and_bind(
        workspace,
        "sess-2",
        codex_bin=tmp_path / "missing-codex.exe",
        codex_home=codex_home,
        use_rpc=True,
        sync_sqlite=False,
        thread_title="无二进制降级",
    )
    assert missing_res["bound"] is False
    assert missing_res["title_sync"]["title"] == "agy: 无二进制降级"
    assert missing_res["warnings"]
    assert not (codex_home / "session_index.jsonl").exists()


def test_ensure_project_and_bind_reports_unbound_when_rpc_and_local_bind_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex_home = _init_fake_codex_home(tmp_path)
    workspace = tmp_path / "partial-fail-proj"
    workspace.mkdir()

    class DummySession:
        broken_reason = None

        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def call(self, *args, **kwargs):
            return {}

    monkeypatch.setattr(codex_desktop, "_AppServerSession", DummySession)
    # RPC returns a project_id (project exists) but rpc_bound is False; all local SQLite/JSON writes fail with warnings.
    monkeypatch.setattr(
        codex_desktop,
        "_ensure_project_via_rpc",
        lambda *args, **kwargs: ("pid-rpc-only", False, False, "thread/add failed"),
    )
    monkeypatch.setattr(
        codex_desktop,
        "_ensure_sqlite_project",
        lambda *args, **kwargs: (None, False, "sqlite locked"),
    )
    monkeypatch.setattr(
        codex_desktop,
        "_ensure_global_state_sqlite_project",
        lambda *args, **kwargs: (None, False, "global sqlite locked"),
    )
    monkeypatch.setattr(
        codex_desktop,
        "_ensure_global_state_project",
        lambda *args, **kwargs: (None, False, "json permission denied"),
    )

    res = ensure_codex_project_and_bind(
        workspace,
        "sess-partial-fail",
        codex_bin=sys.executable,
        codex_home=codex_home,
        use_rpc=True,
        sync_sqlite=True,
    )
    assert res["project_id"] == "pid-rpc-only"
    assert res["bound"] is False
    # A failed canonical write must not be followed by legacy assignment writes.
    assert "sqlite locked" in res["warnings"]
    assert "global sqlite locked" not in res["warnings"]
    assert "json permission denied" not in res["warnings"]


def test_thread_lifecycle_rpc_archive_unarchive_delete_and_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex_home = _init_fake_codex_home(tmp_path)
    calls_log = tmp_path / "rpc_calls.jsonl"
    stub_py = tmp_path / "lifecycle_stub.py"
    stub_py.write_text(
        f"""
import json, sys
log_path = {str(calls_log)!r}
for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
    elif method == "initialized":
        continue
    elif method in ("thread/archive", "thread/unarchive", "thread/delete"):
        tid = (msg.get("params") or {{}}).get("threadId")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({{"method": method, "threadId": tid}}) + "\\n")
        if tid == "bad-thread":
            print(json.dumps({{"id": mid, "error": {{"code": -32000, "message": "thread not found"}}}}), flush=True)
        else:
            print(json.dumps({{"id": mid, "result": {{}}}}), flush=True)
""",
        encoding="utf-8",
    )

    spawn_count = 0
    real_popen = codex_desktop.subprocess.Popen

    def counting_popen(cmd, **kwargs):
        nonlocal spawn_count
        if len(cmd) >= 2 and cmd[1] == "app-server":
            spawn_count += 1
            return real_popen([sys.executable, "-u", str(stub_py)], **kwargs)
        return real_popen(cmd, **kwargs)

    monkeypatch.setattr(codex_desktop.subprocess, "Popen", counting_popen)

    # Batched call spawns only ONE app-server and isolates per-thread errors
    batch_res = codex_desktop.batch_codex_thread_action(
        ["sid-1", "bad-thread", "sid-2"],
        "archive",
        codex_bin=sys.executable,
        codex_home=codex_home,
    )
    assert spawn_count == 1
    assert batch_res["sid-1"]["ok"] is True and batch_res["sid-1"]["via_rpc"] is True
    assert batch_res["bad-thread"]["ok"] is False and "thread not found" in (batch_res["bad-thread"]["error"] or "")
    assert batch_res["sid-2"]["ok"] is True

    # Single helpers call unarchive and delete cleanly
    un_res = codex_desktop.unarchive_codex_thread("sid-1", codex_bin=sys.executable, codex_home=codex_home)
    assert un_res["ok"] is True
    del_res = codex_desktop.delete_codex_thread("sid-2", codex_bin=sys.executable, codex_home=codex_home)
    assert del_res["ok"] is True

    logged = [json.loads(line) for line in calls_log.read_text(encoding="utf-8").splitlines()]
    assert logged == [
        {"method": "thread/archive", "threadId": "sid-1"},
        {"method": "thread/archive", "threadId": "bad-thread"},
        {"method": "thread/archive", "threadId": "sid-2"},
        {"method": "thread/unarchive", "threadId": "sid-1"},
        {"method": "thread/delete", "threadId": "sid-2"},
    ]


def test_paged_projects_match_full_path_and_verify_binding(tmp_path):
    calls = []

    def invoke(method, args):
        calls.append(method)
        if method == "project/list":
            if not args:
                return {"data": [{"id": "other", "roots": ["/other/test"]}], "nextCursor": "p2"}
            return {"data": [{"id": "wanted", "roots": [{"path": str(tmp_path)}]}]}
        if method == "thread/metadata/update":
            assert args["projectId"] == "wanted"
            return {}
        assert method == "thread/read"
        return {"thread": {"id": "t", "projectId": "old"}}

    pid, created, verified, warning = codex_desktop._ensure_project_via_rpc(
        tmp_path, str(tmp_path), "test", "t", allow_create=True, rpc_call=invoke)
    assert pid == "wanted" and not created and not verified and warning
    assert calls == ["project/list", "project/list", "thread/metadata/update", "thread/read"]


def test_quota_scoped_switch_reconnects_without_sharing_data(tmp_path, monkeypatch):
    profile = {"userId": "user-A", "account": {"planType": "plus"}}
    starts = []

    class Fake:
        def __init__(self, *args, **kwargs):
            starts.append(True)

        def __enter__(self):
            return self

        def close(self):
            pass

        def renew_deadline(self):
            pass

        def call(self, method, params):
            if method == "account/read":
                return profile
            return {"rateLimits": {"planType": profile["account"]["planType"], "primary": {"usedPercent": 8}}}

    monkeypatch.setattr(codex_desktop, "_AppServerSession", Fake)
    monkeypatch.setattr(codex_desktop, "locate_codex_binary", lambda _: tmp_path)
    reader = codex_desktop.QuotaConnection()
    try:
        for user, plan in [("user-A", "plus"), ("user-A", "pro"), ("user-B", "pro")]:
            profile.update(userId=user, account={"planType": plan})
            data = query_codex_quota(connection=reader, data_dir=tmp_path)
            assert data["codex"]["plan_type"] == plan
            cached = query_codex_quota(connection=reader, data_dir=tmp_path, use_cache=True, max_age_seconds=10)
            assert cached["codex"]["source"] == "recent_cache"
            assert cached["codex"]["sampled_at"] == data["codex"]["sampled_at"]
        assert len(starts) == 3
        caches = list((tmp_path / "quota").glob("*.json"))
        assert len(caches) == 3
        assert all("user-" not in file.read_text() for file in caches)
    finally:
        reader.close()


def test_compatibility_binding_requires_unique_root_and_existing_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_desktop, "_is_codex_desktop_running", lambda: False)
    home = _init_fake_codex_home(tmp_path)
    folder = tmp_path / "demo"
    pid = ensure_codex_project_and_bind(folder, "sess-1", codex_home=home)["project_id"]
    assert not ensure_codex_project_and_bind(folder, "missing", codex_home=home)["bound"]
    db = sqlite3.connect(home / "state_5.sqlite")
    try:
        db.execute("INSERT INTO project_roots VALUES ('other',0,?)", (str(folder),))
        db.execute("UPDATE threads SET project_id='other' WHERE id='sess-1'")
        db.commit()
        assert not ensure_codex_project_and_bind(folder, "sess-1", codex_home=home)["bound"]
        assert db.execute("SELECT project_id FROM threads WHERE id='sess-1'").fetchone() == ("other",)
        db.execute("DELETE FROM project_roots WHERE project_id='other'")
        db.execute("CREATE TRIGGER ignore_change BEFORE UPDATE OF project_id ON threads BEGIN SELECT RAISE(IGNORE); END")
        db.commit()
        assert pid != "other"
        assert not ensure_codex_project_and_bind(folder, "sess-1", codex_home=home)["bound"]
    finally:
        db.close()


def test_duplicate_legacy_roots_stop_canonical_write(tmp_path, monkeypatch):
    home = _init_fake_codex_home(tmp_path)
    monkeypatch.setattr(codex_desktop, "_is_codex_desktop_running", lambda: False)
    folder = tmp_path / "ambiguous"
    projects = {k: {"rootPaths": [str(folder)]} for k in ("A", "B")}
    (home / ".codex-global-state.json").write_text(json.dumps({"local-projects": projects}), encoding="utf-8")
    res = ensure_codex_project_and_bind(folder, "sess-1", codex_home=home)
    assert not res["bound"] and not res["created"]
    assert "Multiple projects" in res["warnings"][0]


@pytest.mark.parametrize("invalid", ["other-session", "outside", "active", "partial", "changed"])
def test_unverified_rollout_protection_and_partial_report(tmp_path, monkeypatch, invalid):
    from server import desktop_compat
    monkeypatch.setattr(codex_desktop, "_is_codex_desktop_running", lambda: False)
    home = _init_fake_codex_home(tmp_path)
    rollout = home / "sessions" / "rollout-sess-1.jsonl"
    if invalid == "other-session":
        rollout.write_bytes(rollout.read_bytes().replace(b"sess-1", b"sess-2"))
    if invalid == "outside":
        other = tmp_path / "outside.jsonl"
        other.write_bytes(rollout.read_bytes())
        rollout = other
        conn = sqlite3.connect(home / "state_5.sqlite")
        conn.execute("UPDATE threads SET rollout_path=? WHERE id='sess-1'", (str(rollout),))
        conn.commit()
        conn.close()
    if invalid == "active":
        rollout.write_bytes(rollout.read_bytes() + b'{"type":"event_msg","payload":{"type":"task_started"}}\n')
    if invalid == "partial":
        rollout.write_bytes(rollout.read_bytes() + b'{"type":')
    original = rollout.read_bytes()
    if invalid == "changed":
        old = desktop_compat.replace_if_current

        def concurrent_write(path, *args, **kwargs):
            if path == rollout:
                with path.open("ab") as fh:
                    fh.write(b'{}\n')
            old(path, *args, **kwargs)
        monkeypatch.setattr(desktop_compat, "replace_if_current", concurrent_write)
    res = ensure_codex_project_and_bind(tmp_path / "project", "sess-1", codex_home=home)
    assert res["bound"] and res["sync_status"] == "partial" and not res["sqlite_synced"]
    assert res["warnings"]
    assert rollout.read_bytes() == original + (b'{}\n' if invalid == "changed" else b'')
    assert not list(rollout.parent.glob(".review-*.tmp"))
    conn = sqlite3.connect(home / "state_5.sqlite")
    assert conn.execute("SELECT source FROM threads WHERE id='sess-1'").fetchone() == ("exec",)
    conn.close()


def test_conflicting_assignment_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_desktop, "_is_codex_desktop_running", lambda: False)
    home = _init_fake_codex_home(tmp_path)
    gs = home / ".codex-global-state.json"
    original = json.dumps({"thread-project-assignments": {"sess-1": {"projectKind": "local", "projectId": "other"}}})
    gs.write_text(original, encoding="utf-8")
    res = ensure_codex_project_and_bind(tmp_path / "project", "sess-1", codex_home=home)
    assert not res["bound"] and not res["sqlite_synced"] and res["sync_status"] == "failed"
    assert gs.read_text(encoding="utf-8") == original
    conn = sqlite3.connect(home / "state_5.sqlite")
    assert conn.execute("SELECT project_id FROM threads WHERE id='sess-1'").fetchone() == (None,)
    conn.close()


def test_changed_global_json_is_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_desktop, "_is_codex_desktop_running", lambda: False)
    home = _init_fake_codex_home(tmp_path)
    gs = home / ".codex-global-state.json"
    old = codex_desktop.replace_if_current

    def mutate(path, *args, **kwargs):
        path.write_bytes(b'{"updated":1}')
        old(path, *args, **kwargs)

    monkeypatch.setattr(codex_desktop, "replace_if_current", mutate)
    result = ensure_codex_project_and_bind(tmp_path / "project", "sess-1", codex_home=home)
    assert result["sync_status"] == "partial" and result["bound"] and not result["sqlite_synced"]
    assert gs.read_bytes() == b'{"updated":1}'
    assert not list(home.glob(".review-*.tmp"))
