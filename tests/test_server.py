"""Comprehensive regression tests for antigravity-codex-review MCP App server."""

from __future__ import annotations

import asyncio
from pathlib import Path

from server.delegation_store import DelegationStore, runtime_pointer_path
from server.main import APP_URI, create_server


def test_server_tools_and_0rtt_open(tmp_path: Path, monkeypatch) -> None:
    html_file = tmp_path / "index.html"
    html_file.write_text("<!doctype html><html><body>v1</body></html>", encoding="utf-8")

    # Keep background quota queries out of tests that patch process creation.
    monkeypatch.setattr("server.main.read_cached_codex_quota", lambda **kw: ({"codex": {"available": True}}, True))
    srv = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=html_file,
        data_dir=tmp_path / "data",
        warmup=False,
    )

    tools = {t.name: t for t in srv._tool_manager.list_tools()}
    expected = {
        "open_codex_review",
        "review_bootstrap",
        "review_organization",
        "review_list_sessions",
        "review_create_project",
        "review_get_session_detail",
        "review_poll_session_delta",
        "review_create_session",
        "review_send_followup",
        "review_cancel_delegation",
        "review_get_quota",
        "review_set_routing_mode",
        "review_set_ui_locale",
        "review_get_settings",
        "review_update_settings",
        "review_run_doctor",
        "review_prune_worktrees",
        "review_get_worktree_diff",
        "review_remove_worktree",
        "review_archive_session",
        "review_delete_session",
        "review_cleanup_invalid_sessions",
        "review_get_overview",
    }
    assert expected.issubset(set(tools.keys()))

    res = tools["open_codex_review"].fn()
    sc = res.structured_content
    assert isinstance(sc, dict)
    assert "initial_payload" in sc
    assert sc["initial_payload"]["sessions"] == []
    assert sc["initial_payload"]["has_more"] is False


def test_html_cache_hit_invalidation_and_escape(tmp_path: Path) -> None:
    html_file = tmp_path / "index.html"
    html_file.write_text("<html>v1</html>", encoding="utf-8")

    srv = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=html_file,
        data_dir=tmp_path / "data",
        warmup=False,
    )
    res_obj = srv._resource_manager._resources[APP_URI]
    first = res_obj.fn()
    assert first == "<html>v1</html>"

    # Update file (different size/mtime) -> cache must invalidate immediately
    html_file.write_text("<html>version-2-updated</html>", encoding="utf-8")
    second = res_obj.fn()
    assert second == "<html>version-2-updated</html>"

    # Missing file with HTML special chars in path must be escaped
    bad_path = tmp_path / "<script>alert(1)</script>.html"
    srv2 = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=bad_path,
        data_dir=tmp_path / "data2",
        warmup=False,
    )
    fallback = srv2._resource_manager._resources[APP_URI].fn()
    assert "<script>" not in fallback
    assert "&lt;script&gt;" in fallback


def test_c1_startup_grace_period_preserves_reserved_round(tmp_path: Path) -> None:
    """Reserved round with source_model='Codex Review' and pid=None must stay running during grace window."""
    store = DelegationStore(data_dir=tmp_path / "data")
    store.start_round(
        run_id="run-grace001",
        session_id=None,
        workspace_dir=str(tmp_path),
        prompt="请审核数学推导",
        isolation_mode="read-only",
        source_model="Codex Review",
        title="数学复核",
    )
    records = store.load_all(verify_liveness=True)
    assert len(records) == 1
    assert records[0].rounds[0].status == "running"


def test_m6_bootstrap_does_not_pollute_list_cache(tmp_path: Path, monkeypatch) -> None:
    """Calling review_bootstrap(include_overview=True) must never mutate cached _session_list_payload."""
    # Keep background quota queries out of tests that patch process creation.
    monkeypatch.setattr("server.main.read_cached_codex_quota", lambda **kw: ({"codex": {"available": True}}, True))
    srv = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=tmp_path / "index.html",
        data_dir=tmp_path / "data",
        warmup=False,
    )
    tools = {t.name: t for t in srv._tool_manager.list_tools()}

    boot = tools["review_bootstrap"].fn(limit=25, include_overview=True).structured_content
    assert boot["overview"] is not None

    listed = asyncio.run(tools["review_list_sessions"].fn(limit=25, offset=0)).structured_content
    assert "overview" not in listed
    assert "quota" not in listed


def test_c4_cleanup_respects_explicit_session_ids(tmp_path: Path) -> None:
    """Batch cleanup with explicit session_ids must only process approved IDs."""
    store = DelegationStore(data_dir=tmp_path / "data")
    for rid in ("run-bad1", "run-bad2"):
        store.start_round(
            run_id=rid,
            session_id=None,
            workspace_dir=str(tmp_path),
            prompt="test",
            isolation_mode="read-only",
            source_model="Codex Review",
            title=rid,
        )
        store.update_round(rid, status="failed", error_summary="boom", ended=True)

    srv = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=tmp_path / "index.html",
        data_dir=tmp_path / "data",
        warmup=False,
    )
    tools = {t.name: t for t in srv._tool_manager.list_tools()}
    preview = tools["review_cleanup_invalid_sessions"].fn(action="preview").structured_content
    assert preview["count"] == 2

    res = tools["review_cleanup_invalid_sessions"].fn(
        action="archive",
        session_ids=["run-bad1"],
    ).structured_content
    assert res["processed"] == ["run-bad1"]

    # run-bad2 must remain unarchived
    rec2 = store.get_by_run_id("run-bad2", verify_liveness=False)
    assert rec2 is not None and rec2.archived is False


