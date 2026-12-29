"""Protocol-level tests verifying MCP App metadata, visibility, and resources."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from server.codex_desktop import write_cached_codex_quota
from server.delegation_store import DelegationStore
from server.main import APP_MIME, APP_URI, _write_runtime_pointer, create_server
from server.routing_policy import MODEL_ASTRA, MODEL_SOL, save_settings

FIXTURE_PATH = (
    Path(__file__).parent
    / "fixtures"
    / "rollout-2026-11-26T10-00-00-11111111-2222-3333-4444-555555555555.jsonl"
)


def test_mcp_app_metadata_and_zero_token_visibility(tmp_path: Path, monkeypatch) -> None:
    sessions_dir = tmp_path / "sessions" / "2026" / "11" / "26"
    sessions_dir.mkdir(parents=True)
    shutil.copyfile(FIXTURE_PATH, sessions_dir / FIXTURE_PATH.name)

    fake_html = tmp_path / "app.html"
    fake_html.write_text("<!doctype html><html><body>Codex Review Test</body></html>", encoding="utf-8")

    # Keep background quota queries out of tests that patch process creation.
    monkeypatch.setattr("server.main.read_cached_codex_quota", lambda **kw: ({"codex": {"available": True}}, True))
    server = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=fake_html,
        data_dir=tmp_path / "plugin-data",
    )
    assert server.version == "0.3.6"

    async def _verify() -> None:
        tools = await server.list_tools()
        by_name = {t.name: t for t in tools}

        assert "open_codex_review" in by_name
        open_meta = by_name["open_codex_review"].meta or {}
        assert open_meta["ui"]["resourceUri"] == APP_URI
        entrypoints = open_meta["com.google.antigravity/ui"]["entrypoints"]
        assert {"type": "aux_pane", "title": "Codex Review", "hideFloatingComposer": True} in entrypoints
        assert {"type": "global", "title": "Codex Review"} in entrypoints

        for app_only_name in (
            "review_organization",
            "review_bootstrap",
            "review_list_sessions",
            "review_create_project",
            "review_create_session",
            "review_get_session_detail",
            "review_poll_session_delta",
            "review_send_followup",
            "review_cancel_delegation",
            "review_get_quota",
            "review_set_routing_mode",
            "review_set_ui_locale",
            "review_get_overview",
            "review_get_settings",
            "review_update_settings",
            "review_run_doctor",
            "review_prune_worktrees",
            "review_get_worktree_diff",
            "review_remove_worktree",
        ):
            assert app_only_name in by_name
            meta = by_name[app_only_name].meta or {}
            assert meta["ui"]["visibility"] == ["app"]
        assert {
            tool.name for tool in tools if "app" not in (tool.meta or {}).get("ui", {}).get("visibility", [])
        } == {"open_codex_review"}

        resources = await server.list_resources()
        ui_res = next(r for r in resources if str(r.uri) == APP_URI)
        assert ui_res.mime_type == APP_MIME

        # Empty-argument entrypoint launch must succeed cleanly.
        open_res = await server.call_tool("open_codex_review", {})
        assert open_res.structured_content["initial_session_id"] is None
        assert open_res.structured_content["focus_running"] is False

        # focus_running bootstrap flags should pass through cleanly when idle.
        focus_res = await server.call_tool(
            "open_codex_review",
            {"focus_running": True, "workspace_dir": "D:\\SampleRepo"},
        )
        assert focus_res.structured_content["focus_running"] is True
        assert focus_res.structured_content["preferred_workspace"] == "D:\\SampleRepo"

        list_res = await server.call_tool("review_list_sessions", {})
        sessions = list_res.structured_content["sessions"]
        assert len(sessions) == 1
        sid = sessions[0]["session_id"]

        detail_res = await server.call_tool("review_get_session_detail", {"session_id": sid})
        assert detail_res.structured_content["found"] is True
        cursor = detail_res.structured_content["detail"]["cursor"]
        assert cursor > 0

        delta_res = await server.call_tool(
            "review_poll_session_delta",
            {"session_id": sid, "after_cursor": cursor},
        )
        assert delta_res.structured_content["found"] is True
        assert delta_res.structured_content["delta"]["changed"] is False

        cancel_res = await server.call_tool(
            "review_cancel_delegation",
            {"session_id": sid},
        )
        assert cancel_res.structured_content["cancelled"] is False
        assert cancel_res.structured_content["already_finished"] is True

        mode_res = await server.call_tool(
            "review_set_routing_mode",
            {"routing_mode": "silent_low_cost"},
        )
        assert mode_res.structured_content["routing_mode"] == "silent_low_cost"
        locale_res = await server.call_tool("review_set_ui_locale", {"ui_locale": "zh-CN"})
        assert locale_res.structured_content["ui_locale"] == "zh-CN"
        locale_tw_res = await server.call_tool("review_set_ui_locale", {"ui_locale": "zh-TW"})
        assert locale_tw_res.structured_content["ui_locale"] == "zh-TW"
        locale_legacy_res = await server.call_tool("review_set_ui_locale", {"ui_locale": "zh"})
        assert locale_legacy_res.structured_content["ui_locale"] == "zh-CN"
        locale_ja_res = await server.call_tool("review_set_ui_locale", {"ui_locale": "ja"})
        assert locale_ja_res.structured_content["ui_locale"] == "ja"
        list_after = await server.call_tool("review_list_sessions", {})
        assert list_after.structured_content["routing_mode"] == "silent_low_cost"
        assert list_after.structured_content["ui_locale"] == "ja"
        ov_res = await server.call_tool("review_get_overview", {})
        assert ov_res.structured_content["kpis"]["total_sessions"] == 1

    asyncio.run(_verify())


def _quota(source: str) -> dict:
    return {"codex": {"available": True, "source": source}, "antigravity": {"available": False}}


def _write_stale_quota(data_dir: Path, data: dict) -> None:
    data_dir.mkdir(exist_ok=True)
    fetched_at = (datetime.now() - timedelta(minutes=2)).timestamp()
    (data_dir / "quota_cache.json").write_text(
        json.dumps({"fetched_at": fetched_at, "data": data}), encoding="utf-8",
    )


def test_forced_quota_joins_bootstrap_without_blocking_event_loop(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []
    live = _quota("app_server")

    def query(**kwargs):
        calls.append(kwargs)
        started.set()
        assert release.wait(5)
        return live

    monkeypatch.setattr("server.main.query_codex_quota", query)
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=tmp_path / "data")

    async def verify():
        await server.call_tool("review_bootstrap", {})
        assert started.wait(2)
        reads = [asyncio.create_task(server.call_tool("review_get_quota", {"force_refresh": True})) for _ in range(2)]
        await asyncio.sleep(0.05)
        release.set()
        assert all(r.structured_content == live for r in await asyncio.gather(*reads))
        assert len(calls) == 1

    asyncio.run(verify())


def test_quota_uses_fresh_disk_and_memory_and_can_force_refresh(tmp_path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    disk = _quota("disk")
    live = _quota("live")
    write_cached_codex_quota(disk, data_dir=data_dir)
    queries = []

    def query(**kwargs):
        queries.append(kwargs)
        write_cached_codex_quota(live, data_dir=kwargs["data_dir"])
        return live

    monkeypatch.setattr("server.main.query_codex_quota", query)
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)

    async def verify() -> None:
        assert (await server.call_tool("review_get_quota", {})).structured_content == disk
        assert queries == []
        result = await server.call_tool("review_get_quota", {"force_refresh": True})
        assert result.structured_content == live
        assert json.loads((data_dir / "quota_cache.json").read_text(encoding="utf-8"))["data"] == live
        (data_dir / "quota_cache.json").unlink()
        assert (await server.call_tool("review_get_quota", {})).structured_content == live
        assert queries == [{"codex_home": tmp_path, "data_dir": data_dir, "use_cache": False}]

    asyncio.run(verify())


@pytest.mark.parametrize("source", ["disk", "rollout", "memory", "missing"])
def test_quota_returns_without_waiting_and_deduplicates_refresh(tmp_path, monkeypatch, source) -> None:
    data_dir = tmp_path / "data"
    expected = None if source == "missing" else _quota(source)
    if source == "disk":
        _write_stale_quota(data_dir, expected)
    monkeypatch.setattr(
        "server.main.read_rollout_fallback_quota_status", lambda home: expected if source == "rollout" else None,
    )
    clock = SimpleNamespace(monotonic=lambda: 100.0)
    monkeypatch.setattr("server.main.time", clock)
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)
    if source == "memory":
        # Seed the in-memory cache via the synchronous cold path, without a disk write.
        monkeypatch.setattr("server.main.query_codex_quota", lambda **kwargs: expected)
        result = asyncio.run(server.call_tool("review_get_quota", {}))
        assert result.structured_content == expected
        clock.monotonic = lambda: 160.0

    started = threading.Event()
    release = threading.Event()
    workers = []
    live = _quota("refreshed")

    def query(**kwargs):
        worker = threading.current_thread()
        assert worker.daemon
        assert kwargs == {"codex_home": tmp_path, "data_dir": data_dir, "use_cache": False}
        workers.append(worker)
        started.set()
        assert release.wait(5), "Quota tool waited for the live query"
        return live

    monkeypatch.setattr("server.main.query_codex_quota", query)

    async def verify() -> None:
        if expected is not None:
            result = await server.call_tool("review_get_quota", {})
            assert result.structured_content == expected
        for _ in range(3):
            result = await server.call_tool("review_bootstrap", {})
            assert result.structured_content["quota"] == expected
            assert result.structured_content["quota_stale"] is True
        assert started.wait(5)
        assert len(workers) == 1

    try:
        asyncio.run(verify())
    finally:
        release.set()
        for worker in workers:
            worker.join(timeout=5)
            assert not worker.is_alive()
    result = asyncio.run(server.call_tool("review_bootstrap", {}))
    assert result.structured_content["quota"] == live
    assert result.structured_content["quota_stale"] is False


@pytest.mark.parametrize("has_stale_disk", [True, False])
def test_bootstrap_keeps_quota_stale_when_live_query_falls_back(tmp_path, monkeypatch, has_stale_disk) -> None:
    data_dir = tmp_path / "data"
    if has_stale_disk:
        expected = _quota("disk")
        _write_stale_quota(data_dir, expected)
        live_result = {**expected, "codex": {"available": False, "error": "Offline"}}
    else:
        expected = live_result = _quota("rollout_cache")

    monkeypatch.setattr("server.main.query_codex_quota", lambda **kwargs: live_result)
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)

    async def verify() -> None:
        result = await server.call_tool("review_get_quota", {"force_refresh": True})
        assert result.structured_content == live_result
        result = await server.call_tool("review_bootstrap", {})
        assert result.structured_content["quota"] == expected
        assert result.structured_content["quota_stale"] is True

    asyncio.run(verify())


def test_bootstrap_matches_existing_tools_and_optionally_loads_overview(tmp_path, followup_session, monkeypatch) -> None:
    sessions_dir, _ = followup_session
    data_dir = tmp_path / "data"
    disk = _quota("disk")
    write_cached_codex_quota(disk, data_dir=data_dir)
    project_dir = tmp_path / "example-project"
    project_dir.mkdir()
    (tmp_path / "models_cache.json").write_text('{"models": [{"slug": "custom-sol"}]}', encoding="utf-8")
    save_settings(data_dir, ui_locale="ja")

    def unexpected_query(**kwargs):
        pytest.fail("Bootstrap with fresh disk quota queried app-server")

    monkeypatch.setattr("server.main.query_codex_quota", unexpected_query)
    server = create_server(sessions_dir=sessions_dir, data_dir=data_dir)

    async def verify() -> None:
        await server.call_tool("review_create_project", {"workspace_dir": str(project_dir)})
        settings = (await server.call_tool("review_get_settings", {})).structured_content
        assert settings["ui_locale"] == "ja"
        assert [item["slug"] for item in settings["available_models"]] == ["custom-sol"]
        result = await server.call_tool("review_bootstrap", {})
        listed = (await server.call_tool("review_list_sessions", {})).structured_content
        assert result.structured_content == {
            **{
                key: listed[key]
                for key in ("offset", "limit", "has_more", "sessions", "projects", "archived", "archived_count", "running_ids", "sessions_dir", "sessions_dir_exists")
            },
            "settings": settings,
            "quota": disk,
            "quota_stale": False,
            "overview": None,
        }
        result = await server.call_tool("review_bootstrap", {
            "query": "EXAMPLE-PROJECT", "limit": 1, "include_overview": True, "project_dir": str(tmp_path),
        })
        assert result.structured_content["projects"] == listed["projects"]
        assert result.structured_content["sessions"] == []
        overview = result.structured_content["overview"]
        assert overview["project_filter"] == str(tmp_path)
        assert overview["kpis"]["total_sessions"] == 1

    asyncio.run(verify())


@pytest.mark.parametrize("has_fresh_quota", [True, False])
def test_server_warmup_runs_in_daemon_threads(tmp_path, monkeypatch, has_fresh_quota) -> None:
    data_dir = tmp_path / "data"
    if has_fresh_quota:
        write_cached_codex_quota(_quota("disk"), data_dir=data_dir)
    else:
        _write_stale_quota(data_dir, _quota("disk"))
    sessions_ready = threading.Event()
    quota_ready = threading.Event()
    session_workers = []
    quota_workers = []

    def list_sessions(store, *, limit):
        assert limit == 100
        session_workers.append(threading.current_thread())
        sessions_ready.set()
        return []

    def query(**kwargs):
        quota_workers.append(threading.current_thread())
        quota_ready.set()
        return _quota("live")

    monkeypatch.setattr("server.main.SessionStore.list_sessions", list_sessions)
    monkeypatch.setattr("server.main.query_codex_quota", query)
    create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir, warmup=True)
    assert sessions_ready.wait(5)
    if not has_fresh_quota:
        assert quota_ready.wait(5)
    for worker in session_workers + quota_workers:
        worker.join(timeout=5)
        assert worker.daemon and not worker.is_alive()
    assert len(session_workers) == 1
    assert len(quota_workers) == (0 if has_fresh_quota else 1)


@pytest.mark.parametrize("bind_session_id", [True, False])
def test_open_focus_running_uses_matching_delegation_before_listing(tmp_path, monkeypatch, bind_session_id) -> None:
    data_dir = tmp_path / "data"
    delegation_store = DelegationStore(data_dir)
    workspace = tmp_path / "target"
    session_id = "11111111-2222-3333-4444-555555555555" if bind_session_id else None
    delegation_store.start_round(
        run_id="run-target", session_id=session_id, workspace_dir=str(workspace), prompt="Codex Review",
        source_model="Codex Review", isolation_mode="workspace-write", pid=os.getpid(),
    )
    delegation_store.start_round(
        run_id="run-other", workspace_dir=str(tmp_path / "other"), prompt="Other review",
        source_model="Codex Review", isolation_mode="workspace-write", pid=os.getpid(),
    )

    calls = []
    def initial_page(*args, **kwargs):
        calls.append(kwargs["limit"])
        return []

    monkeypatch.setattr("server.main.SessionStore.list_sessions", initial_page)
    # Keep background quota queries out of tests that patch process creation.
    monkeypatch.setattr("server.main.read_cached_codex_quota", lambda **kw: ({"codex": {"available": True}}, True))
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)
    result = asyncio.run(server.call_tool("open_codex_review", {
        "focus_running": True, "workspace_dir": str(workspace / ".." / workspace.name),
    }))
    assert calls == [26]  # Only the embedded first page, no second scan to discover the target.
    assert result.structured_content["initial_session_id"] == (session_id or "run-target")


@pytest.fixture
def followup_session(tmp_path: Path) -> tuple[Path, str]:
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    meta_line, *events = FIXTURE_PATH.read_text(encoding="utf-8").splitlines()
    meta = json.loads(meta_line)
    meta["payload"]["cwd"] = str(tmp_path)
    events = [json.dumps({**evt, "payload": {**evt["payload"], "cwd": str(tmp_path)}})
              if evt["type"] == "turn_context" else line for line in events for evt in [json.loads(line)]]
    (sessions_dir / FIXTURE_PATH.name).write_text("\n".join([json.dumps(meta), *events, ""]), encoding="utf-8")
    return sessions_dir, meta["payload"]["id"]


def test_send_followup_rejects_invalid_and_running_sessions(tmp_path, followup_session, monkeypatch) -> None:
    sessions_dir, session_id = followup_session
    data_dir = tmp_path / "data"
    server = create_server(sessions_dir=sessions_dir, data_dir=data_dir)

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("Invalid follow-up attempted to spawn a process")

    monkeypatch.setattr("server.main.subprocess.Popen", unexpected_spawn)

    async def verify() -> None:
        async def followup(sid: str, prompt: str) -> dict:
            result = await server.call_tool("review_send_followup", {"session_id": sid, "prompt": prompt})
            return result.structured_content

        assert await followup("  ", "Continue") == {"started": False, "error": "Session ID is required."}
        assert await followup(session_id, " \t ") == {"started": False, "error": "Prompt is required."}
        assert await followup("missing", "Continue") == {"started": False, "error": "Session not found."}

        store = DelegationStore(data_dir)
        store.start_round(
            run_id="run-active",
            session_id=session_id,
            workspace_dir=str(tmp_path),
            prompt="In progress",
            isolation_mode="read-only",
            pid=os.getpid(),
        )
        assert await followup(session_id, "Continue") == {
            "started": False,
            "busy": True,
            "error": "Session already has a running task.",
        }

    asyncio.run(verify())


@pytest.mark.parametrize("spawn_fails", [False, True])
def test_send_followup_registers_round_before_background_spawn(
    tmp_path, followup_session, monkeypatch, spawn_fails
) -> None:
    sessions_dir, session_id = followup_session
    data_dir = tmp_path / "data"
    store = DelegationStore(data_dir)
    server = create_server(sessions_dir=sessions_dir, data_dir=data_dir)
    prompt = "Continue with café\nand summarize."
    allow_exit = threading.Event()
    spawned = []

    class BackgroundProcess:
        def wait(self) -> None:
            allow_exit.wait(timeout=10)

    def spawn(command, **kwargs):
        run_id = command[command.index("--run-id") + 1]
        prompt_path = Path(command[command.index("--prompt-file") + 1])
        spawned.append((run_id, prompt_path))
        assert command[:2] == [sys.executable, "-u"]
        assert Path(command[2]).name == "delegate_cli.py"
        assert command[command.index("--session-id") + 1] == session_id
        assert command[command.index("--cwd") + 1] == str(tmp_path)
        assert command[command.index("--mode") + 1] == "read-only"
        assert command[command.index("--data-dir") + 1] == str(data_dir)
        assert command[command.index("--source-model") + 1] == "Codex Review"
        assert "--delete-prompt-file" in command
        assert ("--web-search" in command) is (not spawn_fails)
        assert kwargs["stdin"] == kwargs["stdout"] == subprocess.DEVNULL
        assert hasattr(kwargs["stderr"], "name")
        assert Path(kwargs["stderr"].name).parent == data_dir / "logs"
        assert Path(kwargs["stderr"].name).name == f"{run_id}.stderr.log"
        assert kwargs["start_new_session"] is (sys.platform != "win32")
        if sys.platform == "win32":
            assert kwargs["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
            assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
            assert not (kwargs["creationflags"] & subprocess.DETACHED_PROCESS)
        assert prompt_path.read_text(encoding="utf-8") == prompt
        record = store.get_by_session_id(session_id)
        assert [(rnd.run_id, rnd.status) for rnd in record.rounds] == [(run_id, "running")]
        if spawn_fails:
            raise OSError("spawn failed")
        return BackgroundProcess()

    monkeypatch.setattr("server.main.subprocess.Popen", spawn)

    async def verify() -> None:
        args = {"session_id": f" {session_id} ", "prompt": f" {prompt} ", "web_search": not spawn_fails}
        result = await server.call_tool("review_send_followup", args)
        [(run_id, prompt_path)] = spawned
        record = store.get_by_run_id(run_id)
        [round_rec] = record.rounds
        if spawn_fails:
            assert result.structured_content == {"started": False, "error": "Could not start follow-up: spawn failed"}
            assert round_rec.status == "failed"
            assert round_rec.ended_at
            assert not prompt_path.exists()
            return

        assert result.content[0].text == "Follow-up started."
        assert result.structured_content == {"started": True, "session_id": session_id, "run_id": run_id}
        assert (await server.call_tool("review_send_followup", args)).structured_content["busy"] is True
        poll = await server.call_tool("review_poll_session_delta", {"session_id": session_id})
        delta = poll.structured_content["delta"]
        assert delta["summary"]["status"] == "running"
        assert delta["summary"]["active_run_id"] == run_id
        assert delta["updated_turns"][0]["status"] == "completed"
        assert delta["updated_turns"][-1]["status"] == "running"
        assert delta["updated_turns"][-1]["prompt"] == prompt

    try:
        asyncio.run(verify())
    finally:
        allow_exit.set()


def test_create_project_persists_and_lists_empty_projects(tmp_path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    sessions_dir = tmp_path / "sessions"
    server = create_server(sessions_dir=sessions_dir, data_dir=data_dir)
    existing = tmp_path / "Existing Folder"
    existing.mkdir()
    missing = tmp_path / "nested" / "New Folder"
    file_path = tmp_path / "file.txt"
    file_path.touch()
    monkeypatch.setenv("USERPROFILE" if sys.platform == "win32" else "HOME", str(tmp_path))

    async def verify() -> None:
        async def create(workspace_dir: str, **kwargs) -> dict:
            result = await server.call_tool("review_create_project", {"workspace_dir": workspace_dir, **kwargs})
            return result.structured_content

        assert (await server.call_tool("review_list_sessions", {})).structured_content["projects"] == []
        for path in (" ", str(file_path), str(missing)):
            failed = await create(path)
            assert failed.keys() == {"created", "error"}
            assert failed["created"] is False
            assert failed["error"]
        assert (await create(str(file_path), create_if_missing=True))["created"] is False
        assert not missing.exists()
        assert not (data_dir / "projects.json").exists()

        expected = {"created": True, "project_dir": str(existing.resolve()), "project_name": existing.name}
        assert await create(f"~/{existing.name}") == expected
        registry = data_dir / "projects.json"
        first_entry = registry.read_bytes()
        assert await create(str(existing / ".." / existing.name)) == expected
        assert registry.read_bytes() == first_entry
        assert await create(str(missing), create_if_missing=True) == {
            "created": True, "project_dir": str(missing.resolve()), "project_name": missing.name,
        }
        assert missing.is_dir()

        reopened = create_server(sessions_dir=sessions_dir, data_dir=data_dir)
        listed = (await reopened.call_tool("review_list_sessions", {"limit": 1})).structured_content
        assert listed["sessions"] == []
        assert listed["projects"] == json.loads(registry.read_text(encoding="utf-8"))["projects"]
        assert [project["project_name"] for project in listed["projects"]] == [existing.name, missing.name]
        for project, path in zip(listed["projects"], (existing, missing), strict=True):
            assert project.keys() == {"project_dir", "project_name", "created_at"}
            assert project["project_dir"] == str(path.resolve())
            assert datetime.fromisoformat(project["created_at"]).tzinfo is not None

        filtered = (await reopened.call_tool("review_list_sessions", {"query": " NEW FOLDER "})).structured_content
        assert filtered["projects"] == listed["projects"][1:]

    asyncio.run(verify())


def test_create_session_rejects_invalid_input(tmp_path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)
    file_path = tmp_path / "file.txt"
    file_path.touch()

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("Invalid session attempted to spawn a process")

    monkeypatch.setattr("server.main.subprocess.Popen", unexpected_spawn)

    async def verify() -> None:
        for overrides, expected_error in (
            ({"workspace_dir": " "}, "Workspace directory is required."),
            ({"workspace_dir": str(tmp_path / "missing")}, "not an existing directory"),
            ({"workspace_dir": str(file_path)}, "not an existing directory"),
            ({"prompt": " \t\n "}, "Prompt is required."),
            ({"mode": "danger-full-access"}, "Mode must be"),
        ):
            args = {"workspace_dir": str(tmp_path), "prompt": "Start", **overrides}
            result = (await server.call_tool("review_create_session", args)).structured_content
            assert result.keys() == {"started", "error"}
            assert result["started"] is False
            assert expected_error in result["error"]
        assert DelegationStore(data_dir).load_all() == []

    asyncio.run(verify())


@pytest.mark.parametrize(
    "mode,title,web_search,spawn_fails",
    [(None, "", False, False), ("read-only", "  --Review  ", True, False), ("worktree", "Codex Review", True, True)],
)
def test_create_session_launch_and_pending_visibility(tmp_path, monkeypatch, mode, title, web_search, spawn_fails) -> None:
    data_dir = tmp_path / "data"
    store = DelegationStore(data_dir)
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)
    prompt = f"\n  {'a' * 70}\nSecond line\n"
    expected_title = title.strip() or "a" * 60
    spawned = []

    class BackgroundProcess:
        def wait(self) -> int:
            return 0

    def spawn(command, **kwargs):
        run_id = command[command.index("--run-id") + 1]
        prompt_path = Path(command[command.index("--prompt-file") + 1])
        spawned.append((run_id, prompt_path))
        assert command[:2] == [sys.executable, "-u"]
        assert Path(command[2]).name == "delegate_cli.py"
        assert "--session-id" not in command
        assert "--no-desktop-project-sync" not in command
        assert "--delete-prompt-file" in command
        assert ("--web-search" in command) is web_search
        if expected_title.startswith("-"):
            assert f"--title={expected_title}" in command
        else:
            assert command[command.index("--title") + 1] == expected_title
        for flag, expected in (
            ("--cwd", str(tmp_path.resolve())), ("--mode", mode or "workspace-write"),
            ("--data-dir", str(data_dir.resolve())), ("--source-model", "Codex Review"),
        ):
            assert command[command.index(flag) + 1] == expected
        assert kwargs["stdin"] == kwargs["stdout"] == subprocess.DEVNULL
        assert hasattr(kwargs["stderr"], "name")
        assert Path(kwargs["stderr"].name).parent == data_dir / "logs"
        assert Path(kwargs["stderr"].name).name == f"{run_id}.stderr.log"
        assert kwargs["start_new_session"] is (sys.platform != "win32")
        if sys.platform == "win32":
            assert kwargs["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
            assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
            assert not (kwargs["creationflags"] & subprocess.DETACHED_PROCESS)
        assert prompt_path.read_text(encoding="utf-8") == prompt
        record = store.get_by_run_id(run_id)
        assert record.session_id is None
        [rnd] = record.rounds
        assert (rnd.run_id, rnd.status, rnd.prompt, rnd.title) == (run_id, "running", prompt, expected_title)
        if spawn_fails:
            raise OSError("spawn failed")
        return BackgroundProcess()

    monkeypatch.setattr("server.main.subprocess.Popen", spawn)

    async def verify() -> None:
        args = {"workspace_dir": str(tmp_path), "prompt": prompt, "title": title, "web_search": web_search}
        if mode is not None:
            args["mode"] = mode
        result = (await server.call_tool("review_create_session", args)).structured_content
        [(run_id, prompt_path)] = spawned
        if spawn_fails:
            assert result == {"started": False, "error": "Could not start session: spawn failed"}
            [rnd] = store.get_by_run_id(run_id).rounds
            assert rnd.status == "failed"
            assert rnd.ended_at and rnd.error_summary == result["error"]
            assert not prompt_path.exists()
            return

        assert result == {"started": True, "run_id": run_id, "workspace_dir": str(tmp_path.resolve()), "title": expected_title}
        listed = (await server.call_tool("review_list_sessions", {})).structured_content
        [session] = listed["sessions"]
        assert (session["session_id"], session["active_run_id"], session["round_count"]) == (run_id, run_id, 1)
        assert session["status"] == "running"
        detail = (await server.call_tool("review_get_session_detail", {"session_id": run_id})).structured_content
        assert detail["found"] is True
        assert detail["detail"]["summary"] == session
        assert detail["detail"]["turns"][0]["prompt"] == prompt

        thread_id = "11111111-2222-3333-4444-555555555555"
        store.bind_session_id(run_id, thread_id)
        listed = (await server.call_tool("review_list_sessions", {})).structured_content
        assert [session["session_id"] for session in listed["sessions"]] == [thread_id]
        alias = (await server.call_tool("review_get_session_detail", {"session_id": run_id})).structured_content
        assert alias["detail"]["summary"]["session_id"] == thread_id
        delta = (await server.call_tool("review_poll_session_delta", {
            "session_id": run_id, "after_meta_ts": detail["meta_ts"],
        })).structured_content["delta"]
        assert delta["changed"] and delta["reset"]
        assert delta["session_id"] == thread_id

    asyncio.run(verify())


def test_app_settings_diagnostics_and_pruning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "codex"
    home.mkdir()
    data_dir = tmp_path / "data"
    idle = data_dir / "worktrees" / "idle"
    idle.mkdir(parents=True)
    (home / "models_cache.json").write_text(json.dumps({"models": [{"slug": "custom-sol"}]}), encoding="utf-8")
    server = create_server(sessions_dir=home / "sessions", data_dir=data_dir)

    def fake_doctor(*, data_dir: Path, codex_home: Path) -> dict:
        assert data_dir == tmp_path / "data"
        assert codex_home == home
        return {"ok": True, "checks": []}

    monkeypatch.setattr("server.main.run_doctor", fake_doctor)

    async def verify() -> None:
        initial = (await server.call_tool("review_get_settings", {})).structured_content
        refreshed = await server.call_tool("review_get_settings", {"refresh_models": True})
        assert refreshed.structured_content == initial
        assert initial["default_model"] == MODEL_SOL
        assert initial["escalation_model"] == MODEL_ASTRA
        assert initial["reasoning_effort"] == "auto"
        assert [model["slug"] for model in initial["available_models"]] == ["custom-sol"]

        updates = {
            "routing_mode": "silent_best",
            "ui_locale": "ja-JP",
            "default_model": "custom-sol",
            "escalation_model": "custom-astra",
            "escalation_effort": "medium",
            "quota_guardrail_enabled": False,
            "quota_guardrail_threshold_pct": 35,
            "reasoning_effort": " HIGH ",
        }
        updated = (await server.call_tool("review_update_settings", updates)).structured_content
        assert updated == {**initial, **updates, "ui_locale": "ja", "reasoning_effort": "high"}
        with pytest.raises(ToolError, match="Invalid reasoning_effort"):
            await server.call_tool("review_update_settings", {"reasoning_effort": "extreme", "ui_locale": "en"})
        assert (await server.call_tool("review_get_settings", {})).structured_content == updated
        reset = (await server.call_tool("review_update_settings", {
            "default_model": "",
            "escalation_model": None,
            "reasoning_effort": "",
        })).structured_content
        assert reset == {**updated, "default_model": MODEL_SOL, "reasoning_effort": "auto"}
        assert (await server.call_tool("review_update_settings", {})).structured_content == reset
        await server.call_tool("review_update_settings", {"reasoning_effort": "max"})
        assert (await server.call_tool("review_update_settings", {"reasoning_effort": None})).structured_content == {
            **reset, "reasoning_effort": "max",
        }
        auto_reset = await server.call_tool("review_update_settings", {"reasoning_effort": " AUTO "})
        assert auto_reset.structured_content == reset
        listed = (await server.call_tool("review_list_sessions", {})).structured_content
        settings_fields = set(reset) - {"available_models"}
        assert {name: listed[name] for name in settings_fields} == {name: reset[name] for name in settings_fields}
        assert (await server.call_tool("review_run_doctor", {})).structured_content == {"ok": True, "checks": []}

        pruned = (await server.call_tool("review_prune_worktrees", {})).structured_content
        assert not pruned["removed"] and pruned["items"][0]["status"] == "unknown"
        assert idle.exists()

    asyncio.run(verify())


@pytest.mark.parametrize("tool", ["review_create_session", "review_send_followup"])
@pytest.mark.parametrize("requested,saved,expected_flag,expected_pending", [
    (" ULTRA ", "max", "ultra", "ultra"),
    (" AuTo ", "max", None, "max"),
    ("", "max", None, "max"),
    (None, "auto", None, None),
    ("extreme", "max", None, None),
])
def test_session_launch_reasoning_effort(
    tmp_path, followup_session, monkeypatch, tool, requested, saved, expected_flag, expected_pending,
) -> None:
    sessions_dir, session_id = followup_session
    data_dir = tmp_path / "data"
    save_settings(data_dir, reasoning_effort=saved)
    store = DelegationStore(data_dir)
    server = create_server(sessions_dir=sessions_dir, data_dir=data_dir)
    spawned = []

    class BackgroundProcess:
        def wait(self) -> int:
            return 0

    def spawn(command, **kwargs):
        run_id = command[command.index("--run-id") + 1]
        spawned.append(run_id)
        [round_rec] = store.get_by_run_id(run_id).rounds
        assert round_rec.reasoning_effort == expected_pending
        if expected_flag is None:
            assert "--reasoning-effort" not in command
        else:
            assert command[command.index("--reasoning-effort") + 1] == expected_flag
        return BackgroundProcess()

    monkeypatch.setattr("server.main.subprocess.Popen", spawn)

    async def verify() -> None:
        args = {"prompt": "Review the tests", "reasoning_effort": requested}
        if tool == "review_send_followup":
            args["session_id"] = session_id
        else:
            args["workspace_dir"] = str(tmp_path)
        result = (await server.call_tool(tool, args)).structured_content
        if requested == "extreme":
            assert result.keys() == {"started", "error"}
            assert result["started"] is False
            assert "Invalid reasoning_effort" in result["error"]
            assert spawned == store.load_all() == []
            return

        [run_id] = spawned
        assert result["started"] is True
        assert result["run_id"] == run_id
        lookup_id = result.get("session_id", run_id)
        session = await server.call_tool("review_get_session_detail", {"session_id": lookup_id})
        detail = session.structured_content["detail"]
        assert detail["turns"][-1]["effort"] == expected_pending
        if expected_pending is not None:
            assert detail["summary"]["reasoning_effort"] == expected_pending

    asyncio.run(verify())


def test_runtime_pointer_preserves_virtualenv_executable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    pointer = tmp_path / "antigravity-codex-review" / "runtime.json"
    data_dir = tmp_path / "data"
    executable = tmp_path / ".venv" / "bin" / "python"
    base_executable = tmp_path / "base" / "python"
    resolve = Path.resolve

    def resolve_executable(path: Path, *args, **kwargs) -> Path:
        return base_executable if path == executable else resolve(path, *args, **kwargs)

    monkeypatch.setattr("server.main.sys.executable", str(executable))
    monkeypatch.setattr(Path, "resolve", resolve_executable)

    _write_runtime_pointer(data_dir)

    runtime = json.loads(pointer.read_text(encoding="utf-8"))
    assert runtime["python_bin"] == str(executable)
    assert runtime["data_dir"] == str(data_dir.resolve())


@pytest.mark.parametrize("tool", ["review_create_session", "review_send_followup"])
@pytest.mark.parametrize("requested_model,expected_flag,expected_pending", [
    ("gpt-6.3-astra", "gpt-6.3-astra", "gpt-6.3-astra"),
    (" INHERIT ", "inherit", "inherit"),
    ("auto", None, None),
    ("", None, None),
    (None, None, None),
])
def test_session_launch_model_override(
    tmp_path, followup_session, monkeypatch, tool, requested_model, expected_flag, expected_pending,
) -> None:
    sessions_dir, session_id = followup_session
    data_dir = tmp_path / "data"
    store = DelegationStore(data_dir)
    server = create_server(sessions_dir=sessions_dir, data_dir=data_dir)
    spawned = []

    class BackgroundProcess:
        def wait(self) -> int:
            return 0

    def spawn(command, **kwargs):
        run_id = command[command.index("--run-id") + 1]
        spawned.append(run_id)
        [round_rec] = store.get_by_run_id(run_id).rounds
        assert round_rec.model == expected_pending
        if expected_flag is None:
            assert "--model" not in command
        else:
            assert command[command.index("--model") + 1] == expected_flag
        return BackgroundProcess()

    monkeypatch.setattr("server.main.subprocess.Popen", spawn)

    async def verify() -> None:
        args: dict[str, object] = {"prompt": "Check model override", "model": requested_model}
        if tool == "review_send_followup":
            args["session_id"] = session_id
        else:
            args["workspace_dir"] = str(tmp_path)
        result = (await server.call_tool(tool, args)).structured_content
        assert result["started"] is True
        assert len(spawned) == 1

    asyncio.run(verify())


def test_unexpected_exit_surfaces_stderr_log_tail(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    store = DelegationStore(data_dir)
    log_path = store.logs_dir / "run-crash.stderr.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("Traceback...\nRuntimeError: boom from wrapper\n", encoding="utf-8")

    store.start_round(
        run_id="run-crash",
        workspace_dir=str(tmp_path),
        prompt="Crash test",
        isolation_mode="read-only",
        pid=999_999_999,
        stderr_log_path=str(log_path),
    )
    rec = store.get_by_run_id("run-crash", verify_liveness=True)
    assert rec is not None
    assert rec.rounds[0].status == "failed"
    assert "RuntimeError: boom from wrapper" in (rec.rounds[0].error_summary or "")

    # Rejects stderr_log_path pointing outside logs_dir
    outside_secret = tmp_path / "outside.txt"
    outside_secret.write_text("SECRET_TOKEN_LEAK", encoding="utf-8")
    store.start_round(
        run_id="run-outside",
        workspace_dir=str(tmp_path),
        prompt="Outside path",
        isolation_mode="read-only",
        pid=999_999_999,
        stderr_log_path=str(outside_secret),
    )
    rec_out = store.get_by_run_id("run-outside", verify_liveness=True)
    assert rec_out is not None
    assert "SECRET_TOKEN_LEAK" not in (rec_out.rounds[0].error_summary or "")


def test_session_launch_rejects_incompatible_model_effort_combo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "codex"
    (home / "sessions").mkdir(parents=True)
    (home / "models_cache.json").write_text(json.dumps({
        "models": [
            {"slug": "gpt-6.3-astra", "priority": 1, "supported_reasoning_levels": ["low", "high", "persistent"]},
            {"slug": "gpt-6.2-sol", "priority": 2, "supported_reasoning_levels": ["low", "medium", "high"]},
        ]
    }), encoding="utf-8")
    server = create_server(sessions_dir=home / "sessions", data_dir=tmp_path / "data")
    monkeypatch.setattr("server.main.subprocess.Popen", lambda *a, **kw: pytest.fail("must reject before Popen"))

    res = asyncio.run(server.call_tool("review_create_session", {
        "workspace_dir": str(tmp_path),
        "prompt": "Check combo",
        "model": "gpt-6.2-sol",
        "reasoning_effort": "persistent",
    })).structured_content
    assert res["started"] is False
    assert "does not support reasoning_effort 'persistent'" in res["error"]


def test_session_worktree_diff_and_single_removal(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Codex Review"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "orbit@example.test"], cwd=repo, check=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    data_dir = tmp_path / "data"
    store = DelegationStore(data_dir)
    store.worktrees_dir.mkdir(parents=True)
    wt = store.worktrees_dir / "repo-run-wt"
    subprocess.run(["git", "worktree", "add", "-b", "codex-review/run-wt", str(wt), "HEAD"], cwd=repo, check=True, capture_output=True)
    (wt / "committed.py").write_text("c = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "committed.py"], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-m", "feat: branch commit"], cwd=wt, check=True, capture_output=True)
    (wt / "app.py").write_text("x = 2\n", encoding="utf-8")
    (wt / "新建文件.txt").write_text("hello untracked\n", encoding="utf-8")

    sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    store.start_round(
        run_id="run-wt",
        session_id=sid,
        workspace_dir=str(repo),
        worktree_path=str(wt),
        worktree_branch="codex-review/run-wt",
        prompt="Edit app",
        isolation_mode="worktree",
        pid=os.getpid(),
    )
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=data_dir)

    async def verify() -> None:
        diff_res = (await server.call_tool("review_get_worktree_diff", {"session_id": sid})).structured_content
        assert diff_res["available"] is True
        assert diff_res["branch"] == "codex-review/run-wt"
        assert any("app.py" in line for line in diff_res["status_lines"])
        assert any("新建文件.txt" in line for line in diff_res["status_lines"])
        assert any("feat: branch commit" in line for line in diff_res["unmerged_commits"])
        assert "-x = 1" in diff_res["diff"] and "+x = 2" in diff_res["diff"]
        assert "+hello untracked" in diff_res["diff"]

        # Running session refuses worktree removal
        refused = (await server.call_tool("review_remove_worktree", {"session_id": sid})).structured_content
        assert refused["removed"] is False
        assert wt.is_dir()

        store.update_round("run-wt", status="completed", ended=True)
        removed = (await server.call_tool("review_remove_worktree", {"session_id": sid})).structured_content
        assert not removed["removed"] and (wt / "新建文件.txt").exists()
        assert "dirty" in removed["error"]
        # Keep the unmerged commit even after the dirty files have been saved.
        subprocess.run(["git", "add", "."], cwd=wt, check=True)
        subprocess.run(["git", "commit", "-m", "save"], cwd=wt, check=True, capture_output=True)
        refused = (await server.call_tool("review_remove_worktree", {"session_id": sid})).structured_content
        assert not refused["removed"] and "unmerged" in refused["error"]
        subprocess.run(["git", "merge", "--ff-only", "codex-review/run-wt"], cwd=repo, check=True, capture_output=True)
        removed = (await server.call_tool("review_remove_worktree", {"session_id": sid})).structured_content
        assert removed["removed"] is True
        assert not wt.exists()
        updated_rec = store.get_by_session_id(sid)
        assert updated_rec is not None and updated_rec.worktree_path is None

    asyncio.run(verify())


def _write_minimal_rollout(path: Path, session_id: str, cwd: Path, prompt: str, reply: str | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {
            "timestamp": "2026-12-12T10:00:00.000Z",
            "type": "session_meta",
            "payload": {"id": session_id, "cwd": str(cwd), "originator": "codex_cli_rs"},
        },
        {
            "timestamp": "2026-12-12T10:00:01.000Z",
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": f"turn-{session_id}"},
        },
        {
            "timestamp": "2026-12-12T10:00:01.100Z",
            "type": "event_msg",
            "payload": {"type": "user_message", "message": prompt},
        },
    ]
    if reply is not None:
        lines.append({
            "timestamp": "2026-12-12T10:00:02.500Z",
            "type": "event_msg",
            "payload": {"type": "task_complete", "turn_id": f"turn-{session_id}", "last_agent_message": reply},
        })
    else:
        lines.append({
            "timestamp": "2026-12-12T10:00:02.000Z",
            "type": "event_msg",
            "payload": {"type": "turn_aborted", "turn_id": f"turn-{session_id}", "reason": "interrupted"},
        })
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")


def test_archive_unarchive_delete_desktop_sync_and_invalid_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex_home = tmp_path / "codex"
    sessions_dir = codex_home / "sessions" / "2026" / "12" / "12"
    archived_dir = codex_home / "archived_sessions"
    sessions_dir.mkdir(parents=True)
    archived_dir.mkdir(parents=True)
    data_dir = tmp_path / "data"
    dstore = DelegationStore(data_dir)

    good_sid = "11111111-1111-1111-1111-111111111111"
    desktop_arch_sid = "22222222-2222-2222-2222-222222222222"
    empty_sid = "33333333-3333-3333-3333-333333333333"
    running_sid = "44444444-4444-4444-4444-444444444444"

    good_file = sessions_dir / f"rollout-2026-12-12T10-00-00-{good_sid}.jsonl"
    _write_minimal_rollout(good_file, good_sid, tmp_path, "Normal question", "Normal answer")

    # Simulate a delegated session archived directly in Codex Desktop (file already in archived_sessions/)
    desktop_arch_file = archived_dir / f"rollout-2026-12-12T10-00-00-{desktop_arch_sid}.jsonl"
    _write_minimal_rollout(desktop_arch_file, desktop_arch_sid, tmp_path, "Desktop archived", "Done")
    dstore.start_round(
        run_id="run-desk", session_id=desktop_arch_sid, workspace_dir=str(tmp_path),
        prompt="Desktop archived", isolation_mode="read-only",
    )
    dstore.update_round("run-desk", status="completed", ended=True)

    # Empty aborted Codex rollout (invalid candidate)
    empty_file = sessions_dir / f"rollout-2026-12-12T10-01-00-{empty_sid}.jsonl"
    _write_minimal_rollout(empty_file, empty_sid, tmp_path, "Aborted prompt", None)

    # Orphan failed Review run with no Codex thread ID + saved output file (invalid candidate)
    out_file = dstore.outputs_dir / "run-orphan.md"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text("orphan", encoding="utf-8")
    dstore.start_round(
        run_id="run-orphan", session_id=None, workspace_dir=str(tmp_path),
        prompt="Failed before start", isolation_mode="read-only",
    )
    dstore.update_round("run-orphan", status="failed", full_output_path=str(out_file), ended=True)

    # Running delegation (must NEVER be archived/deleted/cleaned)
    dstore.start_round(
        run_id="run-live", session_id=running_sid, workspace_dir=str(tmp_path),
        prompt="Still running", isolation_mode="read-only", pid=os.getpid(),
    )

    def fake_archive(sid: str, **_kw):
        src = next((p for p in (codex_home / "sessions").rglob(f"*{sid}*.jsonl")), None)
        if src is not None:
            dst = archived_dir / src.name
            src.replace(dst)
        return {"ok": True, "via_rpc": True, "error": None}

    def fake_unarchive(sid: str, **_kw):
        src = next((p for p in archived_dir.rglob(f"*{sid}*.jsonl")), None)
        if src is not None:
            dst = sessions_dir / src.name
            src.replace(dst)
        return {"ok": True, "via_rpc": True, "error": None}

    def fake_delete(sid: str, **_kw):
        for root in (codex_home / "sessions", archived_dir):
            for p in root.rglob(f"*{sid}*.jsonl"):
                p.unlink(missing_ok=True)
        return {"ok": True, "via_rpc": True, "error": None}

    def fake_batch(sids: list[str], action: str, **_kw):
        fn = {"archive": fake_archive, "unarchive": fake_unarchive, "delete": fake_delete}[action]
        return {sid: fn(sid) for sid in sids}

    monkeypatch.setattr("server.main.archive_codex_thread", fake_archive)
    monkeypatch.setattr("server.main.unarchive_codex_thread", fake_unarchive)
    monkeypatch.setattr("server.main.delete_codex_thread", fake_delete)
    monkeypatch.setattr("server.main.batch_codex_thread_action", fake_batch)

    server = create_server(sessions_dir=codex_home / "sessions", data_dir=data_dir)

    async def verify() -> None:
        # 1. Desktop-archived delegation does NOT ghost-resurrect in active list, and DOES appear in archived list
        active_list = (await server.call_tool("review_list_sessions", {"archived": False})).structured_content
        active_ids = {s["session_id"] for s in active_list["sessions"]}
        assert desktop_arch_sid not in active_ids
        assert good_sid in active_ids
        assert empty_sid in active_ids
        assert "run-orphan" in active_ids
        assert active_list["archived_count"] == 1

        arch_list = (await server.call_tool("review_list_sessions", {"archived": True})).structured_content
        assert [s["session_id"] for s in arch_list["sessions"]] == [desktop_arch_sid]
        assert arch_list["sessions"][0]["archived"] is True

        # 2. Follow-up on archived session is rejected
        fu_res = (await server.call_tool("review_send_followup", {
            "session_id": desktop_arch_sid, "prompt": "try followup",
        })).structured_content
        assert fu_res["started"] is False
        assert "Restore" in fu_res["error"]

        # 3. Running session cannot be archived or deleted
        arch_live = (await server.call_tool("review_archive_session", {"session_id": running_sid, "archived": True})).structured_content
        assert arch_live["ok"] is False
        del_live = (await server.call_tool("review_delete_session", {"session_id": running_sid})).structured_content
        assert del_live["ok"] is False

        # 4. Archive then restore good_sid
        a_res = (await server.call_tool("review_archive_session", {"session_id": good_sid, "archived": True})).structured_content
        assert a_res["ok"] is True and a_res["via_rpc"] is True
        active_after = (await server.call_tool("review_list_sessions", {"archived": False})).structured_content
        assert good_sid not in {s["session_id"] for s in active_after["sessions"]}
        assert active_after["archived_count"] == 2

        u_res = (await server.call_tool("review_archive_session", {"session_id": good_sid, "archived": False})).structured_content
        assert u_res["ok"] is True
        active_restored = (await server.call_tool("review_list_sessions", {"archived": False})).structured_content
        assert good_sid in {s["session_id"] for s in active_restored["sessions"]}

        # 5. Preview invalid sessions finds empty_sid + run-orphan, NEVER good_sid or running_sid
        preview = (await server.call_tool("review_cleanup_invalid_sessions", {"action": "preview"})).structured_content
        preview_ids = {s["session_id"] for s in preview["sessions"]}
        assert preview_ids == {empty_sid, "run-orphan"}

        # 6. Delete all invalid sessions removes both rollout & orphan delegation but retains outputs by default
        cleaned = (await server.call_tool("review_cleanup_invalid_sessions", {"action": "delete"})).structured_content
        assert set(cleaned["processed"]) == {empty_sid, "run-orphan"}
        assert cleaned["errors"] == []
        assert not empty_file.exists()
        assert out_file.exists()
        assert dstore.get_by_run_id("run-orphan") is None

        # 7. Single delete on desktop_arch_sid removes both archived rollout and delegation
        del_arch = (await server.call_tool("review_delete_session", {"session_id": desktop_arch_sid})).structured_content
        assert del_arch["ok"] is True and del_arch["deleted"] is True
        assert not desktop_arch_file.exists()
        assert dstore.get_by_session_id(desktop_arch_sid) is None

    asyncio.run(verify())


def test_manual_quota_during_warm_cache_read_requires_one_live_query(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []

    def query(**kw):
        calls.append(kw["use_cache"])
        if kw["use_cache"]:
            started.set()
            assert release.wait(5)
            return _quota("recent_cache")
        return _quota("app_server")

    monkeypatch.setattr("server.main.query_codex_quota", query)
    server = create_server(sessions_dir=tmp_path / "sessions", data_dir=tmp_path / "data", warmup=True)

    async def verify():
        assert started.wait(3)
        reads = [asyncio.create_task(server.call_tool("review_get_quota", {"force_refresh": True})) for _ in range(2)]
        await asyncio.sleep(0.1)
        release.set()
        assert all(r.structured_content == _quota("app_server") for r in await asyncio.gather(*reads))
        assert calls == [True, False]

    asyncio.run(verify())


def test_desktop_paging_sync_and_stale_followup(tmp_path, followup_session, monkeypatch):
    sessions, sid = followup_session
    path = sessions / FIXTURE_PATH.name
    server = create_server(sessions_dir=sessions, data_dir=tmp_path / "data", warmup=False)
    monkeypatch.setattr("server.main.subprocess.Popen", lambda *a, **k: pytest.fail("stale launch"))

    def append(n):
        with path.open("a", encoding="utf8") as out:
            for event in ("task_started", "compacted", "task_complete"):
                out.write(json.dumps({"type": "compacted" if event == "compacted" else "event_msg",
                                      "payload": {"type": event, "turn_id": f"more-{n}"}}) + "\n")

    async def check():
        async def call(tool, **kw):
            return (await server.call_tool("review_" + tool, dict(session_id=sid, **kw))).structured_content

        for n in range(25):
            append(n)
        data = await call("get_session_detail", turn_limit=12)
        latest = data["detail"]
        assert latest["summary"]["round_count"] == 26
        assert latest["turns"][-1]["compacted"]
        previous = await call("get_session_detail", turn_limit=12, before_round=15)
        first = await call("get_session_detail", turn_limit=12, before_round=3)
        turns = first["detail"]["turns"] + previous["detail"]["turns"] + latest["turns"]
        assert [t["round_index"] for t in turns] == list(range(1, 27))
        append(26)
        result = await call("send_followup", prompt="Continue", expected_revision=data["meta_ts"])
        assert result["busy"] and not result["started"]
        delta = await call("poll_session_delta", after_cursor=latest["cursor"],
                           after_meta_ts=data["meta_ts"], turn_limit=12)
        assert delta["delta"]["summary"]["round_count"] == 27
        assert len(delta["delta"]["updated_turns"]) <= 12

    asyncio.run(check())
