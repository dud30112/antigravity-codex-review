"""Desktop-owned follow-ups via the Codex app-server's opt-in queue protocol.

A rejected exec resume is the only entry point. Never resume from this helper,
write Codex state, or retry a request once queue/add may have reached Codex.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.codex_desktop import _AppServerSession, _path_key
from server.desktop_writer import desktop_writer
from server.models import DelegationRoundRecord, DelegationSessionRecord, DesktopReceipt

PENDING = "桌面复审结果尚未确认，消息可能仍会执行。请在 Codex 原会话核对队列与最新消息，勿重复派单。"
UNVERIFIED = "无法核实桌面会话的目录、只读权限或执行设置，未入队。请核对原会话或释放后继续。"
CHANGED = "原会话已更新或有待执行消息，未入队。请先核对原会话。"
_RPC_ERRORS = (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error)


@dataclass
class Outcome:
    code: str | None = None
    error: str | None = None
    receipt: DesktopReceipt | None = None
    turn_id: str | None = None
    model: str | None = None
    effort: str | None = None
    warning: str | None = None
    message: str = ""
    commands: int = 0


def _readonly(policy: dict) -> bool:
    if policy.get("type") == "read-only":
        return not policy.get("network_access") and not policy.get("writable_roots")
    fs = policy.get("file_system") or {}
    entries = fs.get("entries")
    return bool(policy.get("type") == "managed" and policy.get("network") == "restricted"
                and fs.get("type") == "restricted" and isinstance(entries, list) and entries
                and all(e.get("access") in ("read", "deny") for e in entries))


def _check_profile(home: Path, thread: dict, cwd: Path, path: Path, sid: str,
                   model: str | None, effort: str | None) -> Outcome | None:
    # thread/read is the public source for the thread model and effort. Use
    # persisted metadata only as an additional guard, never a rollout guess.
    failed = Outcome("desktop_unverified", UNVERIFIED)
    if (thread.get("id") != sid or thread.get("ephemeral") or thread.get("canAcceptDirectInput") is False
            or thread.get("modelProvider") != "openai" or not thread.get("path") or not thread.get("cwd")
            or _path_key(thread["path"]) != _path_key(path) or _path_key(thread["cwd"]) != _path_key(cwd)):
        return failed
    db_path = (home / "state_5.sqlite").resolve()
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = db.execute(
            "SELECT model,reasoning_effort,sandbox_policy,approval_mode,cwd,rollout_path "
            "FROM threads WHERE id=? AND archived=0", (sid,),
        ).fetchone()
    if (not row or not all(row) or row[3] not in {"never", "untrusted", "on-request", "on-failure"}
            or not _readonly(json.loads(row[2])) or _path_key(row[4]) != _path_key(cwd)
            or _path_key(row[5]) != _path_key(path)
            or row[:2] != (thread.get("model"), thread.get("reasoningEffort"))):
        return failed
    if not model or not effort:
        return failed
    if row[:2] != (model, effort):
        fields = "和".join(label for label, requested, actual in (
            ("模型", model, row[0]), ("推理强度", effort, row[1])
        ) if requested != actual)
        return Outcome("desktop_profile_mismatch",
                       f"等待确认。{fields}不一致，未入队。本轮请求 {model} / {effort}，Codex 桌面会话为 {row[0]} / {row[1]}。"
                       "桌面队列沿用原会话设置。请统一设置，或确认本轮使用桌面设置后再派单。",
                       model=row[0], effort=row[1])
    return None


def _input(rnd: DelegationRoundRecord) -> str:
    source = "Codex Review" if rnd.source_model == "Codex Review" else "Gemini / Codex Review"
    return f"[{source} · 只读复审 / read-only review]\n请仅审阅，不修改文件或设置，不申请额外权限。\n\n{rnd.prompt}"


def _events(path: Path, offset: int):
    """Consume only complete, newly appended records. Ignore a torn final line."""
    with path.open("rb") as stream:
        stream.seek(offset)
        for line in stream:
            if not line.endswith(b"\n"):
                break
            if line.strip():
                yield json.loads(line)


def observe(path: Path, receipt: DesktopReceipt, cwd: Path) -> Outcome:
    """Associate a native turn by queue provenance AND client ID, never by order or prompt."""
    result = Outcome("desktop_pending", PENDING, receipt)
    tid = None
    context: dict[str, Any] = {}
    for record in _events(path, receipt.offset):
        p = record.get("payload") or {}
        if record.get("type") == "turn_context" and tid and p.get("turn_id") == tid:
            context = p
            continue
        if record.get("type") != "event_msg":
            continue
        kind = p.get("type")
        if kind == "task_started":
            if result.turn_id:
                break
            queued = (p.get("turn_attribution") or {}).get("turn_trigger") == "queue"
            tid = p.get("turn_id") if queued else None
            context = {}
        if not tid:
            continue
        # Desktop records typed items. Older CLI rollouts emit user_message.
        item = p.get("item") or {}
        is_input = (kind == "user_message" and p.get("turn_id", tid) == tid) or (
            kind == "item_completed" and item.get("type") == "UserMessage" and p.get("turn_id") == tid
        )
        if is_input and (item if kind == "item_completed" else p).get("client_id") == receipt.client_id:
            result.turn_id = tid
            result.model, result.effort = context.get("model"), context.get("effort")
            notes = []
            if (result.model, result.effort) != (receipt.requested_model, receipt.requested_effort):
                notes.append(f"桌面执行设置与请求不一致。请求 {receipt.requested_model} / {receipt.requested_effort}，"
                             f"实际 {result.model or '未知'} / {result.effort or '未知'}。")
            if (not context.get("cwd") or _path_key(context["cwd"]) != _path_key(cwd)
                    or not _readonly(context.get("sandbox_policy") or {})):
                notes.append("桌面实际运行目录或只读权限与预检不符，请核对桌面会话。")
            result.warning = " ".join(notes) or None
        if kind in ("task_complete", "turn_aborted") and p.get("turn_id") == tid:
            if result.turn_id:
                if kind == "turn_aborted":
                    result.code, result.error = "desktop_aborted", "本轮复审已在 Codex 桌面端中止，请核对原会话。"
                else:
                    result.code = result.error = None
                break
            tid = None
        if result.turn_id and kind == "exec_command_begin":
            result.commands += 1
    return result


def _answer(rpc, sid: str, result: Outcome) -> str:
    # Retrieve the authorized review only through Codex's own turns API. Do
    # not pass through transcript history, unrelated turns or tool output.
    turns = rpc.call("thread/turns/list", {"threadId": sid, "limit": 3})["data"]
    for turn in turns:
        if turn.get("id") != result.turn_id or turn.get("status") != "completed":
            continue
        items = turn["items"]
        users = [i.get("clientId") for i in items if i.get("type") == "userMessage"]
        if users != [result.receipt.client_id]:
            return ""
        return next((i["text"] for i in reversed(items) if i.get("type") == "agentMessage"
                     and i.get("phase") in ("final_answer", None) and i.get("text")), "")
    return ""


def _withdraw(rpc, sid: str, receipt: DesktopReceipt, text: str) -> bool:
    if not receipt.submission_id:
        return False
    data = rpc.call("thread/queue/list", {"threadId": sid, "limit": 10})["data"]
    for item in data:
        if (item.get("id") == receipt.submission_id and item.get("clientUserMessageId") == receipt.client_id
                and len(item["input"]) == 1 and item["input"][0].get("text") == text):
            return rpc.call("thread/queue/delete", {
                "threadId": sid, "queuedSubmissionId": receipt.submission_id,
            }).get("deleted") is True
    return False


def _monitor(rpc, store, sid: str, rnd: DelegationRoundRecord, receipt: DesktopReceipt,
             path: Path, deadline: float) -> Outcome:
    current = Outcome("desktop_pending", PENDING, receipt)
    last_size = receipt.offset
    # The holder normally polls within seconds. A closed window, paused
    # queue or removed message should not consume the full review timeout.
    start_deadline = min(deadline, time.monotonic() + 60)
    while time.monotonic() < (deadline if current.turn_id else start_deadline):
        size = path.stat().st_size
        if size != last_size:
            seen = observe(path, receipt, Path(rnd.workspace_dir))
            if seen.turn_id and not current.turn_id:
                store.update_round(rnd.run_id, turn_id=seen.turn_id, model=seen.model,
                                   reasoning_effort=seen.effort, desktop_warning=seen.warning)
            last_size, current = size, seen
        if current.code != "desktop_pending":
            if not current.code:
                rpc.renew_deadline()
                current.message = _answer(rpc, sid, current)
                if not current.message:
                    current.code = "desktop_result_unavailable"
                    current.error = "桌面任务已结束，无法确认对应的最终答复。请在原会话查看，勿重复派单。"
            return current
        time.sleep(min(0.4, max(0, deadline - time.monotonic())))
    if not current.turn_id:
        rpc.renew_deadline()
        if _withdraw(rpc, sid, receipt, _input(rnd)):
            return Outcome("desktop_withdrawn", "等待超时，Codex 已确认移除本轮排队消息，复审未执行。", receipt)
    return current


def reconcile(store, record: DelegationSessionRecord, rnd: DelegationRoundRecord, *, removed=False):
    """Recover a late terminal event without submitting anything or guessing cancellation."""
    from server.session_store import SessionStore

    if not record.session_id or not rnd.desktop or rnd.status != "desktop_pending":
        return record
    sessions = SessionStore()
    try:
        snapshot = sessions.resume_snapshot(record.session_id)
        if not snapshot:
            return record
        path = Path(json.loads(snapshot)[0])
        seen = observe(path, rnd.desktop, Path(rnd.workspace_dir))
        if seen.code == "desktop_pending":
            if not removed or seen.turn_id:
                return record
            from server.codex_locator import locate_codex_binary
            with _AppServerSession(locate_codex_binary(), codex_home=sessions.sessions_dir.parent) as rpc:
                params = {"threadId": record.session_id, "limit": 1}
                if rpc.call("thread/queue/list", params)["data"] != []:
                    return record
                turns = rpc.call("thread/turns/list", params)["data"]
                if not turns or turns[0].get("status") not in ("completed", "interrupted", "failed"):
                    return record
            if not sessions.matches_snapshot(record.session_id, snapshot):
                return record
            seen.code = "desktop_removed"
            seen.error = "用户已核对桌面队列并确认移除，未重新发送。"
        return store.update_round(
            rnd.run_id, status="failed" if seen.code else "completed", ended=True,
            turn_id=seen.turn_id, model=seen.model, reasoning_effort=seen.effort,
            command_count=seen.commands, desktop_warning=seen.warning,
            error_code=seen.code, error_summary=seen.error,
        ) or record
    except _RPC_ERRORS:
        return record


def try_desktop(*, store, sessions, existing: DelegationSessionRecord | None, rnd: DelegationRoundRecord,
                binary: Path, snapshot: str | None, deadline: float) -> Outcome | None:
    """None means no Desktop handoff was attempted. All other outcomes stop exec retries."""
    if (not existing or not snapshot or existing.archived or existing.worktree_path
            or rnd.isolation_mode != "read-only" or existing.isolation_mode != "read-only"
            or not any(r.status == "completed" and r.isolation_mode == "read-only"
                       and _path_key(r.workspace_dir) == _path_key(rnd.workspace_dir) for r in existing.rounds)):
        return None
    sid = existing.session_id
    home = sessions.sessions_dir.parent
    try:
        if not sid or str(uuid.UUID(sid)) != sid:
            return None
    except ValueError:
        return None
    lock = home / "thread-writer-locks" / f"{sid}.lock"
    owner = desktop_writer(lock)
    if not owner:
        return None
    receipt = None
    try:
        raw_path, _, offset = json.loads(snapshot)
        path, cwd = Path(raw_path), Path(rnd.workspace_dir)
        if (not path.resolve().is_relative_to((home / "sessions").resolve())
                or _path_key(cwd) != _path_key(existing.workspace_dir)):
            return Outcome("desktop_unverified", UNVERIFIED)
        remaining = deadline - time.monotonic()
        if remaining < 1:
            return None
        with _AppServerSession(binary, codex_home=home, timeout=min(8, remaining)) as rpc:
            params = {"threadId": sid, "limit": 1}
            if rpc.call("thread/queue/list", params)["data"] != []:
                return Outcome("thread_changed", CHANGED)
            turns = rpc.call("thread/turns/list", params)["data"]
            if not turns or turns[0].get("status") != "completed":
                return Outcome("thread_changed", CHANGED)
            thread = rpc.call("thread/read", {"threadId": sid, "includeTurns": False})["thread"]
            error = _check_profile(home, thread, cwd, path, sid, rnd.model, rnd.reasoning_effort)
            if error:
                return error
            if desktop_writer(lock) != owner:
                return None
            if not sessions.matches_snapshot(sid, snapshot):
                return Outcome("thread_changed", CHANGED)
            if time.monotonic() >= deadline:
                return None
            candidate = DesktopReceipt(client_id=str(uuid.uuid4()), offset=offset,
                                       requested_model=rnd.model, requested_effort=rnd.reasoning_effort)
            record = store.update_round(rnd.run_id, desktop=candidate)
            if not record or not any(r.run_id == rnd.run_id and r.status == "running"
                                     and r.desktop == candidate for r in record.rounds):
                return Outcome("desktop_stopped", "派单已停止，未入队。")
            # Persist before sending. Even if the RPC reply is lost, we can
            # recognize this request and must never issue another one.
            receipt = candidate
            item = rpc.call("thread/queue/add", {
                "threadId": sid, "clientUserMessageId": receipt.client_id,
                "input": [{"type": "text", "text": _input(rnd)}],
            })["queuedSubmission"]
            if item.get("clientUserMessageId") == receipt.client_id and item.get("id"):
                receipt.submission_id = item["id"]
                store.update_round(rnd.run_id, desktop=receipt)
            return _monitor(rpc, store, sid, rnd, receipt, path, deadline)
    except (*_RPC_ERRORS, KeyboardInterrupt):
        if receipt is None:
            return Outcome("desktop_unverified", UNVERIFIED)
        return Outcome("desktop_pending", PENDING, receipt)