def test_runtime_isolation() -> None:
    ptr = runtime_pointer_path()
    assert "antigravity-codex-review" in str(ptr)
    assert "agy-codex-orbit" not in str(ptr)
    assert asyncio is not None


def test_all_mcp_tool_names_fit_antigravity_64_char_limit(tmp_path: Path) -> None:
    import re

    srv = create_server(
        sessions_dir=tmp_path / "sessions",
        html_path=tmp_path / "index.html",
        data_dir=tmp_path / "data",
        warmup=False,
    )
    pattern = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
    prefix = "mcp_antigravity-codex-review_cr_"
    tools = asyncio.run(srv.list_tools())
    assert len(tools) >= 22
    for tool in tools:
        full_name = prefix + tool.name
        assert pattern.match(full_name), f"{full_name} ({len(full_name)} chars) violates Antigravity 64-char limit"


def test_release_identity():
    import json
    import tomllib
    root = Path(__file__).resolve().parents[1]

    def load(name):
        return json.loads((root / name).read_text(encoding="utf-8"))

    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    for file in ("plugin.json", "ui/package.json", "ui/package-lock.json"):
        assert load(file)["version"] == version
    assert load("plugin.json")["name"] == "antigravity-codex-review"
    assert list(load("mcp_config.json")["mcpServers"]) == ["cr"]
    assert load("ui/package-lock.json")["packages"][""]["version"] == version
    for file in ("dist/index.html", "server/main.py", "server/codex_desktop.py",
                 "ui/src/mcp.ts", "ui/src/components/SettingsModal.tsx"):
        assert version in (root / file).read_text(encoding="utf-8"), file


def test_assignment_settings_and_filters(tmp_path, monkeypatch):
    from server.models import SessionSummary

    sessions = [
        SessionSummary(session_id=str(i), title="任务", project_dir=str(tmp_path), project_name="测试",
                       is_delegated=i < 2, activity="failed" if i == 1 else "completed")
        for i in range(3)
    ]
    monkeypatch.setattr("server.main.SessionStore.list_sessions", lambda *a, **kw: sessions)
    srv = create_server(sessions_dir=tmp_path / "sessions", data_dir=tmp_path / "data")
    tools = {t.name: t.fn for t in srv._tool_manager.list_tools()}
    for status, ids in (("delegated", ["0", "1"]), ("local", ["2"]), ("failed", ["1"])):
        rows = asyncio.run(tools["review_list_sessions"](status=status)).structured_content["sessions"]
        assert [s["session_id"] for s in rows] == ids
    patch = dict(quota_warn_5h=25, quota_warn_7d=12, weekly_guardrail=True, desktop_sync_enabled=False)
    tools["review_update_settings"](**patch)
    saved = tools["review_get_settings"]().structured_content
    assert {key: saved[key] for key in patch} == patch


def test_history_search_pagination_pins_and_cleanup(tmp_path):
    import json
    import os
    from server.session_store import SessionStore, MAX_PARSED_SESSIONS
    root = tmp_path / "sessions"
    root.mkdir()
    data = tmp_path / "data"
    for i in range(1010):
        path = root / f"rollout-{i}.jsonl"
        path.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": f"id-{i:04}", "cwd": str(tmp_path / ("old" if i == 0 else "new")),
            "source": "vscode"}}) + "\n", encoding="utf-8")
        os.utime(path, (1700000000+i, 1700000000+i))
    store = SessionStore(sessions_dir=root, delegation_store=DelegationStore(data_dir=data))
    assert [s.session_id for s in store.list_sessions(query="id-0000", limit=25)] == ["id-0000"]
    assert len(store._states_by_path) <= MAX_PARSED_SESSIONS
    assert len(json.loads((data / "session_summary_cache.json").read_text(encoding="utf-8"))["entries"]) == 1010
    srv = create_server(sessions_dir=root, data_dir=data)
    tools = {t.name: t.fn for t in srv._tool_manager.list_tools()}
    def listing(**kw):
        return asyncio.run(tools["review_list_sessions"](**kw))
    first = listing(limit=25, pinned_ids=["id-0000"]).structured_content
    assert first["pinned_sessions"][0]["session_id"] == "id-0000"
    assert len(first["sessions"]) == 25 and first["has_more"]
    assert listing(project_dir=str(tmp_path/"old")).structured_content["sessions"][0]["session_id"] == "id-0000"
    pages = [listing(offset=i, limit=200).structured_content for i in range(0,1010,200)]
    assert len({s["session_id"] for page in pages for s in page["sessions"]}) == 1010
    assert not pages[-1]["has_more"]
    assert store.find_invalid_sessions(selected={"id-0000"})[0]["session_id"] == "id-0000"
