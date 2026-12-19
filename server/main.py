"""Codex Review native Antigravity MCP App server (stdio)."""

from __future__ import annotations

import argparse
import asyncio
import atexit
from concurrent.futures import Future
import html as html_lib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

# Ensure repository root is importable when launched directly via script path.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp import types
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from server.organization import Organizer
from server.reading import compact
from server.codex_desktop import (
    prompt_title, QuotaConnection,
    archive_codex_thread,
    batch_codex_thread_action,
    delete_codex_thread,
    query_codex_quota,
    read_cached_codex_quota,
    read_codex_model_catalog,
    read_rollout_fallback_quota_status,
    unarchive_codex_thread,
)
from server.delegation_store import (
    DelegationStore, shared_workspace_diff,
    _atomic_write_json,
    get_session_worktree_diff,
    prune_idle_worktrees,
    remove_session_worktree,
    resolve_data_dir,
    runtime_pointer_path,
    utc_now_iso,
)
from server.doctor import run_doctor
from server.models import IsolationMode
from server.overview_builder import build_profile_overview
from server.process_control import cancel_delegation
from server.routing_policy import (
    DEFAULT_REASONING_EFFORT,
    MODEL_INHERIT,
    ROUTING_MODE_LABELS,
    VALID_REASONING_EFFORT_SETTINGS,
    ReviewSettings,
    _normalize_reasoning_effort,
    load_settings,
    save_routing_mode,
    save_settings,
    save_ui_locale,
)
from server.session_store import SessionStore, default_codex_home

APP_URI = "ui://antigravity-codex-review/app.html"
APP_MIME = "text/html;profile=mcp-app"
QUOTA_MAX_AGE_SECONDS = 60.0
MAX_STORED_STDERR_LOGS = 100
DEFAULT_PAGE_SIZE = 25

PANE_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Codex Review", "hideFloatingComposer": True},
            {"type": "global", "title": "Codex Review"},
        ]
    },
}

APP_ONLY_META: dict[str, Any] = {
    "ui": {"visibility": ["app"]},
}


