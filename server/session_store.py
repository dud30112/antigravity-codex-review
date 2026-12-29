"""Cached Codex session directory scanner, byte-offset tailer, and delegation merger."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import closing, suppress
from pathlib import Path

from pydantic import BaseModel, ValidationError

from server.delegation_store import DelegationStore, _atomic_write_json
from server.models import (
    AssistantBlock,
    BUSY_STATES,
    DelegationRoundRecord,
    DelegationSessionRecord,
    FileChangeRecord,
    SessionDelta,
    SessionDetail,
    SessionStatus,
    SessionSummary,
    TurnDetail,
    TurnStatus,
)
from server.page_index import PageIndex
from server.session_search import Query, SearchCoordinator, locate_body
from server.rollout_parser import PARSER_VERSION, STALE_RUNNING_SECONDS, RolloutParseState, _normalize_project_dir


SUMMARY_CACHE_SCHEMA_VERSION = 1
MAX_PARSED_SESSIONS = 64


class _CachedRolloutSummary(BaseModel):
    mtime_ns: int
    size: int
    is_subagent: bool
    session_id: str
    summary: SessionSummary
    changed_file_paths: list[str]
    changed_file_rounds: dict[str, int]


def _summary_cache_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _rollout_changed_files(state: RolloutParseState) -> list[str]:
    return list(dict.fromkeys(
        path for turn_id in state.turn_order for path in state.turns_by_id[turn_id].changed_files_by_path
    ))


def default_codex_home() -> Path:
    env_home = os.environ.get("CODEX_HOME")
    if env_home:
        return Path(env_home)
    return Path.home() / ".codex"


def _map_delegation_status(rnd: DelegationRoundRecord) -> SessionStatus:
    status = rnd.result_status
    if status in BUSY_STATES:
        return "running"
    if status in ("completed", "awaiting_confirmation"):
        return status
    if status in ("cancelled", "failed"):
        return "aborted"
    return "idle"


def _round_to_synthetic_turn(rnd: DelegationRoundRecord, round_index: int) -> TurnDetail:
    status: TurnStatus = _map_delegation_status(rnd)
    messages: list[AssistantBlock] = []
    if rnd.final_message:
        messages.append(
            AssistantBlock(
                id=f"delegation-final:{rnd.run_id}",
                phase="final",
                text=rnd.final_message,
                timestamp=rnd.ended_at or rnd.started_at,
            )
        )
    files = [FileChangeRecord(path=p, change_type="update") for p in rnd.changed_files]
    return TurnDetail(
        round_index=round_index,
        turn_id=rnd.turn_id or f"delegation:{rnd.run_id}",
        status=status,
        model=rnd.model,
        effort=rnd.reasoning_effort,
        is_delegated=True,
        source_model=rnd.source_model,
        delegation_round=rnd.round_index,
        isolation_mode=rnd.isolation_mode,
        worktree_path=rnd.worktree_path,
        prompt=rnd.prompt,
        started_at=rnd.started_at,
        completed_at=rnd.ended_at,
        duration_ms=rnd.duration_ms,
        assistant_messages=messages,
        changed_files=files,
        workspace_changes=rnd.workspace_changes,
        preexisting_changes=rnd.preexisting_changes,
        command_count=rnd.command_count,
        changed_file_count=len(files),
        error_reason=rnd.error_summary,
        error_code=rnd.error_code,
        desktop_model=rnd.desktop_model,
        desktop_reasoning_effort=rnd.desktop_reasoning_effort,
        desktop_warning=rnd.desktop_warning,
        full_output_path=rnd.full_output_path,
    )


def _revision(rec: DelegationSessionRecord | None) -> str:
    """A thread binding, new round or phase can be saved in the same Windows clock tick."""
    if not rec or not rec.rounds:
        return rec.updated_at if rec else ""
    latest = rec.rounds[-1]
    queue = (latest.desktop.submission_id or "sending") if latest.desktop else ""
    return f"{rec.updated_at}:{rec.session_id}:{latest.run_id}:{latest.turn_id}:{latest.status}:{latest.pid}:{latest.child_pid}:{latest.waiting_for_writer}:{queue}:{rec.archived}"


def _activity(rec: DelegationSessionRecord, observed: str | None = None) -> str:
    if not rec.rounds:
        return "unknown"
    latest = rec.rounds[-1]
    if latest.status != "running":
        return latest.result_status
    if latest.desktop:
        if latest.turn_id:
            return "desktop_running"
        return "desktop_queued" if latest.desktop.submission_id else "desktop_sending"
    if latest.waiting_for_writer:
        return "writer_wait"
    if not latest.pid and not latest.child_pid:
        return "queued"
    if not latest.child_pid or not rec.session_id:
        return "starting"
    return observed or "running"


def _synthetic_summary_from_delegation(rec: DelegationSessionRecord) -> SessionSummary:
    project_dir, project_name = _normalize_project_dir(rec.workspace_dir)
    latest = rec.rounds[-1] if rec.rounds else None
    first = rec.rounds[0] if rec.rounds else None

    title = (rec.title or "").strip()
    if not title and first and first.prompt.strip():
        first_line = first.prompt.strip().splitlines()[0].strip()
        title = first_line[:88] + ("..." if len(first_line) > 88 else "")
    if not title:
        title = f"Delegation {rec.record_id[:10]}"

    unique_files = {fp for r in rec.rounds for fp in r.changed_files}
    active_run_id = latest.run_id if (latest and latest.status in BUSY_STATES) else None

    return SessionSummary(
        session_id=rec.session_id or rec.record_id,
        title=title,
        project_dir=project_dir,
        execution_dir=rec.workspace_dir,
        project_name=project_name,
        git_branch=rec.worktree_branch,
        model=latest.model if latest else None,
        reasoning_effort=latest.reasoning_effort if latest else None,
        activity=_activity(rec),
        task_started_at=latest.started_at if latest else None,
        originator="Codex Review",
        status=_map_delegation_status(latest) if latest else "idle",
        round_count=len(rec.rounds),
        command_count=sum(r.command_count for r in rec.rounds),
        changed_file_count=len(unique_files),
        started_at=first.started_at if first else rec.updated_at,
        updated_at=rec.updated_at,
        duration_ms=latest.duration_ms if latest else None,
        file_size=0,
        is_delegated=True,
        source_model=latest.source_model if latest else "Gemini",
        isolation_mode=rec.isolation_mode,
        worktree_path=rec.worktree_path,
        active_run_id=active_run_id,
        archived=rec.archived,
    )


def _synthetic_detail_from_delegation(rec: DelegationSessionRecord) -> SessionDetail:
    summary = _synthetic_summary_from_delegation(rec)
    turns = [_round_to_synthetic_turn(rnd, idx + 1) for idx, rnd in enumerate(rec.rounds)]
    unique_files: dict[str, FileChangeRecord] = {}
    for t in turns:
        for fc in t.changed_files:
            unique_files[fc.path] = fc
    return SessionDetail(
        summary=summary,
        turns=turns,
        cursor=0,
        file_mtime_ns=0,
        file_size=0,
        total_commands=sum(t.command_count for t in turns),
        total_changed_files=len(unique_files),
        all_changed_files=list(unique_files.values()),
    )


def _merge_turns_with_delegation(
    turns: list[TurnDetail],
    rec: DelegationSessionRecord | None,
) -> list[TurnDetail]:
    """Keep rollout order, append unmatched rounds, and number the resulting timeline."""
    if rec is None or not rec.rounds:
        return turns

    merged = turns.copy()
    matched_turn_indices: set[int] = set()
    unmatched_rounds: list[DelegationRoundRecord] = []

    # Pass 1: exact turn_id match
    for rnd in rec.rounds:
        hit_idx = None
        if rnd.turn_id:
            for idx, turn in enumerate(merged):
                if idx not in matched_turn_indices and turn.turn_id == rnd.turn_id:
                    hit_idx = idx
                    break
        if hit_idx is not None:
            matched_turn_indices.add(hit_idx)
            merged[hit_idx] = _apply_round_to_turn(merged[hit_idx], rnd)
        else:
            unmatched_rounds.append(rnd)

    # Pass 2: match remaining rounds chronologically to unmatched rollout turns
    available_indices = [i for i in range(len(merged)) if i not in matched_turn_indices]
    pending_rounds: list[DelegationRoundRecord] = []
    for rnd in unmatched_rounds:
        if (rnd.waiting_for_writer or rnd.desktop or (rnd.error_code or "").startswith("desktop_")
                or rnd.error_code in ("thread_writer_busy", "thread_changed")):
            # A rejected resume has no native turn. Do not consume another client's turn.
            pending_rounds.append(rnd)
            continue
        idx = next(iter(available_indices), None)
        if rnd.source_model == "Codex Review":
            # A follow-up in a direct Codex session can have earlier, unmatched turns.
            # Rollout timestamps can be rounded to whole seconds.
            idx = next((
                i for i in available_indices
                if merged[i].started_at
                and merged[i].started_at[:19] >= rnd.started_at[:19]
                and merged[i].prompt.strip() == rnd.prompt.strip()
            ), None)
        if idx is None:
            pending_rounds.append(rnd)
            continue
        available_indices.remove(idx)
        merged[idx] = _apply_round_to_turn(merged[idx], rnd)

    # Keep rejected attempts before the next matched Review round. Otherwise
    # a failed draft masks the newest Desktop answer at the bottom of the panel.
    for rnd in pending_rounds:
        pos = next((i for i, turn in enumerate(merged)
                    if turn.delegation_round and turn.delegation_round > rnd.round_index), len(merged))
        merged.insert(pos, _round_to_synthetic_turn(rnd, pos + 1))

    return [
        turn if turn.round_index == index else turn.model_copy(update={"round_index": index})
        for index, turn in enumerate(merged, start=1)
    ]


def _apply_round_to_turn(turn: TurnDetail, rnd: DelegationRoundRecord) -> TurnDetail:
    updates: dict[str, object] = {
        "is_delegated": True,
        "source_model": rnd.source_model,
        "delegation_round": rnd.round_index,
        "isolation_mode": rnd.isolation_mode,
        "worktree_path": rnd.worktree_path,
        "workspace_changes": rnd.workspace_changes,
        "preexisting_changes": rnd.preexisting_changes,
        "error_code": rnd.error_code,
        "desktop_model": rnd.desktop_model,
        "desktop_reasoning_effort": rnd.desktop_reasoning_effort,
        "desktop_warning": rnd.desktop_warning,
    }
    if rnd.full_output_path:
        updates["full_output_path"] = rnd.full_output_path
    if not turn.prompt and rnd.prompt:
        updates["prompt"] = rnd.prompt
    if not turn.model and rnd.model:
        updates["model"] = rnd.model
    if not turn.effort and rnd.reasoning_effort:
        updates["effort"] = rnd.reasoning_effort
    if rnd.changed_files:
        changes = {f.path: f for f in turn.changed_files}
        for path in rnd.changed_files:
            changes.setdefault(path, FileChangeRecord(path=path))
        updates.update(changed_files=list(changes.values()), changed_file_count=len(changes))
    if rnd.status in BUSY_STATES:
        updates["status"] = "running"
    elif rnd.status == "cancelled" and turn.status != "aborted":
        updates["status"] = "aborted"
        updates["error_reason"] = rnd.error_summary or "Cancelled by user."
    elif rnd.status in ("failed", "awaiting_confirmation"):
        updates["status"] = _map_delegation_status(rnd)
        updates["error_reason"] = rnd.error_summary or turn.error_reason
    return turn.model_copy(update=updates)


def _merge_summary_with_delegation(
    summary: SessionSummary,
    rec: DelegationSessionRecord | None,
    round_count: int,
    merged_turns: list[TurnDetail] | None = None,
) -> SessionSummary:
    if rec is None or not rec.rounds:
        return summary
    latest = rec.rounds[-1]
    updates: dict[str, object] = {
        "is_delegated": True,
        "mixed": round_count > len(rec.rounds),
        "source_model": latest.source_model,
        "isolation_mode": rec.isolation_mode,
        "worktree_path": rec.worktree_path,
        "round_count": round_count,
    }
    # A later Desktop turn supersedes a finished delegation in the same conversation.
    current = (latest.status in BUSY_STATES or not summary.task_started_at or
               (latest.ended_at or latest.started_at)[:19] >= summary.task_started_at[:19])
    if not current and not rec.worktree_path and rec.isolation_mode != "worktree":
        # A newer native round can revoke write access or change working directory.
        updates["isolation_mode"] = summary.isolation_mode or "read-only"
    if current:
        updates["activity"] = _activity(rec, summary.activity)
        updates["task_started_at"] = latest.started_at
    if rec.title and not summary.indexed_title and not summary.title.lower().startswith("agy:"):
        updates["title"] = rec.title
    if rec.workspace_dir:
        if current or rec.worktree_path or not summary.execution_dir:
            updates["execution_dir"] = rec.workspace_dir
        # A native thread can change directory before Review resumes it. Keep
        # its original project. A Review worktree still belongs to its parent.
        native = "desktop" in (summary.originator or "").casefold() or (
            merged_turns and not merged_turns[0].is_delegated
        )
        if not native or rec.worktree_path or summary.project_dir == "(Unknown Workspace)":
            project_dir, project_name = _normalize_project_dir(rec.workspace_dir)
            updates["project_dir"] = project_dir
            updates["project_name"] = project_name
    if rec.worktree_branch and not summary.git_branch:
        updates["git_branch"] = rec.worktree_branch
    if latest.model and (latest.status in BUSY_STATES or not summary.model):
        updates["model"] = latest.model
    if latest.reasoning_effort and (latest.status in BUSY_STATES or not summary.reasoning_effort):
        updates["reasoning_effort"] = latest.reasoning_effort
    if latest.status in BUSY_STATES:
        updates["status"] = "running"
        updates["active_run_id"] = latest.run_id
    elif summary.status == "running" or summary.activity in ("waiting", "unknown"):
        updates["activity"] = summary.activity
        updates["task_started_at"] = summary.task_started_at
    elif current:
        updates["status"] = _map_delegation_status(latest)
    if rec.updated_at and (not summary.updated_at or rec.updated_at > summary.updated_at):
        updates["updated_at"] = rec.updated_at
    if merged_turns is not None:
        updates["changed_file_count"] = len({f.path for t in merged_turns for f in t.changed_files})
        updates["command_count"] = sum(t.command_count for t in merged_turns)
    return summary.model_copy(update=updates)


class SessionStore:
    """Indexes local `%USERPROFILE%\\.codex\\sessions\\...\\rollout-*.jsonl` files + delegations."""

    def __init__(
        self,
        sessions_dir: Path | None = None,
        session_index_path: Path | None = None,
        delegation_store: DelegationStore | None = None,
    ) -> None:
        codex_home = default_codex_home()
        env_sessions = os.environ.get("CODEX_REVIEW_SESSIONS_DIR")
        if sessions_dir is not None:
            self.sessions_dir = Path(sessions_dir)
        elif env_sessions:
            self.sessions_dir = Path(env_sessions)
        else:
            self.sessions_dir = codex_home / "sessions"

        self.session_index_path = (
            Path(session_index_path)
            if session_index_path is not None
            else (self.sessions_dir.parent / "session_index.jsonl")
        )
        self.archived_sessions_dir = self.sessions_dir.parent / "archived_sessions"
        self.delegation_store = delegation_store

        self._cache_lock = threading.RLock()
        self._searches = SearchCoordinator()
        self._checkpoint = None
        self._warm_turns = None
        self.pages = PageIndex(delegation_store.data_dir) if delegation_store else None
        self._shared_catalog = None
        self._expanded = None
        self._states_by_path: dict[Path, RolloutParseState] = {}
        self._path_by_session_id: dict[str, Path] = {}
        self._headers: dict[Path, tuple[tuple[int, int], str]] = {}
        self._path_info: dict[str, tuple[str, int]] = {}
        self._index_titles: dict[str, str] = {}
        self._index_mtime_ns: int = -1
        self._index_size: int = -1
        self._summary_cache_path = (
            delegation_store.data_dir / "session_summary_cache.json" if delegation_store is not None else None
        )
        self._summary_cache: dict[str, _CachedRolloutSummary] | None = None
        self._summary_cache_dirty = False

    def _load_summary_cache(self) -> dict[str, _CachedRolloutSummary]:
        if self._summary_cache is not None:
            return self._summary_cache
        self._summary_cache = {}
        if self._summary_cache_path is None:
            return self._summary_cache
        try:
            payload = json.loads(self._summary_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self._summary_cache
        if (not isinstance(payload, dict) or payload.get("schema_version") != SUMMARY_CACHE_SCHEMA_VERSION
                or payload.get("parser_version") != PARSER_VERSION):
            return self._summary_cache
        entries = payload.get("entries")
        if isinstance(entries, dict):
            for path, raw in entries.items():
                try:
                    entry = _CachedRolloutSummary.model_validate(raw)
                except ValidationError:
                    continue
                if entry.session_id == entry.summary.session_id:
                    self._summary_cache[path] = entry
        return self._summary_cache

    def _save_summary_cache(self) -> None:
        if self._checkpoint or not self._summary_cache_dirty or self._summary_cache_path is None:
            return
        entries = self._load_summary_cache()
        # The index covers active and archived history. Only parsed timelines are bounded.
        for path in list(entries):
            if not Path(path).is_file():
                entries.pop(path)
        try:
            _atomic_write_json(self._summary_cache_path, {
                "schema_version": SUMMARY_CACHE_SCHEMA_VERSION,
                "parser_version": PARSER_VERSION,
                "entries": {path: entries[path].model_dump(mode="json") for path in entries},
            })
        except OSError:
            return  # The cache is optional. Retry on the next scan.
        if self.pages:
            self.pages.prune(set(entries))
        self._summary_cache_dirty = False

    def _remember_rollout_summary(self, state: RolloutParseState, summary: SessionSummary | None = None) -> None:
        if (self._summary_cache_path is None and not self._checkpoint) or state.offset > state.file_size:
            return
        entries = self._load_summary_cache()
        path = _summary_cache_key(state.path)
        entry = entries.get(path)
        if entry is not None and (entry.mtime_ns, entry.size) == (state.file_mtime_ns, state.file_size):
            return
        if summary is None:
            summary = state.build_summary(now_ts=state.file_mtime_ns / 1e9)
        entries[path] = _CachedRolloutSummary(
            mtime_ns=state.file_mtime_ns,
            size=state.file_size,
            is_subagent=state.is_subagent,
            session_id=state.session_id,
            summary=summary,
            changed_file_paths=_rollout_changed_files(state),
            changed_file_rounds={p: turn.round_index for turn in state.turns_by_id.values()
                                 for p in turn.changed_files_by_path},
        )
        self._summary_cache_dirty = True

    def _delegations_map(self) -> dict[str, DelegationSessionRecord]:
        if self.delegation_store is None:
            return {}
        by_key: dict[str, DelegationSessionRecord] = {}
        for rec in self.delegation_store.load_all(verify_liveness=True):
            key = rec.session_id or rec.record_id
            by_key[key] = rec
            by_key[rec.record_id] = rec
        return by_key

    def _get_delegation(self, session_id: str) -> DelegationSessionRecord | None:
        if self.delegation_store is None:
            return None
        # Review launches return a run ID before Codex assigns the canonical thread ID.
        if session_id.startswith("run-"):
            delegation = self.delegation_store.get_by_run_id(session_id, verify_liveness=True)
            if delegation is not None:
                return delegation
        return self.delegation_store.get_by_session_id(session_id, verify_liveness=True)

    def _refresh_session_index(self) -> None:
        try:
            st = self.session_index_path.stat()
        except FileNotFoundError:
            self._index_titles = {}
            self._index_mtime_ns = self._index_size = -1
            return
        except OSError:
            return
        if st.st_mtime_ns == self._index_mtime_ns and st.st_size == self._index_size:
            return
        titles: dict[str, str] = {}
        try:
            with self.session_index_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    sid = rec.get("id")
                    name = rec.get("thread_name")
                    if isinstance(sid, str) and isinstance(name, str) and name.strip():
                        titles[sid] = name.strip()
        except OSError:
            return
        self._index_titles = titles
        self._index_mtime_ns = st.st_mtime_ns
        self._index_size = st.st_size

    def _discover_rollout_files(self, *, archived: bool = False) -> list[tuple[os.stat_result, Path]]:
        root = self.archived_sessions_dir if archived else self.sessions_dir
        if not root.exists():
            return []
        entries: list[tuple[os.stat_result, Path]] = []
        for path in root.rglob("rollout-*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            entries.append((st, path))
        entries.sort(key=lambda item: item[0].st_mtime_ns, reverse=True)
        return entries

    def _is_in_archived_dir(self, path: Path) -> bool:
        try:
            return path.resolve(strict=False).is_relative_to(self.archived_sessions_dir.resolve(strict=False))
        except (OSError, ValueError):
            return False

    def _retain_state(self, path: Path, state: RolloutParseState) -> None:
        self._states_by_path.pop(path, None)
        self._states_by_path[path] = state
        while len(self._states_by_path) > MAX_PARSED_SESSIONS:
            self._states_by_path.pop(next(iter(self._states_by_path)))

    def _ensure_state(self, path: Path, *, summary_stat: os.stat_result | None = None) -> RolloutParseState:
        state = self._states_by_path.get(path)
        if state is not None and self._summary_cache_path is not None and summary_stat is not None:
            if state.file_size == summary_stat.st_size:
                entry = self._load_summary_cache().get(_summary_cache_key(path))
                cached_mtime = entry.mtime_ns if entry is not None and entry.size == summary_stat.st_size else None
                if state.file_mtime_ns != summary_stat.st_mtime_ns or cached_mtime not in (None, summary_stat.st_mtime_ns):
                    # The byte-offset tailer cannot detect a same-size rewrite. Reparse before persisting it.
                    state = None
        if state is None:
            state = RolloutParseState(path=path)
        if self._checkpoint:
            state.feed_file(checkpoint=self._checkpoint)
        else:
            state.feed_file()
        self._retain_state(path, state)
        self._remember_session_path(path, state.session_id, state.is_subagent)
        return state

    def _remember_session_path(self, path: Path, session_id: str, is_subagent: bool) -> None:
        if not is_subagent or session_id not in self._path_by_session_id:
            self._path_by_session_id[session_id] = path

    def _apply_summary_context(
        self, summary: SessionSummary, mtime_ns: int, now_ts: float | None,
    ) -> SessionSummary:
        # A display name alone never establishes a Review delegation.
        updates: dict[str, object] = {}
        title = self._index_titles.get(summary.session_id)
        if title:
            updates.update(title=title, indexed_title=True)
        if summary.status == "running" and mtime_ns > 0:
            now = time.time() if now_ts is None else now_ts
            if now - mtime_ns / 1e9 > STALE_RUNNING_SECONDS:
                updates.update(status="idle", activity="unknown")
        return summary.model_copy(update=updates)

    def _build_rollout_summary(
        self,
        state: RolloutParseState,
        delegation: DelegationSessionRecord | None,
        now_ts: float | None,
    ) -> SessionSummary:
        # Persist the rollout's original status so cached running sessions age the same way as live ones.
        turns = state.build_turns(now_ts=state.file_mtime_ns / 1e9)
        raw_summary = state.build_summary(turns=turns)
        self._remember_rollout_summary(state, raw_summary)
        summary = self._apply_summary_context(raw_summary, state.file_mtime_ns, now_ts)
        merged = _merge_turns_with_delegation(turns, delegation)
        return _merge_summary_with_delegation(summary, delegation, len(merged), merged)

    def list_sessions(
        self,
        *,
        query: str = "",
        limit: int | None = 80,
        project_dir: str = "",
        archived: bool = False,
        now_ts: float | None = None,
        query_token: str = "",
    ) -> list[SessionSummary]:
        if query.strip() and self._checkpoint is None:
            return self._search(query_token, False, query=query, limit=limit, project_dir=project_dir,
                                archived=archived, now_ts=now_ts)
        with self._cache_lock:
            return self._list_sessions(query=query, limit=limit, archived=archived, now_ts=now_ts, project_dir=project_dir)

    def begin_search(self, query_token: str):
        return self._searches.begin(query_token)

    def _snapshot_turns(self, path, stat, now_ts):
        # Build detached models, never expose live accumulators to the scan.
        with self._cache_lock:
            state = self._states_by_path.get(path)
            if state and (state.file_mtime_ns, state.file_size) == (stat.st_mtime_ns, stat.st_size):
                return state.build_turns(now_ts=now_ts)
        return None

    def _search(self, token: str, include_activity: bool, **kwargs):
        # Snapshot only paths and immutable summaries under the tailer's lock.
        # Parsing and matching run on private state so a slow scan cannot pin the
        # UI's active timeline, disturb its LRU or overwrite the persistent index.
        check = self.begin_search(token)
        reader = SessionStore(self.sessions_dir, self.session_index_path, self.delegation_store)
        reader._checkpoint = check
        reader._warm_turns = self._snapshot_turns
        reader._searches = self._searches
        reader.pages = None
        with self._cache_lock:
            check()
            reader._shared_catalog = self._catalog()
            reader._path_by_session_id = self._path_by_session_id.copy()
            reader._path_info = self._path_info.copy()
            original = self._load_summary_cache().copy()
            reader._summary_cache = original.copy()
        result = reader.listing(**kwargs) if include_activity else reader.list_sessions(**kwargs)
        check()
        if reader._summary_cache_dirty:
            with self._cache_lock:
                check()
                cache = self._load_summary_cache()
                for key, entry in reader._summary_cache.items():
                    if entry is not original.get(key) and cache.get(key) is original.get(key):
                        cache[key] = entry
                        self._summary_cache_dirty = True
                self._save_summary_cache()
        return result

    def listing(self, query_token: str = "", **kwargs):
        """One discovery pass for filtered rows, the archive badge and global activity."""
        if self._checkpoint is None:
            if kwargs.get("query", "").strip():
                return self._search(query_token, True, **kwargs)
            self.begin_search(query_token)
        with self._cache_lock:
            if self._shared_catalog is None:
                self._shared_catalog = self._catalog()
            try:
                rows = self.list_sessions(**kwargs)
                archived = self.count_archived_sessions()
                running = set()
                cache = self._load_summary_cache()
                now = time.time()
                for sid, (stat, path) in self._shared_catalog.items():
                    if self._checkpoint:
                        self._checkpoint()
                    if self._is_in_archived_dir(path) or now - stat.st_mtime > STALE_RUNNING_SECONDS:
                        continue
                    entry = cache.get(_summary_cache_key(path))
                    if not entry or (entry.mtime_ns,entry.size) != (stat.st_mtime_ns,stat.st_size):
                        try:
                            self._remember_rollout_summary(self._ensure_state(path))
                        except OSError:
                            continue
                        entry = cache.get(_summary_cache_key(path))
                    if entry and not entry.is_subagent and entry.summary.status == "running":
                        running.add(sid)
                for rec in self._delegations_map().values():
                    if not rec.archived and any(r.status in BUSY_STATES for r in rec.rounds):
                        running.add(rec.session_id or rec.record_id)
                return rows, archived, sorted(running)
            finally:
                self._shared_catalog = None

    def count_archived_sessions(self) -> int:
        with self._cache_lock:
            return len(self._list_sessions(query="", limit=None, archived=True, now_ts=None))

    def invalidate_session(self, session_id: str) -> None:
        with self._cache_lock:
            self._expanded = None
            cached_path = self._path_by_session_id.pop(session_id, None)
            if cached_path is not None:
                self._states_by_path.pop(cached_path, None)
            stale_paths = [
                path for path, st in self._states_by_path.items()
                if st.session_id == session_id or session_id in path.name
            ]
            for path in stale_paths:
                self._states_by_path.pop(path, None)
            entries = self._load_summary_cache()
            stale_keys = [
                key for key, entry in entries.items()
                if entry.session_id == session_id or session_id in key
            ]
            for key in stale_keys:
                entries.pop(key, None)
                self._summary_cache_dirty = True
            self._save_summary_cache()

    def has_rollout_file(self, session_id: str) -> bool:
        with self._cache_lock:
            path, _ = self._resolve_session_path(session_id)
            return path is not None

    def _list_sessions(
        self,
        *,
        query: str,
        limit: int | None,
        project_dir: str = "",
        archived: bool = False,
        now_ts: float | None = None,
    ) -> list[SessionSummary]:
        self._refresh_session_index()
        catalog = self._shared_catalog if self._shared_catalog is not None else self._catalog()
        files = sorted((item for item in catalog.values() if self._is_in_archived_dir(item[1]) == archived),
                       key=lambda item: item[0].st_mtime_ns, reverse=True)
        delegations = self._delegations_map()
        cached_summaries = self._load_summary_cache()
        q = Query(query) if query.strip() else None
        def matches(summary: SessionSummary, turns=None) -> bool:
            if project_dir and (not summary.project_dir or os.path.normcase(os.path.normpath(summary.project_dir)) != project_dir):
                return False
            if not q:
                return True
            sid = summary.session_id
            rec = delegations.get(sid)
            stat, path = catalog.get(sid, (None, None))
            def details():
                nonlocal turns
                if turns is None:
                    raw = self._warm_turns(path, stat, now_ts) if self._warm_turns and path else None
                    if raw is None:
                        raw = self._ensure_state(path).build_turns(now_ts=now_ts) if path else []
                    turns = _merge_turns_with_delegation(raw, rec)
                return turns

            def file_rounds():
                entry = cached_summaries.get(_summary_cache_key(path)) if path else None
                if entry and not rec and (entry.mtime_ns, entry.size) == (stat.st_mtime_ns, stat.st_size):
                    return entry.changed_file_rounds
                return {f.path: t.round_index for t in details() for f in t.changed_files}

            def body_search(terms):
                key = (sid, path, stat.st_mtime_ns if stat else 0, stat.st_size if stat else 0, _revision(rec), terms)
                return self._searches.result(key, lambda: locate_body(details(), terms, self._checkpoint))
            try:
                return q.locate(summary, file_rounds, body_search)
            except OSError:
                return False

        summaries: list[SessionSummary] = []
        seen_session_ids: set[str] = set()

        def _exists_in_other(sid: str | None) -> bool:
            return bool(sid and sid in catalog and self._is_in_archived_dir(catalog[sid][1]) != archived)

        for stat, path in files:
            if self._checkpoint:
                self._checkpoint()
            summary: SessionSummary | None = None
            merged = None
            entry = cached_summaries.get(_summary_cache_key(path)) if cached_summaries else None
            if entry is not None and (entry.mtime_ns, entry.size) == (stat.st_mtime_ns, stat.st_size):
                self._remember_session_path(path, entry.session_id, entry.is_subagent)
                if entry.is_subagent or entry.session_id in seen_session_ids:
                    continue
                if archived and _exists_in_other(entry.session_id):
                    continue
                delegation = delegations.get(entry.session_id)
                # Matching existing turns and synthetic delegation rounds requires the rollout timeline.
                if delegation is None or not delegation.rounds:
                    summary = self._apply_summary_context(entry.summary, entry.mtime_ns, now_ts)
                elif self._warm_turns:
                    raw = self._warm_turns(path, stat, now_ts)
                    if raw is not None:
                        merged = _merge_turns_with_delegation(raw, delegation)
                        base = self._apply_summary_context(entry.summary, entry.mtime_ns, now_ts)
                        summary = _merge_summary_with_delegation(base, delegation, len(merged), merged)
            if summary is None:
                try:
                    state = self._ensure_state(path, summary_stat=stat)
                except OSError:
                    continue
                # Hide internal Codex subagent child rollouts from the top-level list.
                if state.is_subagent or state.session_id in seen_session_ids:
                    self._remember_rollout_summary(state)
                    continue
                if archived and _exists_in_other(state.session_id):
                    continue
                summary = self._build_rollout_summary(state, delegations.get(state.session_id), now_ts)
            if summary.archived != archived:
                summary = summary.model_copy(update={"archived": archived})
            seen_session_ids.add(summary.session_id)
            if matches(summary, merged):
                summaries.append(summary)
                if not q and limit is not None and len(summaries) >= limit:
                    break

        # A recent delegation can bring an older rollout into the list.
        cutoff = min((summary.updated_at or "" for summary in summaries), default="") if limit is not None and len(summaries) >= limit else ""
        seen_records: set[str] = set()
        for rec in delegations.values():
            if self._checkpoint:
                self._checkpoint()
            if rec.record_id in seen_records:
                continue
            seen_records.add(rec.record_id)
            key = rec.session_id or rec.record_id
            if key in seen_session_ids:
                continue
            if not archived:
                # Hide Review-archived delegations and delegations whose rollout moved to archived_sessions/.
                if rec.archived or _exists_in_other(rec.session_id):
                    continue
            else:
                # Only show archived delegations here, and skip any whose rollout is back in active sessions/.
                if not rec.archived or _exists_in_other(rec.session_id):
                    continue
            summary = _synthetic_summary_from_delegation(rec)
            if summary.archived != archived:
                summary = summary.model_copy(update={"archived": archived})
            if (summary.updated_at or "") < cutoff or not matches(summary):
                continue
            if rec.session_id:
                path = self._path_by_session_id.get(key)
                if path is None or not path.exists() or self._is_in_archived_dir(path) != archived:
                    path = next((p for _, p in files if key in p.name), None)
                if path is not None:
                    with suppress(OSError):
                        state = self._ensure_state(path, summary_stat=path.stat())
                        if state.session_id == key and not state.is_subagent:
                            summary = self._build_rollout_summary(state, rec, now_ts)
                            if summary.archived != archived:
                                summary = summary.model_copy(update={"archived": archived})
            if matches(summary):
                summaries.append(summary)

        summaries.sort(key=lambda s: s.updated_at or "", reverse=True)
        self._save_summary_cache()
        return summaries[:limit]

    def find_invalid_sessions(self, *, limit: int | None = None, selected: set[str] | None = None) -> list[dict[str, object]]:
        """Find idle active sessions that failed/aborted or ended empty with zero replies and zero file changes."""
        with self._cache_lock:
            active = self._list_sessions(query="", limit=limit, archived=False, now_ts=None)
            candidates: list[dict[str, object]] = []
            for summary in active:
                if selected is not None and summary.session_id not in selected:
                    continue
                if (summary.archived or summary.status in ("running", "awaiting_confirmation") or summary.active_run_id
                        or summary.activity in ("waiting", "unknown")):
                    continue
                if summary.changed_file_count > 0 or summary.command_count > 0:
                    continue
                detail, _ = self._get_session_detail(summary.session_id, now_ts=None, indexed=True)
                if detail is None:
                    continue
                if (detail.summary.status in ("running", "awaiting_confirmation") or detail.summary.active_run_id
                        or detail.summary.activity in ("waiting", "unknown") or detail.cursor != detail.file_size):
                    continue
                if detail.total_changed_files > 0 or detail.total_commands > 0:
                    continue
                has_reply = any(
                    msg.text.strip()
                    for turn in detail.turns
                    for msg in turn.assistant_messages
                )
                if has_reply:
                    continue
                if detail.summary.status == "failed":
                    reason = "failed_empty"
                elif detail.summary.status == "aborted":
                    reason = "cancelled_empty"
                else:
                    reason = "empty_session"
                candidates.append({
                    "session_id": summary.session_id,
                    "title": summary.title,
                    "status": detail.summary.status,
                    "project_name": summary.project_name,
                    "updated_at": summary.updated_at,
                    "is_delegated": summary.is_delegated,
                    "reason": reason,
                })
            return candidates

    def get_session_changed_files(self, session_id: str) -> list[str]:
        with self._cache_lock:
            path = self._path_by_session_id.get(session_id)
            state = self._states_by_path.get(path) if path is not None else None
            if state is not None and state.session_id == session_id:
                return _rollout_changed_files(state)

            entries = self._load_summary_cache()
            if path is not None:
                key = _summary_cache_key(path)
                candidates = [(key, entries[key])] if key in entries else []
            else:
                sessions_dir = Path(_summary_cache_key(self.sessions_dir))
                candidates = sorted(
                    ((key, entry) for key, entry in entries.items()
                     if entry.session_id == session_id and Path(key).is_relative_to(sessions_dir)),
                    key=lambda item: (not item[1].is_subagent, item[1].mtime_ns),
                    reverse=True,
                )
            for key, entry in candidates:
                if entry.session_id != session_id:
                    continue
                with suppress(OSError):
                    stat = Path(key).stat()
                    if (entry.mtime_ns, entry.size) == (stat.st_mtime_ns, stat.st_size):
                        return entry.changed_file_paths.copy()
            return []

    def _desktop_paths(self, sid: str | None = None) -> dict[str, str]:
        db = self.sessions_dir.parent / "state_5.sqlite"
        if db.is_file():
            try:
                with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=.1)) as conn:
                    query = "SELECT id, rollout_path FROM threads"
                    rows = conn.execute(query) if sid is None else conn.execute(query + " WHERE id = ?", (sid,))
                    return {key: _summary_cache_key(Path(path.removeprefix("\\\\?\\")))
                            for key, path in rows
                            if isinstance(path, str) and path}
            except (sqlite3.Error, OSError, ValueError):
                pass
        return {}

    def _file_id(self, path: Path, stat: os.stat_result) -> str:
        entry = self._load_summary_cache().get(_summary_cache_key(path))
        if entry and (entry.mtime_ns, entry.size) == (stat.st_mtime_ns, stat.st_size):
            return entry.session_id
        stamp = (stat.st_mtime_ns, stat.st_size)
        known = self._headers.get(path)
        if known and known[0] == stamp:
            return known[1]
        # Filenames may contain both a thread id and a continuation id.
        with suppress(ValueError, AttributeError, TypeError, KeyError):
            with path.open("rb") as fh:
                first = json.loads(fh.readline(1024 * 1024))
            if first.get("type") == "session_meta":
                data = first["payload"]
                sid = data.get("id") or data.get("session_id")
                if isinstance(sid, str) and sid:
                    self._headers[path] = (stamp, sid)
                    return sid
        return self._ensure_state(path).session_id

    def _catalog(self) -> dict[str, tuple[os.stat_result, Path]]:
        desktop = self._desktop_paths()
        candidates: dict[str, list[tuple[os.stat_result, Path]]] = {}
        for archived in (False, True):
            for stat, path in self._discover_rollout_files(archived=archived):
                with suppress(OSError):
                    sid = self._file_id(path, stat)
                    candidates.setdefault(sid, []).append((stat, path))
        selected = {}
        self._path_info = {}
        for sid, files in candidates.items():
            # Active files precede archived ones, newest first within each root.
            chosen = next((pair for pair in files if _summary_cache_key(pair[1]) == desktop.get(sid)), None)
            source = "sqlite" if chosen else ("stale_index" if sid in desktop else "scan")
            selected[sid] = chosen or files[0]
            self._path_info[sid] = (source, len(files))
        self._headers = {path: self._headers[path] for files in candidates.values()
                         for _, path in files if path in self._headers}
        self._path_by_session_id = {sid: pair[1] for sid, pair in selected.items()}
        return selected

    def _resolve_session_path(self, session_id: str, *, indexed: bool = False) -> tuple[Path | None, bool]:
        if not indexed:
            # The list refresh recounts candidates. A tail poll only needs to recheck
            # the authoritative pointer when it still resolves to the same file.
            cached = self._path_by_session_id.get(session_id)
            if (cached and self._path_info.get(session_id, ("", 0))[0] == "sqlite"
                    and self._desktop_paths(session_id).get(session_id) == _summary_cache_key(cached)):
                with suppress(OSError):
                    if self._file_id(cached, cached.stat()) == session_id:
                        return cached, self._is_in_archived_dir(cached)
            self._catalog()
        path = self._path_by_session_id.get(session_id)
        return path, bool(path and self._is_in_archived_dir(path))

    def resume_snapshot(self, sid: str) -> str | None:
        """Capture the current rollout version without loading the conversation into Codex."""
        with self._cache_lock:
            path, archived = self._resolve_session_path(sid)
            if path is None or archived:
                return None
            stat = path.stat()
            return json.dumps([str(path), stat.st_mtime_ns, stat.st_size])

    def matches_snapshot(self, sid: str, snapshot: str) -> bool:
        return self.resume_snapshot(sid) == snapshot

    def _timeline_revision(self, path: Path, sid: str, meta: str, now_ts: float | None) -> str:
        # Offset alone cannot distinguish two files of identical size.
        state = self._states_by_path[path]
        latest = state.turns_by_id.get(state.active_turn_id)
        stale = bool(latest and latest.status == "running" and state._is_stale_running(now_ts))
        return json.dumps([meta, str(path), self._path_info.get(sid), self._index_titles.get(sid),
                           stale, state.file_mtime_ns], ensure_ascii=False)

    def expand(self, sid: str, number: int, tid: str, revision: str):
        with self._cache_lock:
            key = sid, number, tid, revision
            if self._expanded and self._expanded[0] == key:
                _, stamp, path, size, mtime, value = self._expanded
                if time.monotonic()-stamp < 30 and self.matches_snapshot(sid, json.dumps([path,mtime,size])):
                    return value
            detail, rev = self.page(sid, 1, number+1)
            if not detail or rev != revision or not detail.turns or detail.turns[0].turn_id != tid:
                raise ValueError("Session changed. Refresh and expand again.")
            turn = detail.turns[0].model_copy()
            if detail.rollout_path and any(c.output_truncated for c in turn.commands):
                path = Path(detail.rollout_path)
                expanded = self.pages.read(path,1,number+1,True) if self.pages and not self._get_delegation(sid) else None
                if expanded and expanded.turns and expanded.turns[0].turn_id==tid:
                    turn.commands = expanded.turns[0].commands
                else:
                    state = RolloutParseState(path=path,full_outputs=True)
                    state.feed_file()
                    matching = state.build_turns(only_ids={tid})
                    if matching:
                        turn = turn.model_copy(update={"commands":matching[0].commands})
                stat = path.stat()
                if (stat.st_size,stat.st_mtime_ns)!=(detail.file_size,detail.file_mtime_ns):
                    raise ValueError("Session changed. Refresh and expand again.")
            content = turn.model_dump_json()
            if detail.rollout_path and len(content)>65536:
                self._expanded = (key, time.monotonic(), detail.rollout_path, detail.file_size,
                                  detail.file_mtime_ns, content)
            return content

    def rebuild_page(self, sid: str, limit: int, before: int):
        """Bypass only the affected thread's caches and re-read the source."""
        with self._cache_lock:
            path, _ = self._resolve_session_path(sid)
            if path:
                self._states_by_path.pop(path, None)
                self._headers.pop(path, None)
                self._load_summary_cache().pop(_summary_cache_key(path), None)
                self._expanded = None
            detail, revision = self.get_session_detail(sid)
            if detail and limit > 0:
                end = min(len(detail.turns),before-1) if before>0 else len(detail.turns)
                detail = detail.model_copy(update={"turns":detail.turns[max(0,end-limit):end]})
            return detail, revision

    def page(self, sid: str, limit: int, before: int):
        if limit <= 0:
            return self.get_session_detail(sid)
        with self._cache_lock:
            self._refresh_session_index()
            # Merged delegation timelines may contain synthetic or replaced turns.
            if self.pages and not self._get_delegation(sid):
                path, archived = self._resolve_session_path(sid)
                if path and path not in self._states_by_path:
                    cached = self.pages.read(path, limit, before)
                    if cached and cached.summary.session_id == sid:
                        cached.summary = self._apply_summary_context(cached.summary, cached.file_mtime_ns, None)
                        cached.summary.archived = archived
                        cached.path_source, cached.candidate_count = self._path_info[sid]
                        revision = json.dumps(["", str(path), self._path_info[sid], self._index_titles.get(sid),
                                               False, cached.file_mtime_ns], ensure_ascii=False)
                        return cached, revision
            detail, rev = self.get_session_detail(sid)
            if detail:
                end = min(len(detail.turns),before-1) if before>0 else len(detail.turns)
                detail = detail.model_copy(update={"turns":detail.turns[max(0,end-limit):end]})
            return detail, rev

    def get_session_detail(
        self,
        session_id: str,
        *,
        now_ts: float | None = None,
    ) -> tuple[SessionDetail | None, str]:
        with self._cache_lock:
            return self._get_session_detail(session_id, now_ts=now_ts)

    def _get_session_detail(self, session_id: str, *, now_ts: float | None, indexed: bool = False) -> tuple[SessionDetail | None, str]:
        self._refresh_session_index()
        delegation = self._get_delegation(session_id)
        meta_ts = _revision(delegation)
        resolved_sid = delegation.session_id if (delegation and delegation.session_id) else session_id

        path, path_archived = (
            (None, False)
            if delegation and delegation.session_id is None
            else self._resolve_session_path(resolved_sid, indexed=indexed)
        )
        if path is None:
            if delegation is not None:
                return _synthetic_detail_from_delegation(delegation), meta_ts
            return None, ""

        state = self._ensure_state(path)
        detail = state.build_detail(
            indexed_title=self._index_titles.get(state.session_id),
            now_ts=now_ts,
        )
        if self.pages and not delegation and state._indexed != state.file_mtime_ns:
            # Store the unmodified title so a later rename can be resolved independently.
            self.pages.save(state, state.build_detail(now_ts=state.file_mtime_ns/1e9))
            state._indexed = state.file_mtime_ns
        merged_turns = _merge_turns_with_delegation(detail.turns, delegation)
        merged_summary = _merge_summary_with_delegation(detail.summary, delegation, len(merged_turns), merged_turns)
        if delegation:
            files = {f.path: f for t in merged_turns for f in t.changed_files}
            detail.total_changed_files = len(files)
            detail.all_changed_files = list(files.values())
            detail.total_commands = merged_summary.command_count
        if merged_summary.archived != path_archived:
            merged_summary = merged_summary.model_copy(update={"archived": path_archived})
        detail = detail.model_copy(
            update={
                "summary": merged_summary,
                "turns": merged_turns,
            }
        )
        detail.rollout_path = str(path)
        detail.path_source, detail.candidate_count = self._path_info[resolved_sid]
        return detail, self._timeline_revision(path, resolved_sid, meta_ts, now_ts)

    def poll_session_delta(
        self,
        session_id: str,
        after_cursor: int = 0,
        *,
        after_meta_ts: str = "",
        now_ts: float | None = None,
    ) -> tuple[SessionDelta | None, str]:
        with self._cache_lock:
            return self._poll_session_delta(session_id, after_cursor, after_meta_ts=after_meta_ts, now_ts=now_ts)

    def _poll_session_delta(
        self, session_id: str, after_cursor: int, *, after_meta_ts: str, now_ts: float | None,
    ) -> tuple[SessionDelta | None, str]:
        self._refresh_session_index()
        delegation = self._get_delegation(session_id)
        meta_ts = _revision(delegation)
        meta_changed = bool(meta_ts and meta_ts != after_meta_ts)
        resolved_sid = delegation.session_id if (delegation and delegation.session_id) else session_id

        path, path_archived = (
            (None, False)
            if delegation and delegation.session_id is None
            else self._resolve_session_path(resolved_sid)
        )
        if path is None:
            if delegation is None:
                return None, ""
            if not meta_changed and after_meta_ts == meta_ts:
                return (
                    SessionDelta(
                        session_id=resolved_sid,
                        changed=False,
                        reset=False,
                        cursor=0,
                        file_size=0,
                    ),
                    meta_ts,
                )
            synth = _synthetic_detail_from_delegation(delegation)
            return (
                SessionDelta(
                    session_id=synth.summary.session_id,
                    changed=True,
                    reset=True,
                    cursor=0,
                    file_size=0,
                    summary=synth.summary,
                    updated_turns=synth.turns,
                    total_commands=synth.total_commands,
                    total_changed_files=synth.total_changed_files,
                    all_changed_files=synth.all_changed_files,
                ),
                meta_ts,
            )

        state = self._states_by_path.get(path)
        if state is None and self.pages and not delegation and after_meta_ts:
            stamp = path.stat()
            rev = json.dumps(["", str(path), self._path_info[resolved_sid], self._index_titles.get(resolved_sid),
                              False, stamp.st_mtime_ns], ensure_ascii=False)
            if after_meta_ts == rev and after_cursor == stamp.st_size and self.pages.read(path, 0, 0):
                return SessionDelta(session_id=resolved_sid,changed=False,cursor=after_cursor,
                                    file_size=after_cursor), rev
        if state is None:
            state = RolloutParseState(path=path)
        self._retain_state(path, state)

        before = state.offset
        changed, was_reset, dirty_ids = state.feed_file()
        self._path_by_session_id[state.session_id] = path

        meta_ts = self._timeline_revision(path, resolved_sid, meta_ts, now_ts)
        if after_meta_ts.startswith("["):
            meta_changed = after_meta_ts != meta_ts
            if meta_changed and changed and not was_reset and after_cursor == before < state.offset:
                with suppress(ValueError, TypeError):
                    meta_changed = json.loads(after_meta_ts)[:-1] != json.loads(meta_ts)[:-1]
        client_behind = after_cursor < state.offset
        client_ahead = after_cursor > state.offset
        if not changed and not client_behind and not client_ahead and not meta_changed:
            return (
                SessionDelta(
                    session_id=state.session_id,
                    changed=False,
                    reset=False,
                    cursor=state.offset,
                    file_size=state.file_size,
                ),
                meta_ts,
            )

        rollout_turns = state.build_turns(now_ts=now_ts)
        all_turns = _merge_turns_with_delegation(rollout_turns, delegation)
        # Rollout updates can shift synthetic rounds or replace a prompt-matched turn ID.
        synthetic_timeline = len(all_turns) > len(rollout_turns) or (
            delegation is not None
            and any(rnd.turn_id is None for rnd in delegation.rounds)
        )
        need_full_turns = (
            was_reset
            or client_ahead
            or (after_cursor == 0)
            or meta_changed
            or (client_behind and (after_cursor != before or not dirty_ids or synthetic_timeline))
        )
        if need_full_turns:
            updated_turns = all_turns
        else:
            dirty_set = set(dirty_ids)
            updated_turns = [t for t in all_turns if t.turn_id in dirty_set]

        unique_files: dict[str, FileChangeRecord] = {}
        for t in all_turns:
            for fc in t.changed_files:
                unique_files[fc.path] = fc

        summary = state.build_summary(
            indexed_title=self._index_titles.get(state.session_id),
            turns=rollout_turns,
        )
        summary = _merge_summary_with_delegation(summary, delegation, len(all_turns), all_turns)
        if summary.archived != path_archived:
            summary = summary.model_copy(update={"archived": path_archived})
        return (
            SessionDelta(
                session_id=state.session_id,
                changed=True,
                reset=need_full_turns,
                rollout_path=str(path),
                path_source=self._path_info[resolved_sid][0],
                candidate_count=self._path_info[resolved_sid][1],
                cursor=state.offset,
                file_size=state.file_size,
                summary=summary,
                updated_turns=updated_turns,
                total_commands=sum(t.command_count for t in all_turns),
                total_changed_files=len(unique_files),
                all_changed_files=list(unique_files.values()),
            ),
            meta_ts,
        )