def _resolve_html_path(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit
    env_html = os.environ.get("CODEX_REVIEW_APP_HTML")
    if env_html:
        return Path(env_html)
    candidates = [
        _REPO_ROOT / "dist" / "index.html",
        _REPO_ROOT / "dist" / "app.html",
    ]
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def _write_runtime_pointer(data_dir: Path | None) -> None:
    if data_dir is None:
        return
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(
            runtime_pointer_path(),
            {
                "data_dir": str(data_dir.resolve()),
                # POSIX venv executables can be symlinks to the base interpreter.
                "python_bin": str(Path(sys.executable).absolute()),
                "delegate_cli": str((_REPO_ROOT / "server" / "delegate_cli.py").resolve()),
            },
        )
    except OSError:
        # Non-fatal: server continues operating with its configured data_dir.
        pass


def _safe_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _prune_old_logs(logs_dir: Path, *, max_keep: int = MAX_STORED_STDERR_LOGS) -> None:
    try:
        files = [p for p in logs_dir.iterdir() if p.is_file() and p.name.endswith(".stderr.log")]
    except OSError:
        return
    if len(files) <= max_keep:
        return
    files.sort(key=_safe_mtime_ns, reverse=True)
    for stale in files[max_keep:]:
        with suppress(OSError):
            stale.unlink(missing_ok=True)


def _reap_delegation(
    process: subprocess.Popen,
    prompt_path: Path,
    stderr_log_path: Path | None = None,
    logs_dir: Path | None = None,
) -> None:
    rc = process.wait()
    with suppress(OSError):
        prompt_path.unlink(missing_ok=True)
    if stderr_log_path is not None:
        with suppress(OSError):
            if rc == 0 or (stderr_log_path.is_file() and stderr_log_path.stat().st_size == 0):
                stderr_log_path.unlink(missing_ok=True)
    if logs_dir is not None:
        _prune_old_logs(logs_dir)


def _read_projects(path: Path) -> list[dict[str, str]]:
    """Read the saved project entries, keeping invalid files intact for recovery."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    projects = payload.get("projects") if isinstance(payload, dict) else None
    if not isinstance(projects, list) or any(
        not isinstance(project, dict) or not all(
            isinstance(project.get(key), str) for key in ("project_dir", "project_name", "created_at")
        )
        for project in projects
    ):
        raise ValueError("Invalid projects.json format.")
    return projects


def _resolve_workspace_dir(workspace_dir: str, *, create_if_missing: bool = False) -> Path:
    """Expand and resolve a workspace path, optionally creating its directory."""
    if not workspace_dir.strip():
        raise ValueError("Workspace directory is required.")
    resolved = Path(workspace_dir.strip()).expanduser().resolve()
    if create_if_missing and not resolved.exists():
        resolved.mkdir(parents=True, exist_ok=True)
    if not resolved.is_dir():
        raise ValueError(f"Workspace path is not an existing directory: {resolved}")
    return resolved


def create_server(
    *,
    sessions_dir: Path | None = None,
    session_index_path: Path | None = None,
    html_path: Path | None = None,
    data_dir: Path | None = None,
    write_pointer: bool = False,
    warmup: bool = False,
) -> MCPServer:
    resolved_data_dir = resolve_data_dir(data_dir)
    if write_pointer:
        _write_runtime_pointer(resolved_data_dir)

    delegation_store = DelegationStore(data_dir=resolved_data_dir)
    store = SessionStore(
        sessions_dir=sessions_dir,
        session_index_path=session_index_path,
        delegation_store=delegation_store,
    )
    mcp = MCPServer(
        name="Codex Review",
        version="0.3.5",
    )
    quota_cache: dict[str, Any] = {"ts": 0.0, "data": None}
    quota_refresh_lock = threading.Lock()
    quota_pending: Future[dict[str, Any]] | None = None
    quota_force_requested = False
    quota_connection = QuotaConnection() if warmup else None
    if quota_connection:
        atexit.register(quota_connection.close)
    followup_lock = threading.Lock()
    projects_path = resolved_data_dir / "projects.json"
    projects_lock = threading.Lock()

    def _refresh_quota(*, force: bool = False) -> Future[dict[str, Any]]:
        # Bootstrap, warmup and overlapping panels share the same live query.
        nonlocal quota_pending, quota_force_requested
        with quota_refresh_lock:
            if quota_pending is not None and not quota_pending.done():
                quota_force_requested |= force
                return quota_pending
            pending: Future[dict[str, Any]] = Future()
            if quota_connection is None and not force and quota_cache["data"] is not None and (
                time.monotonic() - quota_cache["ts"] < QUOTA_MAX_AGE_SECONDS
            ):
                pending.set_result(quota_cache["data"])
                return pending
            quota_pending = pending
            quota_force_requested = force

        def refresh() -> None:
            nonlocal quota_pending
            try:
                allow_cache = quota_connection is not None and not force
                while True:
                    data = query_codex_quota(
                        codex_home=store.sessions_dir.parent, data_dir=resolved_data_dir, use_cache=allow_cache,
                        **({"connection": quota_connection, "max_age_seconds": 10} if quota_connection else {}),
                    )
                    with quota_refresh_lock:
                        # A manual click can arrive during an automatic account/cache lookup.
                        # Share one live follow-up among all callers in that case.
                        if allow_cache and quota_force_requested and data.get("codex", {}).get("source") == "recent_cache":
                            allow_cache = False
                            continue
                        quota_cache.update(ts=time.monotonic(), data=data)
                        quota_pending = None
                        break
                pending.set_result(data)
            except Exception as exc:
                pending.set_exception(exc)

        try:
            threading.Thread(target=refresh, daemon=True).start()
        except RuntimeError as exc:
            pending.set_exception(exc)
        return pending

    def _read_quota_without_live_query() -> tuple[dict[str, Any] | None, bool]:
        # New panels must establish the active identity before displaying any prior reading.
        if quota_connection is not None:
            return None, False
        with quota_refresh_lock:
            memory_data = quota_cache["data"]
            memory_recent = time.monotonic() - quota_cache["ts"] < QUOTA_MAX_AGE_SECONDS
        memory_codex = memory_data.get("codex", {}) if memory_data is not None else {}
        memory_available = memory_codex.get("available") is True
        # A live query can itself fall back to historical rollout data.
        if memory_available and memory_recent and memory_codex.get("source") != "rollout_cache":
            return memory_data, True
        disk_cache = read_cached_codex_quota(data_dir=resolved_data_dir, allow_stale=True)
        if disk_cache is not None and disk_cache[1]:
            return disk_cache
        if memory_available:
            return memory_data, False
        if disk_cache is not None:
            return disk_cache
        fallback = read_rollout_fallback_quota_status(store.sessions_dir.parent)
        return (fallback if fallback is not None else memory_data), False

    html_cache: dict[str, Any] = {"key": None, "content": ""}
    html_cache_lock = threading.Lock()
    catalog_cache: dict[str, Any] = {"mtime_ns": -1, "catalog": None, "efforts": []}
    list_cache: dict[str, Any] = {}
    list_cache_gen = 0
    list_cache_lock = threading.Lock()
    LIST_CACHE_TTL_SECONDS = 2.0

    def _invalidate_list_cache() -> None:
        nonlocal list_cache_gen
        with list_cache_lock:
            list_cache_gen += 1
            list_cache.clear()

    def _get_cached_catalog(force: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
        codex_home = store.sessions_dir.parent
        models_file = codex_home / "models_cache.json"
        mtime = _safe_mtime_ns(models_file)
        if not force and catalog_cache["catalog"] is not None and catalog_cache["mtime_ns"] == mtime:
            return catalog_cache["catalog"], catalog_cache["efforts"]
        items = read_codex_model_catalog(codex_home)
        efforts: list[str] = []
        seen: set[str] = set()
        for entry in items:
            for eff in entry.get("efforts") or ():
                if isinstance(eff, str):
                    low = eff.strip().lower()
                    if low and low not in seen:
                        seen.add(low)
                        efforts.append(low)
        catalog_cache["mtime_ns"] = mtime
        catalog_cache["catalog"] = items
        catalog_cache["efforts"] = efforts
        return items, efforts

    @mcp.resource(
        APP_URI,
        name="Codex Review",
        description="Lightweight Antigravity MCP App for local OpenAI Codex code & math review and live monitoring.",
        mime_type=APP_MIME,
        meta={"ui": {"prefersBorder": False}},
    )
    def codex_review_app_html() -> str:
        target = _resolve_html_path(html_path).resolve(strict=False)
        with html_cache_lock:
            try:
                st = target.stat()
            except OSError:
                escaped = html_lib.escape(str(target))
                return (
                    "<!doctype html><html><body style='font-family:sans-serif;padding:16px'>"
                    "<h3>Codex Review UI bundle not found</h3>"
                    f"<p>Expected built single-file HTML at <code>{escaped}</code>. "
                    "Run <code>npm run build</code> inside <code>ui/</code>.</p>"
                    "</body></html>"
                )
            cache_key = (str(target), st.st_mtime_ns, st.st_size)
            if html_cache["key"] == cache_key and html_cache["content"]:
                return html_cache["content"]
            try:
                content = target.read_text(encoding="utf-8")
            except OSError:
                escaped = html_lib.escape(str(target))
                return (
                    "<!doctype html><html><body style='font-family:sans-serif;padding:16px'>"
                    "<h3>Codex Review UI bundle unreadable</h3>"
                    f"<p>Could not read <code>{escaped}</code>.</p>"
                    "</body></html>"
                )
            html_cache["key"] = cache_key
            html_cache["content"] = content
            return content

    @mcp.tool(
        name="open_codex_review",
        title="Codex Review",
        description=(
            "Open or focus the Codex Review panel to monitor local OpenAI Codex sessions and review outputs in real time. "
            "Pass focus_running=True when dispatching a task so the auxiliary pane shows live progress automatically."
        ),
        meta=PANE_META,
        structured_output=False,
    )
    def open_codex_review(
        session_id: str | None = None,
        query: str | None = None,
        focus_running: bool = False,
        workspace_dir: str | None = None,
    ) -> types.CallToolResult:
        resolved_session_id = session_id
        norm_target = os.path.normcase(os.path.normpath(workspace_dir)) if workspace_dir else None
        if resolved_session_id is None and focus_running:
            for delegation in delegation_store.load_all(verify_liveness=True):
                if delegation.rounds and delegation.rounds[-1].status == "running" and (
                    norm_target is None
                    or os.path.normcase(os.path.normpath(delegation.workspace_dir)) == norm_target
                ):
                    resolved_session_id = delegation.session_id or delegation.record_id
                    break
        initial_list = _session_list_payload(query or "", DEFAULT_PAGE_SIZE, offset=0, archived=False,
                                              project_dir=workspace_dir or "")
        if resolved_session_id is None and focus_running:
            running = [s for s in initial_list["sessions"] if s.get("status") == "running"]
            if norm_target is not None:
                matched = [
                    s
                    for s in running
                    if s.get("project_dir")
                    and os.path.normcase(os.path.normpath(s["project_dir"])) == norm_target
                ]
                running = matched
            if running:
                running.sort(key=lambda s: (0 if s.get("is_delegated") else 1))
                resolved_session_id = running[0]["session_id"]

        quota, is_fresh = _read_quota_without_live_query()
        if not is_fresh:
            _refresh_quota()

        bootstrap = {
            "initial_session_id": resolved_session_id,
            "initial_query": query,
            "focus_running": bool(focus_running),
            "preferred_workspace": workspace_dir,
            "sessions_dir": str(store.sessions_dir),
            "initial_payload": {
                **initial_list,
                "settings": _settings_payload(load_settings(resolved_data_dir, extra_efforts=_catalog_efforts())),
                "quota": quota,
                "quota_stale": not is_fresh,
            },
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Opened Codex Review.")],
            structured_content=bootstrap,
        )

    def _session_list_payload(
        query: str,
        limit: int,
        *,
        offset: int = 0,
        archived: bool = False,
        project_dir: str = "",
        status: str = "",
        pinned_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        clamped_limit = max(1, min(limit, 200))
        clamped_offset = max(0, offset)
        norm_proj = os.path.normcase(os.path.normpath(project_dir.strip())) if project_dir.strip() else ""
        norm_status = status.strip().lower()
        pins = frozenset(pinned_ids or ())
        cache_key = (query, clamped_limit, clamped_offset, bool(archived), norm_proj, norm_status, pins)
        now = time.monotonic()
        with list_cache_lock:
            gen_before = list_cache_gen
            cached = list_cache.get(cache_key)
            if cached is not None and (now - cached[0]) < LIST_CACHE_TTL_SECONDS:
                return dict(cached[1])

        fetch_count = None if norm_status or pins else (clamped_offset + clamped_limit + 1)
        all_fetched, archived_count, running_ids = store.listing(query=query, limit=fetch_count, archived=archived, project_dir=norm_proj)
        if norm_status == "local":
            all_fetched = [s for s in all_fetched if not s.is_delegated]
        elif norm_status == "delegated":
            all_fetched = [s for s in all_fetched if s.is_delegated]
        elif norm_status == "failed":
            all_fetched = [s for s in all_fetched if s.status == "aborted" or s.activity in ("cancelled", "failed")]
        elif norm_status:
            all_fetched = [s for s in all_fetched if s.status == norm_status]

        # Pins are returned separately so they never shift pagination offsets.
        pinned = [s for s in all_fetched if s.session_id in pins] if pins else []
        has_more = len(all_fetched) > clamped_offset + clamped_limit
        sessions = all_fetched[clamped_offset : clamped_offset + clamped_limit]
        projects = []
        if not archived:
            with suppress(OSError, ValueError):
                projects = _read_projects(projects_path)
            q = query.strip().casefold()
            if q:
                projects = [
                    project for project in projects
                    if q in project["project_dir"].casefold() or q in project["project_name"].casefold()
                ]
        result = {
            "sessions": [s.model_dump(mode="json") for s in sessions],
            **({"pinned_sessions": [s.model_dump(mode="json") for s in pinned]} if pins else {}),
            "offset": clamped_offset,
            "limit": clamped_limit,
            "has_more": has_more,
            "projects": projects,
            "archived": archived,
            "archived_count": archived_count,
            "running_ids": running_ids,
            "sessions_dir": str(store.sessions_dir),
            "sessions_dir_exists": store.sessions_dir.exists() or len(sessions) > 0,
        }
        finished_at = time.monotonic()
        with list_cache_lock:
            # A temporary run ID can become a canonical thread between two polls.
            if list_cache_gen == gen_before and not any(s.status == "running" for s in sessions + pinned):
                if len(list_cache) > 32:
                    list_cache.clear()
                list_cache[cache_key] = (finished_at, result)
        return dict(result)

    @mcp.tool(
        name="review_list_sessions",
        title="List Codex sessions",
        description="App-only tool: list local Codex sessions and active delegations with optional search, project/status filter, pagination, and archived filter.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_list_sessions(
        query: str = "",
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        archived: bool = False,
        project_dir: str = "",
        status: str = "",
        pinned_ids: list[str] | None = None,
    ) -> types.CallToolResult:
        payload = {
            **_session_list_payload(
                query,
                limit,
                offset=offset,
                archived=bool(archived),
                project_dir=project_dir,
                status=status,
                pinned_ids=pinned_ids,
            ),
            **load_settings(resolved_data_dir, extra_efforts=_catalog_efforts()).to_dict(),
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"{len(payload['sessions'])} sessions")],
            structured_content=payload,
        )

    @mcp.tool(
        name="review_create_project",
        title="Create Review project",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_create_project(workspace_dir: str, create_if_missing: bool = False) -> types.CallToolResult:
        """Add a workspace directory to Codex Review's project list."""
        try:
            resolved = _resolve_workspace_dir(workspace_dir, create_if_missing=create_if_missing)
            project_dir = str(resolved)
            project_name = resolved.name or project_dir
            project_key = os.path.normcase(os.path.normpath(project_dir))
            with projects_lock:
                projects = _read_projects(projects_path)
                if not any(os.path.normcase(os.path.normpath(p["project_dir"])) == project_key for p in projects):
                    projects.append({
                        "project_dir": project_dir,
                        "project_name": project_name,
                        "created_at": utc_now_iso(),
                    })
                    _atomic_write_json(projects_path, {"projects": projects})
                    _invalidate_list_cache()
        except (OSError, RuntimeError, ValueError) as exc:
            error = str(exc)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=error)],
                structured_content={"created": False, "error": error},
            )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Project added.")],
            structured_content={"created": True, "project_dir": project_dir, "project_name": project_name},
        )

    @mcp.tool(
        name="review_get_session_detail",
        title="Get Codex session detail",
        description="App-only tool: fetch full parsed detail, delegation metadata, and current byte cursor.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_get_session_detail(session_id: str, turn_limit: int = 0, before_round: int = 0,
                                  lightweight: bool = False, rebuild: bool = False) -> types.CallToolResult:
        if rebuild:
            _invalidate_list_cache()
        reader = store.rebuild_page if rebuild else store.page
        detail, meta_ts = reader(session_id, turn_limit, before_round)
        if detail and lightweight:
            detail = detail.model_copy(update={"turns":compact(detail.turns)})
        payload = {
            "found": detail is not None,
            "meta_ts": meta_ts,
            "detail": detail.model_dump(mode="json") if detail is not None else None,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="ok" if detail else "not found")],
            structured_content=payload,
        )

    @mcp.tool(name="review_read_turn", title="Read one expanded turn", meta=APP_ONLY_META, structured_output=False)
    def review_read_turn(session_id: str, number: int, turn_id: str, revision: str, offset: int = 0) -> types.CallToolResult:
        content = store.expand(session_id, number, turn_id, revision)
        start = max(0,offset)
        end = start + 65536
        return types.CallToolResult(content=[types.TextContent(type="text",text="ok")],
            structured_content={"part":content[start:end],"next":end if end<len(content) else 0})

    @mcp.tool(
        name="review_poll_session_delta",
        title="Poll Codex session delta",
        description="App-only tool: incrementally read appended rollout records or delegation updates.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_poll_session_delta(
        session_id: str,
        after_cursor: int = 0,
        after_meta_ts: str = "",
        turn_limit: int = 0,
        lightweight: bool = False,
    ) -> types.CallToolResult:
        delta, meta_ts = store.poll_session_delta(
            session_id,
            after_cursor=max(0, after_cursor),
            after_meta_ts=after_meta_ts,
        )
        if delta and delta.changed:
            _invalidate_list_cache()
            if delta.reset and turn_limit > 0:
                delta = delta.model_copy(update={"updated_turns": delta.updated_turns[-turn_limit:]})
        if delta and lightweight:
            delta.updated_turns = compact(delta.updated_turns)
        payload = {
            "found": delta is not None,
            "meta_ts": meta_ts,
            "delta": delta.model_dump(mode="json") if delta is not None else None,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="ok" if delta else "not found")],
            structured_content=payload,
        )

    def launch_error(error: str, *, busy: bool = False) -> types.CallToolResult:
        payload = {"started": False, "error": error}
        if busy:
            payload["busy"] = True
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=error)],
            structured_content=payload,
        )

    def _catalog_efforts(catalog: list[dict[str, Any]] | None = None) -> list[str]:
        if catalog is None:
            return _get_cached_catalog()[1]
        efforts: list[str] = []
        seen: set[str] = set()
        for entry in catalog:
            for eff in entry.get("efforts") or ():
                if isinstance(eff, str):
                    low = eff.strip().lower()
                    if low and low not in seen:
                        seen.add(low)
                        efforts.append(low)
        return efforts

    @mcp.tool(name="review_preview_route", title="Preview model selection", meta=APP_ONLY_META, structured_output=False)
    def review_preview_route(mode: str = "workspace-write", model: str = "", reasoning_effort: str = "",
                             previous_model: bool = False, task_tier: str = "standard") -> types.CallToolResult:
        from server.delegate_cli import _resolve_settings_route, _remaining_5h, effective_selection
        catalog, efforts = _get_cached_catalog()
        settings = load_settings(resolved_data_dir, extra_efforts=efforts)
        with quota_refresh_lock:
            quota = quota_cache["data"] if time.monotonic()-quota_cache["ts"] < 60 else None
        quota = quota or {}
        route = _resolve_settings_route(settings,settings.routing_mode,task_tier,mode,
            _remaining_5h(quota), reasoning_effort or None, weekly=_remaining_5h(quota,10080),extra_efforts=efforts)
        chosen, depth, note = effective_selection(settings,route,model or None,reasoning_effort or None,
            mode,catalog,efforts,previous=previous_model,quota=quota)
        reason = (note or ("previous" if previous_model else "manual")) if model else (route.guardrail_note or route.reason)
        return types.CallToolResult(content=[types.TextContent(type="text",text="ok")],structured_content={
            "model":chosen,"effort":depth,"reason":reason,"confirm":not model and route.requires_confirmation,
            "upgrade":route.recommended_model,"upgrade_effort":route.recommended_effort,
            "guarded":bool((not model and route.guardrail_triggered) or (previous_model and chosen!=model)),
        })

    def launch_delegation(
        *,
        workspace_dir: Path,
        prompt: str,
        isolation_mode: IsolationMode,
        title: str,
        web_search: bool,
        session_id: str | None = None,
        snapshot: str = "",
        previous_model: bool = False,
        task_tier: str = "standard",
        model: str | None = None,
        reasoning_effort: str | None = None,
    ) -> types.CallToolResult:
        """Reserve a round before starting its detached CLI wrapper."""
        if task_tier not in ("light","standard","complex"):
            return launch_error("Invalid task tier.")
        catalog = read_codex_model_catalog(store.sessions_dir.parent)
        extra_efforts = _catalog_efforts(catalog)
        normalized = (
            DEFAULT_REASONING_EFFORT
            if reasoning_effort is None
            else _normalize_reasoning_effort(reasoning_effort, extra_efforts=extra_efforts)
        )
        if normalized is None:
            allowed = sorted({*VALID_REASONING_EFFORT_SETTINGS, *extra_efforts})
            return launch_error(
                f"Invalid reasoning_effort {reasoning_effort!r}. "
                f"Choose from {', '.join(allowed)}."
            )
        explicit_effort = normalized if normalized != DEFAULT_REASONING_EFFORT else None
        saved_settings = load_settings(resolved_data_dir, extra_efforts=extra_efforts)
        initial_effort = explicit_effort
        if initial_effort is None:
            saved_effort = saved_settings.effort_for_model((model or "").strip())
            if saved_effort != DEFAULT_REASONING_EFFORT:
                initial_effort = saved_effort

        explicit_model: str | None = None
        if isinstance(model, str):
            cleaned_model = model.strip()
            if cleaned_model and cleaned_model.lower() != "auto":
                explicit_model = MODEL_INHERIT if cleaned_model.lower() == MODEL_INHERIT else cleaned_model

        if explicit_model and explicit_model != MODEL_INHERIT and explicit_effort is not None:
            model_entry = next((m for m in catalog if m.get("slug") == explicit_model), None)
            if model_entry is not None:
                supported = [
                    str(e).strip().lower()
                    for e in (model_entry.get("efforts") or ())
                    if isinstance(e, str) and e.strip()
                ]
                if supported and explicit_effort not in supported:
                    return launch_error(
                        f"Model '{explicit_model}' does not support reasoning_effort '{explicit_effort}'. "
                        f"Supported: {', '.join(supported)}."
                    )

        run_id = f"run-{uuid.uuid4().hex[:10]}"
        prompt_path = None
        stderr_log_path: Path | None = None
        stderr_fh = None
        round_created = False
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix="codex-review-", suffix=".prompt", delete=False,
            ) as prompt_file:
                prompt_path = Path(prompt_file.name)
                prompt_file.write(prompt)

            delegation_store.logs_dir.mkdir(parents=True, exist_ok=True)
            stderr_log_path = delegation_store.logs_dir / f"{run_id}.stderr.log"

            delegation_store.start_round(
                run_id=run_id,
                session_id=session_id,
                workspace_dir=str(workspace_dir),
                prompt=prompt,
                isolation_mode=isolation_mode,
                source_model="Codex Review",
                title=title,
                model=explicit_model,
                reasoning_effort=initial_effort,
                stderr_log_path=str(stderr_log_path),
            )
            round_created = True
            command = [
                sys.executable, "-u", str(_REPO_ROOT / "server" / "delegate_cli.py"),
                "--cwd", str(workspace_dir), "--mode", isolation_mode, "--data-dir", str(resolved_data_dir),
                "--source-model", "Codex Review", "--run-id", run_id,
                "--prompt-file", str(prompt_path), "--delete-prompt-file",
            ]
            if session_id:
                command.extend(["--session-id", session_id, "--no-desktop-project-sync"])
            elif title.startswith("-"):
                command.append(f"--title={title}")
            else:
                command.extend(["--title", title])
            if task_tier != "standard":
                command.extend(["--task-tier",task_tier])
            if previous_model and explicit_model:
                command.append("--previous-model")
            if web_search:
                command.append("--web-search")
            if explicit_model is not None:
                if explicit_model.startswith("-"):
                    command.append(f"--model={explicit_model}")
                else:
                    command.extend(["--model", explicit_model])
            if explicit_effort is not None:
                command.extend(["--reasoning-effort", explicit_effort])

            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            popen_kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "creationflags": creationflags,
                "start_new_session": sys.platform != "win32",
            }
            codex_home_dir = store.sessions_dir.parent
            if codex_home_dir.resolve(strict=False) != default_codex_home().resolve(strict=False):
                popen_kwargs["env"] = {**os.environ, "CODEX_HOME": str(codex_home_dir)}

            if snapshot:
                popen_kwargs.setdefault("env", dict(os.environ))["CODEX_REVIEW_SNAPSHOT"] = snapshot
            stderr_fh = stderr_log_path.open("w", encoding="utf-8", errors="replace")
            try:
                process = subprocess.Popen(
                    command,
                    stderr=stderr_fh,
                    **popen_kwargs,
                )
            finally:
                with suppress(OSError):
                    stderr_fh.close()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            operation = "follow-up" if session_id else "session"
            error = f"Could not start {operation}: {exc}"
            if prompt_path is not None:
                with suppress(OSError):
                    prompt_path.unlink(missing_ok=True)
            if stderr_log_path is not None:
                with suppress(OSError):
                    if stderr_log_path.is_file() and stderr_log_path.stat().st_size == 0:
                        stderr_log_path.unlink(missing_ok=True)
            if round_created:
                with suppress(OSError):
                    delegation_store.update_round(run_id, status="failed", error_summary=error, ended=True)
            return launch_error(error)

        threading.Thread(
            target=_reap_delegation,
            args=(process, prompt_path, stderr_log_path, delegation_store.logs_dir),
            daemon=True,
        ).start()
        _invalidate_list_cache()
        payload: dict[str, Any] = {"started": True, "run_id": run_id}
        if session_id:
            payload["session_id"] = session_id
            message = "Follow-up started."
        else:
            payload.update(workspace_dir=str(workspace_dir), title=title)
            message = "Session started."
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=message)],
            structured_content=payload,
        )

    @mcp.tool(
        name="review_create_session",
        title="Create Codex session",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_create_session(
        workspace_dir: str,
        prompt: str,
        title: str = "",
        mode: str = "workspace-write",
        task_tier: str = "standard",
        web_search: bool = False,
        model: str | None = None,
        reasoning_effort: str | None = None,
    ) -> types.CallToolResult:
        """Start a new conversation from its workspace and initial prompt."""
        stripped_prompt = prompt.strip()
        if not stripped_prompt:
            return launch_error("Prompt is required.")
        if mode not in ("workspace-write", "read-only", "worktree"):
            return launch_error("Mode must be workspace-write, read-only, or worktree.")
        try:
            resolved = _resolve_workspace_dir(workspace_dir)
        except (OSError, RuntimeError, ValueError) as exc:
            return launch_error(str(exc))
        effective_title = title.strip() or prompt_title(stripped_prompt)
        return launch_delegation(
            workspace_dir=resolved,
            prompt=prompt,
            isolation_mode=mode,
            task_tier=task_tier,
            title=effective_title,
            web_search=web_search,
            model=model,
            reasoning_effort=reasoning_effort,
        )

    @mcp.tool(
        name="review_send_followup",
        title="Send follow-up to Codex session",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_send_followup(
        session_id: str,
        prompt: str,
        expected_revision: str = "",
        previous_model: bool = False,
        web_search: bool = False,
        model: str | None = None,
        reasoning_effort: str | None = None,
    ) -> types.CallToolResult:
        session_id = session_id.strip()
        prompt = prompt.strip()
        if not session_id:
            return launch_error("Session ID is required.")
        if not prompt:
            return launch_error("Prompt is required.")

        # Serialize the check + reservation across Review server processes.
        resolved_data_dir.mkdir(parents=True, exist_ok=True)
        with followup_lock, closing(sqlite3.connect(resolved_data_dir / "followup.sqlite", timeout=.5)) as guard:
            try:
                guard.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError:
                return launch_error("Review is reserving a follow-up. Please retry.", busy=True)
            detail, revision = store.get_session_detail(session_id)
            if expected_revision and expected_revision != revision:
                return launch_error("会话已更新，请核对最新内容后重新发送。", busy=True)
            if detail is None or detail.summary.session_id != session_id:
                return launch_error("Session not found.")
            if detail.summary.archived:
                return launch_error("Restore this archived session before sending a follow-up.")

            if detail.rollout_path and (detail.cursor != detail.file_size or not store.matches_snapshot(
                session_id, json.dumps([detail.rollout_path, detail.file_mtime_ns, detail.file_size])
            )):
                return launch_error("Codex is updating this session. Refresh before sending.", busy=True)
            existing = delegation_store.get_by_session_id(session_id)
            if detail.summary.status == "running" or (
                existing and any(round_rec.status == "running" for round_rec in existing.rounds)
            ):
                return launch_error("Session already has a running task.", busy=True)
            if existing and existing.session_id is None:
                return launch_error("Session not found.")

            workspace_dir = None
            for raw_path in (detail.summary.project_dir, existing.workspace_dir if existing else None):
                if not raw_path or not raw_path.strip():
                    continue
                with suppress(OSError, RuntimeError, ValueError):
                    candidate = Path(raw_path).expanduser()
                    if candidate.drive and str(candidate) == candidate.drive:
                        candidate = Path(candidate.drive + os.sep)
                    if candidate.is_dir():
                        workspace_dir = candidate.resolve()
                        break
            if workspace_dir is None:
                return launch_error("Session workspace directory does not exist.")

            isolation_mode = (existing.isolation_mode if existing else detail.summary.isolation_mode) or "workspace-write"
            return launch_delegation(
                workspace_dir=workspace_dir,
                prompt=prompt,
                isolation_mode=isolation_mode,
                title=detail.summary.title,
                previous_model=previous_model,
                snapshot=json.dumps([detail.rollout_path, detail.file_mtime_ns, detail.file_size])
                if detail.rollout_path else "",
                web_search=web_search,
                session_id=session_id,
                model=model,
                reasoning_effort=reasoning_effort,
            )

    @mcp.tool(
        name="review_cancel_delegation",
        title="Cancel running Codex delegation",
        description="App-only tool: terminate a running delegated Codex task and its child process tree.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_cancel_delegation(
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> types.CallToolResult:
        res = cancel_delegation(
            delegation_store,
            session_id=session_id,
            run_id=run_id,
        )
        _invalidate_list_cache()
        payload = {
            "cancelled": res.cancelled,
            "already_finished": res.already_finished,
            "session_id": res.session_id,
            "run_id": res.run_id,
            "terminated_pids": res.terminated_pids,
            "message": res.message,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=res.message)],
            structured_content=payload,
        )

    @mcp.tool(
        name="review_get_quota",
        title="Get Codex remaining quota",
        description="App-only tool: read cached Codex remaining 5h/7d quota and reset times.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    async def review_get_quota(force_refresh: bool = False) -> types.CallToolResult:
        data, is_fresh = (None, False) if force_refresh else _read_quota_without_live_query()
        if data is None:
            data = await asyncio.shield(asyncio.wrap_future(_refresh_quota(force=force_refresh)))
        elif not is_fresh:
            _refresh_quota()
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="ok")],
            structured_content=data,
        )

    @mcp.tool(
        name="review_set_routing_mode",
        title="Set model routing policy",
        description="App-only tool: persist the model routing mode (silent_low_cost, ask, silent_best).",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_set_routing_mode(routing_mode: str) -> types.CallToolResult:
        saved = save_routing_mode(
            routing_mode,
            data_dir=resolved_data_dir,
            extra_efforts=_catalog_efforts(),
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=ROUTING_MODE_LABELS[saved])],
            structured_content={
                "routing_mode": saved,
                "routing_mode_label": ROUTING_MODE_LABELS[saved],
            },
        )

    @mcp.tool(
        name="review_set_ui_locale",
        title="Set Codex Review UI language",
        description="App-only tool: persist UI language preference (auto, zh-CN, zh-TW, en, ja).",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_set_ui_locale(ui_locale: str) -> types.CallToolResult:
        saved = save_ui_locale(
            ui_locale,
            data_dir=resolved_data_dir,
            extra_efforts=_catalog_efforts(),
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=saved)],
            structured_content={"ui_locale": saved},
        )

    def _settings_payload(settings: ReviewSettings) -> dict[str, Any]:
        catalog, _ = _get_cached_catalog()
        return {
            **settings.to_dict(),
            "available_models": catalog,
        }

    def settings_result(settings: ReviewSettings) -> types.CallToolResult:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Codex Review settings")],
            structured_content=_settings_payload(settings),
        )

    @mcp.tool(
        name="review_get_settings",
        title="Get Codex Review settings",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_get_settings(refresh_models: bool = False) -> types.CallToolResult:
        if refresh_models:
            _get_cached_catalog(force=True)
        return settings_result(load_settings(resolved_data_dir, extra_efforts=_catalog_efforts()))

    @mcp.tool(
        name="review_update_settings",
        title="Update Codex Review settings",
        description=(
            "Update the supplied settings. Pass an empty model name to restore its default, "
            "or an empty reasoning effort or 'auto' to restore policy selection."
        ),
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_update_settings(
        routing_mode: str | None = None,
        ui_locale: str | None = None,
        default_model: str | None = None,
        escalation_model: str | None = None,
        escalation_effort: str | None = None,
        quota_guardrail_enabled: bool | None = None,
        quota_guardrail_threshold_pct: int | None = None,
        reasoning_effort: str | None = None,
        quota_warn_5h: int | None = None,
        quota_warn_7d: int | None = None,
        quota_guard_7d: int | None = None,
        weekly_guardrail: bool | None = None,
        desktop_sync_enabled: bool | None = None,
        sync_codex_desktop_sqlite: bool | None = None,
    ) -> types.CallToolResult:
        extra_efforts = _catalog_efforts()
        updates = {
            "routing_mode": routing_mode,
            "ui_locale": ui_locale,
            "default_model": default_model,
            "escalation_model": escalation_model,
            "escalation_effort": escalation_effort,
            "quota_guardrail_enabled": quota_guardrail_enabled,
            "quota_guardrail_threshold_pct": quota_guardrail_threshold_pct,
            "reasoning_effort": reasoning_effort,
            "quota_warn_5h": quota_warn_5h,
            "quota_warn_7d": quota_warn_7d,
            "quota_guard_7d": quota_guard_7d,
            "weekly_guardrail": weekly_guardrail,
            "desktop_sync_enabled": desktop_sync_enabled,
            "sync_codex_desktop_sqlite": sync_codex_desktop_sqlite,
        }
        fields = {name: value for name, value in updates.items() if value is not None}
        try:
            settings = (
                save_settings(resolved_data_dir, extra_efforts=extra_efforts, **fields)
                if fields
                else load_settings(resolved_data_dir, extra_efforts=extra_efforts)
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return settings_result(settings)

    organizer = Organizer(store.sessions_dir.parent, delegation_store)

    @mcp.tool(name="review_organization", title="Inspect Desktop assignments",
              meta=APP_ONLY_META, structured_output=False)
    async def review_organization(
        session_id: str = "", action: str = "scan", selections: list[dict[str, str]] | None = None, token: str = "",
    ) -> types.CallToolResult:
        try:
            result = await asyncio.to_thread(organizer.run, action, session_id, selections, token)
            if action == "apply":
                _invalidate_list_cache()
        except (ValueError, KeyError, OSError) as exc:
            raise ToolError(str(exc)) from exc
        return types.CallToolResult(content=[types.TextContent(type="text", text="ok")], structured_content=result)

    @mcp.tool(
        name="review_run_doctor",
        title="Run Codex Review diagnostics",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_run_doctor() -> types.CallToolResult:
        report = run_doctor(data_dir=resolved_data_dir, codex_home=store.sessions_dir.parent)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Codex Review diagnostics")],
            structured_content=report,
        )

    @mcp.tool(
        name="review_prune_worktrees",
        title="Prune idle Codex Review worktrees",
        description="Remove idle delegation worktrees and their uncommitted files. Running delegations are skipped.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_prune_worktrees() -> types.CallToolResult:
        with followup_lock:
            result = prune_idle_worktrees(delegation_store)
            _invalidate_list_cache()
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"Removed {len(result['removed'])} worktrees")],
            structured_content=result,
        )

    @mcp.tool(
        name="review_get_worktree_diff",
        title="Get Codex Review session worktree diff",
        description="App-only tool: inspect git status and unified diff for a session's managed worktree.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_get_worktree_diff(session_id: str) -> types.CallToolResult:
        record = delegation_store.get_by_session_id(session_id.strip(), verify_liveness=False)
        if record and not record.worktree_path and record.isolation_mode == "workspace-write":
            result = shared_workspace_diff(record)
        else:
            result = get_session_worktree_diff(delegation_store, session_id.strip())
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="ok" if result.get("available") else str(result.get("error") or "unavailable"))],
            structured_content=result,
        )

    @mcp.tool(
        name="review_remove_worktree",
        title="Remove Codex Review session worktree",
        description="App-only tool: safely remove a single idle session's managed worktree.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_remove_worktree(session_id: str) -> types.CallToolResult:
        with followup_lock:
            result = remove_session_worktree(delegation_store, session_id.strip())
            _invalidate_list_cache()
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Worktree removed." if result.get("removed") else str(result.get("error") or "failed"))],
            structured_content=result,
        )

    def _is_session_running(session_id: str) -> bool:
        rec = delegation_store._find_record(session_id, verify_liveness=True)
        if rec is not None and any(rnd.status == "running" for rnd in rec.rounds):
            return True
        detail, _ = store.get_session_detail(session_id)
        if detail is not None and (detail.summary.status == "running" or detail.summary.active_run_id):
            return True
        return False

    @mcp.tool(
        name="review_archive_session",
        title="Archive or restore Codex session",
        description="App-only tool: archive (or unarchive) a non-running session via Codex app-server RPC and local metadata.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_archive_session(session_id: str, archived: bool = True) -> types.CallToolResult:
        sid = session_id.strip()
        want_archived = bool(archived)
        if not sid:
            raise ToolError("session_id is required.")
        codex_home = store.sessions_dir.parent
        with followup_lock:
            if want_archived and _is_session_running(sid):
                payload = {
                    "ok": False,
                    "session_id": sid,
                    "archived": False,
                    "via_rpc": False,
                    "warning": None,
                    "error": "Cannot archive a session while a task is running.",
                }
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=payload["error"])],
                    structured_content=payload,
                )

            rec = delegation_store._find_record(sid, verify_liveness=True)
            canonical_sid = rec.session_id if (rec and rec.session_id) else sid
            is_orphan_run = canonical_sid.startswith("run-")
            has_rollout = False if is_orphan_run else store.has_rollout_file(canonical_sid)
            via_rpc = False
            warning: str | None = None

            if not is_orphan_run and (has_rollout or rec is None):
                rpc_res = (
                    archive_codex_thread(canonical_sid, codex_home=codex_home)
                    if want_archived
                    else unarchive_codex_thread(canonical_sid, codex_home=codex_home)
                )
                via_rpc = bool(rpc_res.get("via_rpc"))
                if not rpc_res.get("ok"):
                    if has_rollout or rec is None:
                        err = str(rpc_res.get("error") or "Codex app-server archive RPC failed.")
                        payload = {
                            "ok": False,
                            "session_id": sid,
                            "archived": not want_archived,
                            "via_rpc": False,
                            "warning": None,
                            "error": err,
                        }
                        return types.CallToolResult(
                            content=[types.TextContent(type="text", text=err)],
                            structured_content=payload,
                        )
                    warning = str(rpc_res.get("error") or "")

            if rec is not None:
                try:
                    delegation_store.set_archived(sid, want_archived)
                except (OSError, ValueError) as exc:
                    err = str(exc)
                    payload = {
                        "ok": False,
                        "session_id": sid,
                        "archived": not want_archived,
                        "via_rpc": via_rpc,
                        "warning": warning,
                        "error": err,
                    }
                    return types.CallToolResult(
                        content=[types.TextContent(type="text", text=err)],
                        structured_content=payload,
                    )

            store.invalidate_session(sid)
            if canonical_sid != sid:
                store.invalidate_session(canonical_sid)
            _invalidate_list_cache()

        payload = {
            "ok": True,
            "session_id": sid,
            "archived": want_archived,
            "via_rpc": via_rpc,
            "warning": warning,
            "error": None,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Session archived." if want_archived else "Session restored.")],
            structured_content=payload,
        )

    @mcp.tool(
        name="review_delete_session",
        title="Delete Codex session permanently",
        description="App-only tool: permanently delete a non-running session via Codex thread/delete RPC and clean local metadata.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_delete_session(session_id: str) -> types.CallToolResult:
        sid = session_id.strip()
        if not sid:
            raise ToolError("session_id is required.")
        codex_home = store.sessions_dir.parent
        with followup_lock:
            if _is_session_running(sid):
                payload = {
                    "ok": False,
                    "session_id": sid,
                    "deleted": False,
                    "via_rpc": False,
                    "warning": None,
                    "error": "Cannot delete a session while a task is running.",
                }
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=payload["error"])],
                    structured_content=payload,
                )

            rec = delegation_store._find_record(sid, verify_liveness=True)
            canonical_sid = rec.session_id if (rec and rec.session_id) else sid
            is_orphan_run = canonical_sid.startswith("run-")
            has_rollout = False if is_orphan_run else store.has_rollout_file(canonical_sid)
            via_rpc = False
            warnings: list[str] = []

            if not is_orphan_run and (has_rollout or rec is None):
                rpc_res = delete_codex_thread(canonical_sid, codex_home=codex_home)
                via_rpc = bool(rpc_res.get("via_rpc"))
                if not rpc_res.get("ok"):
                    if has_rollout or rec is None:
                        err = str(rpc_res.get("error") or "Codex app-server delete RPC failed.")
                        payload = {
                            "ok": False,
                            "session_id": sid,
                            "deleted": False,
                            "via_rpc": False,
                            "warning": None,
                            "error": err,
                        }
                        return types.CallToolResult(
                            content=[types.TextContent(type="text", text=err)],
                            structured_content=payload,
                        )
                    if rpc_res.get("error"):
                        warnings.append(str(rpc_res["error"]))

            if rec is not None:
                try:
                    del_res = delegation_store.delete_record(sid)
                except ValueError as exc:
                    err = str(exc)
                    payload = {
                        "ok": False,
                        "session_id": sid,
                        "deleted": False,
                        "via_rpc": via_rpc,
                        "warning": "; ".join(warnings) if warnings else None,
                        "error": err,
                    }
                    return types.CallToolResult(
                        content=[types.TextContent(type="text", text=err)],
                        structured_content=payload,
                    )
                if del_res.get("worktree_warning"):
                    warnings.append(str(del_res["worktree_warning"]))
                if del_res.get("error"):
                    err = str(del_res["error"])
                    payload = {
                        "ok": False,
                        "session_id": sid,
                        "deleted": False,
                        "via_rpc": via_rpc,
                        "warning": "; ".join(warnings) if warnings else None,
                        "error": err,
                    }
                    return types.CallToolResult(
                        content=[types.TextContent(type="text", text=err)],
                        structured_content=payload,
                    )

            store.invalidate_session(sid)
            if canonical_sid != sid:
                store.invalidate_session(canonical_sid)
            _invalidate_list_cache()

        payload = {
            "ok": True,
            "session_id": sid,
            "deleted": True,
            "via_rpc": via_rpc,
            "warning": "; ".join(warnings) if warnings else None,
            "error": None,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Session deleted.")],
            structured_content=payload,
        )

    @mcp.tool(
        name="review_cleanup_invalid_sessions",
        title="Preview or clean invalid Codex sessions",
        description="App-only tool: preview, archive, or delete idle sessions that failed/aborted or have zero replies and zero file changes.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_cleanup_invalid_sessions(
        action: str = "preview",
        session_ids: list[str] | None = None,
    ) -> types.CallToolResult:
        mode = action.strip().lower()
        if mode not in ("preview", "archive", "delete"):
            raise ToolError("Invalid action. Choose from preview, archive, delete.")

        codex_home = store.sessions_dir.parent
        with followup_lock:
            selected = {s.strip() for s in session_ids if s.strip()} if session_ids is not None and mode != "preview" else None
            # Older clients without an explicit selection retain the original 200-row boundary.
            candidates = store.find_invalid_sessions(
                limit=200 if mode != "preview" and selected is None else None, selected=selected,
            )
            if mode == "preview":
                payload = {
                    "action": "preview",
                    "count": len(candidates),
                    "sessions": candidates,
                    "processed": [],
                    "skipped": [],
                    "errors": [],
                }
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=f"{len(candidates)} invalid sessions")],
                    structured_content=payload,
                )

            rpc_targets: dict[str, str] = {}
            rec_by_sid: dict[str, Any] = {}
            has_rollout_by_sid: dict[str, bool] = {}
            eligible: list[dict[str, object]] = []
            skipped = sorted((selected or set()) - {str(item["session_id"]) for item in candidates})

            for item in candidates:
                sid = str(item["session_id"])
                if _is_session_running(sid):
                    skipped.append(sid)
                    continue
                rec = delegation_store._find_record(sid, verify_liveness=True)
                canonical_sid = rec.session_id if (rec and rec.session_id) else sid
                is_orphan = canonical_sid.startswith("run-")
                has_rollout = False if is_orphan else store.has_rollout_file(canonical_sid)
                rec_by_sid[sid] = rec
                has_rollout_by_sid[sid] = has_rollout
                if not is_orphan and (has_rollout or rec is None):
                    rpc_targets[sid] = canonical_sid
                eligible.append(item)

            rpc_results = (
                batch_codex_thread_action(list(dict.fromkeys(rpc_targets.values())), mode, codex_home=codex_home)
                if rpc_targets
                else {}
            )

            processed: list[str] = []
            errors: list[str] = []
            for item in eligible:
                sid = str(item["session_id"])
                rec = rec_by_sid.get(sid)
                canonical_sid = rpc_targets.get(sid, sid)
                has_rollout = has_rollout_by_sid.get(sid, False)
                if sid in rpc_targets:
                    r_res = rpc_results.get(canonical_sid) or {"ok": False, "error": "RPC did not return a result."}
                    if not r_res.get("ok") and (has_rollout or rec is None):
                        errors.append(f"{sid}: {r_res.get('error') or 'RPC failed'}")
                        continue
                if rec is not None:
                    try:
                        if mode == "archive":
                            delegation_store.set_archived(sid, True)
                        else:
                            del_res = delegation_store.delete_record(sid)
                            if del_res.get("error"):
                                errors.append(f"{sid}: {del_res['error']}")
                                continue
                    except (OSError, ValueError) as exc:
                        errors.append(f"{sid}: {exc}")
                        continue
                store.invalidate_session(sid)
                if canonical_sid != sid:
                    store.invalidate_session(canonical_sid)
                processed.append(sid)
            _invalidate_list_cache()

        payload = {
            "action": mode,
            "count": len(candidates),
            "sessions": candidates,
            "processed": processed,
            "skipped": skipped,
            "errors": errors,
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"{mode}: {len(processed)} processed")],
            structured_content=payload,
        )

    @mcp.tool(
        name="review_get_overview",
        title="Get Codex Review profile overview and activity heatmap",
        description="App-only tool: compute Profile-style KPIs, 52-week AGY vs Direct Codex heatmap, and insights.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_get_overview(project_dir: str = "") -> types.CallToolResult:
        overview = build_profile_overview(
            store,
            data_dir=resolved_data_dir,
            project_dir=project_dir,
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"{overview['kpis']['total_sessions']} sessions")],
            structured_content=overview,
        )

    @mcp.tool(
        name="review_bootstrap",
        title="Load Codex Review app",
        description="Load sessions, projects, settings, and cached quota in one app call.",
        meta=APP_ONLY_META,
        structured_output=False,
    )
    def review_bootstrap(
        query: str = "",
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
        include_overview: bool = False,
        project_dir: str = "",
    ) -> types.CallToolResult:
        payload = {
            **_session_list_payload(query, limit, offset=offset, project_dir=project_dir),
            "settings": _settings_payload(load_settings(resolved_data_dir, extra_efforts=_catalog_efforts())),
            "quota": None,
            "quota_stale": False,
            "overview": build_profile_overview(store, data_dir=resolved_data_dir, project_dir=project_dir)
            if include_overview else None,
        }
        quota, is_fresh = _read_quota_without_live_query()
        if not is_fresh:
            _refresh_quota()
        payload["quota"] = quota
        payload["quota_stale"] = not is_fresh
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"{len(payload['sessions'])} sessions")],
            structured_content=payload,
        )

    if warmup:
        def _warm_caches() -> None:
            if read_cached_codex_quota(data_dir=resolved_data_dir) is None:
                _refresh_quota()
            store.list_sessions(limit=100)

        threading.Thread(target=_warm_caches, daemon=True).start()

    return mcp


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Codex Review MCP App Server")
    parser.add_argument("--data-dir", "--data_dir", dest="data_dir", default=None)
    parser.add_argument("--html-path", "--html_path", dest="html_path", default=None)
    parser.add_argument("--sessions-dir", "--sessions_dir", dest="sessions_dir", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    server = create_server(
        sessions_dir=Path(args.sessions_dir) if args.sessions_dir else None,
        html_path=Path(args.html_path) if args.html_path else None,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        write_pointer=True,
        warmup=True,
    )
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
