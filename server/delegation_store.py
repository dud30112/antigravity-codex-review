"""Persistent delegation metadata store backed by `${PLUGIN_DATA}`."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import stat
import subprocess
import sys
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from server.execution import process_identity, serialize_record
from server.models import BUSY_STATES, DesktopReceipt
from server.command_output import decode_output
from server.models import (
    DelegationRoundRecord,
    DelegationSessionRecord,
    DelegationStatus,
    IsolationMode,
)

FOLLOWUP_STARTUP_GRACE_SECONDS = 10
CLI_RUNTIME_FILENAME = "runtime-cli.json"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_cli_data_dir(directory: Path) -> bool:
    # Match the host's PLUGIN_DATA layout, not arbitrary "cli" substrings in a user path.
    return (
        directory.parent.name.casefold() == "plugin_data"
        and directory.parent.parent.name.casefold() == "antigravity-cli"
    )


def runtime_pointer_path(data_dir: Path | None = None) -> Path:
    """Keep the original runtime.json stable for Desktop and older Gemini skills."""
    filename = CLI_RUNTIME_FILENAME if data_dir and _is_cli_data_dir(data_dir) else "runtime.json"
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "antigravity-codex-review" / filename
    return Path.home() / ".antigravity-codex-review" / filename


def _pointer_data_dir(pointer: Path) -> Path | None:
    try:
        payload = json.loads(pointer.read_text(encoding="utf-8"))
        directory = payload.get("data_dir") if isinstance(payload, dict) else None
        if isinstance(directory, str) and directory.strip():
            return Path(directory).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def resolve_data_dir(explicit: Path | str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()

    env_dir = os.environ.get("CODEX_REVIEW_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    pointer = runtime_pointer_path()
    directory = _pointer_data_dir(pointer) or _pointer_data_dir(pointer.with_name(CLI_RUNTIME_FILENAME))
    if directory is None:
        # A direct script invocation may precede the first MCP startup after an upgrade.
        desktop = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "antigravity-codex-review"
        return desktop.resolve() if (desktop / "settings.json").is_file() else pointer.parent / "data"
    if _is_cli_data_dir(directory):
        # Before host isolation, a CLI launch could replace the desktop pointer.
        # Recover the matching panel in the same profile, leaving CLI-only installs intact.
        desktop = directory.parents[2] / "antigravity" / "plugin_data" / directory.name
        if (desktop / "settings.json").is_file():
            return desktop.resolve()
    return directory


def run_git(cwd: Path, args: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        timeout=timeout,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
    )
    return subprocess.CompletedProcess(
        proc.args, proc.returncode,
        decode_output(proc.stdout).replace("\r\n", "\n"),
        decode_output(proc.stderr).replace("\r\n", "\n"),
    )


# Darwin's <sys/proc_info.h>: proc_bsdshortinfo, PROC_PIDT_SHORTBSDINFO.
_PROC_PIDT_SHORTBSDINFO = 13
_DARWIN_SZOMB = 5  # <sys/proc.h>


class _DarwinProcessInfo(ctypes.Structure):
    _fields_ = [
        ("pid", ctypes.c_uint32),
        ("ppid", ctypes.c_uint32),
        ("pgid", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("command", ctypes.c_char * 16),
        ("flags", ctypes.c_uint32),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
        ("ruid", ctypes.c_uint32),
        ("rgid", ctypes.c_uint32),
        ("svuid", ctypes.c_uint32),
        ("svgid", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32),
    ]


@lru_cache(maxsize=1)
def _darwin_pidinfo():
    func = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidinfo
    func.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    func.restype = ctypes.c_int
    return func


def is_process_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            # Error 5 (ACCESS_DENIED) still means the process exists.
            return ctypes.get_last_error() == 5
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass

    if sys.platform.startswith("linux"):
        # A zombie still has a PID, but it cannot run or be killed again.
        # Split after the closing parenthesis because comm can contain spaces and ')'.
        try:
            stat = Path(f"/proc/{pid}/stat").read_bytes()
        except OSError:
            pass  # Keep the signal probe result if procfs is unavailable.
        else:
            state = stat.rpartition(b")")[2].split(maxsplit=1)
            if state and state[0] in (b"Z", b"X"):
                return False
    elif sys.platform == "darwin":
        # Darwin has no procfs. Ask libproc directly instead of starting a
        # subprocess for each liveness check. A nonzero arg includes zombies.
        try:
            probe = _darwin_pidinfo()
        except (OSError, AttributeError):
            pass  # Preserve the signal probe result if libproc is unavailable.
        else:
            info = _DarwinProcessInfo()
            size = ctypes.sizeof(info)
            ctypes.set_errno(0)
            nread = probe(pid, _PROC_PIDT_SHORTBSDINFO, 1, ctypes.byref(info), size)
            if nread == size and info.pid == pid:
                return info.status != _DARWIN_SZOMB
            if nread <= 0 and ctypes.get_errno() == errno.ESRCH:
                return False  # Reaped between the signal and the status query.
    return True


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if sys.platform == "win32":
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        return bool(getattr(st, "st_file_attributes", 0) & reparse)
    return False


def _read_stderr_tail(
    path_str: str | None,
    *,
    logs_dir: Path | None = None,
    max_chars: int = 600,
    max_read_bytes: int = 65536,
) -> str | None:
    if not path_str:
        return None
    try:
        path = Path(path_str)
        if _is_reparse_or_symlink(path):
            return None
        resolved = path.resolve(strict=True)
        if logs_dir is not None:
            logs_root = logs_dir.resolve()
            if not resolved.is_relative_to(logs_root) or resolved == logs_root:
                return None
        if not resolved.is_file():
            return None
        with resolved.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_read_bytes))
            data = fh.read()
            if size > max_read_bytes:
                # Seeking into a UTF-8 character must not trigger legacy decoding.
                start = 0
                while start < min(3, len(data)) and 0x80 <= data[start] <= 0xBF:
                    start += 1
                if start:
                    try:
                        data[start:].decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                    else:
                        data = data[start:]
            raw = decode_output(data).strip()
    except OSError:
        return None
    if not raw:
        return None
    if len(raw) > max_chars:
        return "... " + raw[-max_chars:].lstrip()
    return raw


class DelegationStore:
    """Stores delegation run and multi-turn metadata in `${PLUGIN_DATA}/delegations`."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir = resolve_data_dir(data_dir)
        self.delegations_dir = self.data_dir / "delegations"
        self.worktrees_dir = self.data_dir / "worktrees"
        self.logs_dir = self.data_dir / "logs"
        self.outputs_dir = self.data_dir / "outputs"

    def _record_path(self, record_id: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in record_id)
        return self.delegations_dir / f"{safe}.json"

    def _save(self, record: DelegationSessionRecord) -> DelegationSessionRecord:
        record.updated_at = utc_now_iso()
        _atomic_write_json(self._record_path(record.record_id), record.model_dump(mode="json"))
        return record

    def load_all(self, *, verify_liveness: bool = True) -> list[DelegationSessionRecord]:
        if not self.delegations_dir.exists():
            return []
        records: list[DelegationSessionRecord] = []
        for path in self.delegations_dir.glob("*.json"):
            if path.name.startswith("."):
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                rec = DelegationSessionRecord.model_validate(raw)
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            if verify_liveness:
                rec = self._reconcile_liveness(rec)
            records.append(rec)
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return records

    def _reconcile_liveness(self, record: DelegationSessionRecord) -> DelegationSessionRecord:
        dead_run_ids: list[str] = []
        for rnd in record.rounds:
            if rnd.status in BUSY_STATES:
                if rnd.status == "desktop_pending":
                    from server.desktop_queue import reconcile
                    return reconcile(self, record, rnd)
                if rnd.pid is None and rnd.child_pid is None:
                    # App runs are visible before the wrapper has registered its PID.
                    with suppress(ValueError):
                        started_at = datetime.fromisoformat(rnd.started_at).timestamp()
                        if datetime.now(timezone.utc).timestamp() - started_at < FOLLOWUP_STARTUP_GRACE_SECONDS:
                            continue
                alive = is_process_alive(rnd.child_pid) or is_process_alive(rnd.pid)
                if not alive:
                    dead_run_ids.append(rnd.run_id)
        if not dead_run_ids:
            return record

        # Re-read the latest record on disk to avoid TOCTOU overwriting a just-completed round
        # or resurrecting a temporary run-*.json deleted during bind_session_id migration.
        path = self._record_path(record.record_id)
        try:
            fresh = DelegationSessionRecord.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            migrated = None
            for dead_id in dead_run_ids:
                migrated = self.get_by_run_id(dead_id, verify_liveness=False)
                if migrated is not None:
                    break
            if migrated is None or migrated.record_id == record.record_id:
                return record
            fresh = migrated
        except (OSError, json.JSONDecodeError, ValueError):
            return record

        changed = False
        dead_set = set(dead_run_ids)
        for rnd in fresh.rounds:
            if rnd.run_id in dead_set and rnd.status in BUSY_STATES:
                if is_process_alive(rnd.child_pid) or is_process_alive(rnd.pid):
                    continue
                if rnd.desktop:
                    from server.desktop_queue import PENDING
                    rnd.status = "desktop_pending"
                    rnd.error_summary = PENDING
                    rnd.error_code = "desktop_pending"
                    changed = True
                    continue
                rnd.status = "failed" if rnd.status == "running" else "cancelled"
                rnd.ended_at = rnd.ended_at or utc_now_iso()
                if not rnd.error_summary:
                    stderr_tail = _read_stderr_tail(rnd.stderr_log_path, logs_dir=self.logs_dir)
                    if stderr_tail:
                        rnd.error_summary = f"Delegation process exited unexpectedly:\n{stderr_tail}"
                    else:
                        rnd.error_summary = "Delegation process exited unexpectedly."
                changed = True
        if changed:
            try:
                self._save(fresh)
            except OSError:
                pass
        return fresh

    def get_by_session_id(
        self,
        session_id: str,
        *,
        verify_liveness: bool = True,
    ) -> DelegationSessionRecord | None:
        direct_path = self._record_path(session_id)
        if direct_path.is_file():
            try:
                rec = DelegationSessionRecord.model_validate(
                    json.loads(direct_path.read_text(encoding="utf-8"))
                )
                return self._reconcile_liveness(rec) if verify_liveness else rec
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        for rec in self.load_all(verify_liveness=verify_liveness):
            if rec.session_id == session_id or rec.record_id == session_id:
                return rec
        return None

    def get_by_run_id(self, run_id: str, *, verify_liveness: bool = False) -> DelegationSessionRecord | None:
        """Find a round's session record before or after Codex assigns its thread ID."""
        direct_path = self._record_path(run_id)
        if direct_path.is_file():
            try:
                rec = DelegationSessionRecord.model_validate(
                    json.loads(direct_path.read_text(encoding="utf-8"))
                )
                if any(r.run_id == run_id for r in rec.rounds):
                    return self._reconcile_liveness(rec) if verify_liveness else rec
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        for rec in self.load_all(verify_liveness=False):
            if any(r.run_id == run_id for r in rec.rounds):
                return self._reconcile_liveness(rec) if verify_liveness else rec
        return None

    def start_round(
        self,
        *,
        run_id: str,
        workspace_dir: str,
        prompt: str,
        isolation_mode: IsolationMode,
        source_model: str = "Gemini",
        title: str | None = None,
        session_id: str | None = None,
        worktree_path: str | None = None,
        worktree_branch: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        pid: int | None = None,
        stderr_log_path: str | None = None,
    ) -> tuple[DelegationSessionRecord, DelegationRoundRecord]:
        existing = self.get_by_session_id(session_id, verify_liveness=False) if session_id else None
        now = utc_now_iso()

        if existing is not None:
            round_index = len(existing.rounds) + 1
            eff_worktree = worktree_path or existing.worktree_path
            eff_branch = worktree_branch or existing.worktree_branch
            rnd = DelegationRoundRecord(
                round_index=round_index,
                run_id=run_id,
                source_model=source_model,
                title=title or existing.title,
                prompt=prompt,
                isolation_mode=isolation_mode,
                workspace_dir=workspace_dir or existing.workspace_dir,
                worktree_path=eff_worktree,
                worktree_branch=eff_branch,
                model=model,
                reasoning_effort=reasoning_effort,
                status="running",
                pid=pid, pid_identity=process_identity(pid),
                stderr_log_path=stderr_log_path,
                started_at=now,
            )
            existing.rounds.append(rnd)
            if title and not existing.title:
                existing.title = title
            if eff_worktree:
                existing.worktree_path = eff_worktree
            if eff_branch:
                existing.worktree_branch = eff_branch
            existing.workspace_dir = rnd.workspace_dir
            existing.isolation_mode = isolation_mode
            self._save(existing)
            return existing, rnd

        record_id = session_id or run_id
        rnd = DelegationRoundRecord(
            round_index=1,
            run_id=run_id,
            source_model=source_model,
            title=title,
            prompt=prompt,
            isolation_mode=isolation_mode,
            workspace_dir=workspace_dir,
            worktree_path=worktree_path,
            worktree_branch=worktree_branch,
            model=model,
            reasoning_effort=reasoning_effort,
            status="running",
            pid=pid, pid_identity=process_identity(pid),
            stderr_log_path=stderr_log_path,
            started_at=now,
        )
        record = DelegationSessionRecord(
            record_id=record_id,
            session_id=session_id,
            title=title,
            workspace_dir=workspace_dir,
            worktree_path=worktree_path,
            worktree_branch=worktree_branch,
            isolation_mode=isolation_mode,
            rounds=[rnd],
            updated_at=now,
        )
        self._save(record)
        return record, rnd

    @serialize_record
    def bind_session_id(self, run_id: str, session_id: str) -> DelegationSessionRecord | None:
        if not session_id:
            return None
        current = self.get_by_run_id(run_id)
        if current is None:
            return None
        if current.session_id == session_id and current.record_id == session_id:
            return current

        old_path = self._record_path(current.record_id)
        target = self.get_by_session_id(session_id, verify_liveness=False)
        if target is not None and target.record_id != current.record_id:
            # Merge rounds into existing session record.
            existing_run_ids = {r.run_id for r in target.rounds}
            for rnd in current.rounds:
                if rnd.run_id not in existing_run_ids:
                    rnd.round_index = len(target.rounds) + 1
                    target.rounds.append(rnd)
            if current.worktree_path and not target.worktree_path:
                target.worktree_path = current.worktree_path
                target.worktree_branch = current.worktree_branch
            self._save(target)
            if old_path.exists() and old_path != self._record_path(target.record_id):
                try:
                    old_path.unlink()
                except OSError:
                    pass
            return target

        current.record_id = session_id
        current.session_id = session_id
        self._save(current)
        new_path = self._record_path(session_id)
        if old_path.exists() and old_path != new_path:
            try:
                old_path.unlink()
            except OSError:
                pass
        return current

    @serialize_record
    def update_round(
        self,
        run_id: str,
        *,
        pid: int | None = None,
        child_pid: int | None = None,
        waiting_for_writer: bool | None = None,
        desktop: DesktopReceipt | None = None,
        desktop_model: str | None = None,
        desktop_reasoning_effort: str | None = None,
        desktop_warning: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        worktree_path: str | None = None,
        worktree_branch: str | None = None,
        turn_id: str | None = None,
        status: DelegationStatus | None = None,
        exit_code: int | None = None,
        duration_ms: int | None = None,
        command_count: int | None = None,
        changed_files: list[str] | None = None,
        workspace_changes: list[str] | None = None,
        preexisting_changes: list[str] | None = None,
        final_message: str | None = None,
        error_summary: str | None = None,
        error_code: str | None = None,
        stderr_log_path: str | None = None,
        full_output_path: str | None = None,
        ended: bool = False,
    ) -> DelegationSessionRecord | None:
        rec = self.get_by_run_id(run_id)
        if rec is None:
            return None
        target_round = next((r for r in rec.rounds if r.run_id == run_id), None)
        if target_round is None:
            return None

        if status == "awaiting_confirmation" and (
            target_round.status != "running" or target_round.desktop or target_round.turn_id
        ):
            # Cancellation or a durable submission wins over a late preflight.
            return rec

        # Claim the handoff under the same record lock as cancellation. Once
        # claimed, stopping the wrapper cannot cancel a durable Desktop input.
        if desktop is not None:
            if target_round.status != "running":
                return rec
            target_round.desktop = desktop
            target_round.waiting_for_writer = False
            target_round.child_pid = target_round.child_identity = None
        if target_round.desktop and status in ("cancelling", "stop_failed", "cancelled"):
            return rec
        if desktop_warning is not None:
            target_round.desktop_warning = desktop_warning
        if target_round.status == "desktop_pending" and status in ("completed", "failed"):
            target_round.error_summary = target_round.error_code = None
        if target_round.status in ("cancelling", "stop_failed", "cancelled") and status in ("completed", "failed"):
            status, ended, error_summary = None, False, None
        if status in ("cancelling", "stop_failed") and target_round.status not in BUSY_STATES:
            return rec
        if workspace_changes is not None:
            target_round.workspace_changes = workspace_changes
        if preexisting_changes is not None:
            target_round.preexisting_changes = preexisting_changes
        if pid is not None:
            target_round.pid_identity = process_identity(pid)
            target_round.pid = pid
        if child_pid is not None:
            target_round.child_identity = process_identity(child_pid)
            target_round.child_pid = child_pid
        if waiting_for_writer is not None and target_round.status == "running":
            target_round.waiting_for_writer = waiting_for_writer
            if waiting_for_writer:
                # Only the wrapper remains alive between rejected resume attempts.
                target_round.child_pid = target_round.child_identity = None
        if model is not None:
            target_round.model = model
        if reasoning_effort is not None:
            target_round.reasoning_effort = reasoning_effort
        if worktree_path is not None:
            target_round.worktree_path = rec.worktree_path = worktree_path
        if worktree_branch is not None:
            target_round.worktree_branch = rec.worktree_branch = worktree_branch
        if turn_id is not None:
            target_round.turn_id = turn_id
        if status is not None:
            target_round.status = status
        if exit_code is not None:
            target_round.exit_code = exit_code
        if duration_ms is not None:
            target_round.duration_ms = duration_ms
        if command_count is not None:
            target_round.command_count = command_count
        if changed_files is not None:
            target_round.changed_files = changed_files
        if final_message is not None:
            target_round.final_message = final_message
        if error_summary is not None:
            target_round.error_summary = error_summary
        if error_code is not None:
            target_round.error_code = error_code
        if error_code == "desktop_profile_mismatch" and target_round.result_status == "awaiting_confirmation":
            # A rejected preflight has no DesktopReceipt. Keep the observed
            # settings with the draft even if either side changes later.
            target_round.desktop_model = desktop_model
            target_round.desktop_reasoning_effort = desktop_reasoning_effort
        if stderr_log_path is not None:
            target_round.stderr_log_path = stderr_log_path
        if full_output_path is not None:
            target_round.full_output_path = full_output_path
        if ended:
            target_round.ended_at = utc_now_iso()
            target_round.waiting_for_writer = False

        return self._save(rec)

    def _find_record(
        self,
        session_or_record_id: str,
        *,
        verify_liveness: bool = True,
    ) -> DelegationSessionRecord | None:
        if session_or_record_id.startswith("run-"):
            rec = self.get_by_run_id(session_or_record_id, verify_liveness=verify_liveness)
            if rec is not None:
                return rec
        return self.get_by_session_id(session_or_record_id, verify_liveness=verify_liveness)

    def set_archived(self, session_or_record_id: str, archived: bool) -> DelegationSessionRecord | None:
        rec = self._find_record(session_or_record_id, verify_liveness=True)
        if rec is None:
            return None
        if archived and any(rnd.status in BUSY_STATES for rnd in rec.rounds):
            raise ValueError("Cannot archive a session while a task is running.")
        rec.archived = bool(archived)
        rec.archived_at = utc_now_iso() if archived else None
        return self._save(rec)

    @staticmethod
    def _safe_unlink_within(path_str: str | None, root: Path) -> bool:
        if not path_str:
            return False
        try:
            if not root.exists():
                return False
            root_resolved = root.resolve(strict=True)
            candidate = Path(path_str)
            if _is_reparse_or_symlink(candidate):
                return False
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(root_resolved) or resolved == root_resolved or not resolved.is_file():
                return False
            resolved.unlink(missing_ok=True)
            return True
        except (OSError, RuntimeError, ValueError):
            return False

    def delete_record(self, session_or_record_id: str, *, remove_worktree=False, remove_outputs=False) -> dict[str, object]:
        rec = self._find_record(session_or_record_id, verify_liveness=True)
        if rec is None:
            return {"found": False, "deleted": False, "removed_outputs": 0, "worktree_warning": None}
        if any(rnd.status in BUSY_STATES for rnd in rec.rounds):
            raise ValueError("Cannot delete a session while a task is running.")

        worktree_warning: str | None = None
        if remove_worktree and rec.worktree_path:
            wt_res = remove_session_worktree(self, rec.session_id or rec.record_id)
            if wt_res.get("error"):
                worktree_warning = str(wt_res["error"])

        removed_outputs = 0
        for rnd in rec.rounds if remove_outputs else ():
            if self._safe_unlink_within(rnd.full_output_path, self.outputs_dir):
                removed_outputs += 1
            self._safe_unlink_within(rnd.stderr_log_path, self.logs_dir)

        rec_path = self._record_path(rec.record_id)
        try:
            rec_path.unlink(missing_ok=True)
        except OSError as exc:
            return {
                "found": True,
                "deleted": False,
                "record_id": rec.record_id,
                "removed_outputs": removed_outputs,
                "worktree_warning": worktree_warning,
                "error": str(exc),
            }
        return {
            "found": True,
            "deleted": True,
            "record_id": rec.record_id,
            "removed_outputs": removed_outputs,
            "worktree_warning": worktree_warning,
        }


def _worktree_check(path: Path, workspace: str | None) -> tuple[str, int]:
    if not workspace or not (path / ".git").is_file():
        return "unknown", 0
    try:
        status = run_git(path, ["status", "--porcelain", "--untracked-files=all", "--ignored=matching"])
        if status.returncode:
            return "unknown", 0
        if status.stdout.strip():
            return "dirty", len(status.stdout.splitlines())
        head = run_git(path, ["rev-parse", "--verify", "HEAD"])
        if head.returncode or not head.stdout.strip():
            return "unknown", 0
        merged = run_git(Path(workspace), ["merge-base", "--is-ancestor", head.stdout.strip(), "HEAD"])
        if merged.returncode:
            return ("unmerged" if merged.returncode == 1 else "unknown"), 0
        return "clean", 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unknown", 0


def _remove_git_worktree(path: Path, workspace: str | None) -> str | None:
    status, _ = _worktree_check(path, workspace)
    if status != "clean" or not workspace:
        return f"Worktree retained ({status})."
    result = run_git(Path(workspace), ["worktree", "remove", "--", str(path)])
    if result.returncode or path.exists():
        return (result.stderr or result.stdout).strip() or "Git worktree removal failed."
    return None


def _clear_worktree_metadata(store: DelegationStore, removed_paths: set[Path]) -> None:
    if not removed_paths:
        return
    removed_keys = {os.path.normcase(str(p)) for p in removed_paths}
    for rec in store.load_all(verify_liveness=False):
        if any(rnd.status in BUSY_STATES for rnd in rec.rounds):
            continue
        changed = False
        if rec.worktree_path:
            key = os.path.normcase(str(Path(rec.worktree_path).resolve(strict=False)))
            if key in removed_keys:
                rec.worktree_path = None
                rec.worktree_branch = None
                changed = True
        for rnd in rec.rounds:
            if rnd.worktree_path:
                rkey = os.path.normcase(str(Path(rnd.worktree_path).resolve(strict=False)))
                if rkey in removed_keys:
                    rnd.worktree_path = None
                    rnd.worktree_branch = None
                    changed = True
        if changed:
            with suppress(OSError):
                store._save(rec)


def prune_idle_worktrees(store: DelegationStore, *, preview=False, paths: list[str] | None = None) -> dict:
    """Remove idle worktree directories from the plugin's managed worktree root."""
    result: dict[str, list[str]] = {"removed": [], "skipped_running": [], "errors": []}
    if preview:
        result["items"] = []
    selection = set(paths) if paths is not None else None
    root = store.worktrees_dir
    try:
        if _is_reparse_or_symlink(root) or root.resolve(strict=True) != root:
            result["errors"].append(f"{root}: Worktree root resolves outside its managed path.")
            return result
        candidates = sorted(root.iterdir())
    except FileNotFoundError:
        return result
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        result["errors"].append(f"{root}: {exc}")
        return result

    workspaces: dict[Path, str] = {}
    running: set[Path] = set()
    for record in store.load_all(verify_liveness=False):
        references = [(record.worktree_path, record.workspace_dir)]
        references.extend((round_record.worktree_path, round_record.workspace_dir) for round_record in record.rounds)
        active = any(round_record.status in BUSY_STATES for round_record in record.rounds)
        for raw_path, workspace in references:
            if not raw_path:
                continue
            try:
                path = Path(raw_path).resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if workspace:
                workspaces.setdefault(path, workspace)
            if active:
                running.add(path)

    removed_resolved: set[Path] = set()
    for path in candidates:
        try:
            if not path.is_dir():
                continue
            if _is_reparse_or_symlink(path) or path.resolve(strict=True) != path:
                result["errors"].append(f"{path}: Worktree directory resolves outside its managed path.")
                continue
            if selection is not None and str(path) not in selection:
                continue
            status, count = ("running", 0) if path in running else _worktree_check(path, workspaces.get(path))
            if preview:
                result["items"].append({"path": str(path), "status": status, "changes": count})
                continue
            if status == "running":
                result["skipped_running"].append(str(path))
            elif status != "clean":
                result.setdefault("protected", []).append(str(path))
            else:
                git_error = _remove_git_worktree(path, workspaces.get(path))
                if git_error:
                    result["errors"].append(f"{path}: {git_error}")
                else:
                    result["removed"].append(str(path))
                    removed_resolved.add(path)
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            result["errors"].append(f"{path}: {exc}")
    if removed_resolved:
        _clear_worktree_metadata(store, removed_resolved)
    return result


def _resolve_managed_worktree(store: DelegationStore, raw_worktree: str | None) -> tuple[Path | None, str | None]:
    if not raw_worktree or not raw_worktree.strip():
        return None, "Session does not have a managed worktree."
    try:
        if _is_reparse_or_symlink(store.worktrees_dir):
            return None, "Worktree root resolves outside its managed path."
        root = store.worktrees_dir.resolve(strict=True)
        target = Path(raw_worktree).expanduser()
        if _is_reparse_or_symlink(target):
            return None, "Worktree directory resolves outside its managed path."
        resolved = target.resolve(strict=True)
    except FileNotFoundError:
        return None, "Managed worktree directory no longer exists."
    except (OSError, RuntimeError, ValueError) as exc:
        return None, str(exc)
    if not resolved.is_relative_to(root) or resolved == root:
        return None, "Worktree directory resolves outside its managed path."
    # Ensure no intermediate component inside root is a symlink/junction.
    rel_parts = resolved.relative_to(root).parts
    cursor = root
    for part in rel_parts:
        cursor = cursor / part
        if _is_reparse_or_symlink(cursor):
            return None, "Worktree directory resolves outside its managed path."
    if not resolved.is_dir():
        return None, "Managed worktree path is not a directory."
    return resolved, None


def _preview_untracked_files(wt_path: Path, untracked_rel_paths: list[str], budget_chars: int) -> str:
    if not untracked_rel_paths or budget_chars <= 0:
        return ""
    try:
        wt_root = wt_path.resolve(strict=True)
    except (OSError, RuntimeError):
        return ""
    sections: list[str] = []
    remaining = budget_chars
    for rel in untracked_rel_paths[:20]:
        if remaining <= 80:
            break
        fp = wt_root / rel
        try:
            if _is_reparse_or_symlink(fp):
                continue
            resolved = fp.resolve(strict=True)
            if not resolved.is_relative_to(wt_root) or resolved == wt_root:
                continue
            cursor = wt_root
            escaped = False
            for part in resolved.relative_to(wt_root).parts:
                cursor = cursor / part
                if _is_reparse_or_symlink(cursor):
                    escaped = True
                    break
            if escaped or not resolved.is_file():
                continue
            max_bytes = min(8192, remaining)
            with resolved.open("rb") as fh:
                raw_bytes = fh.read(max_bytes)
            if b"\x00" in raw_bytes:
                snippet = f"--- /dev/null\n+++ b/{rel}\n(binary untracked file)\n"
            else:
                text = raw_bytes.decode("utf-8", errors="replace")
                added = "\n".join(f"+{line}" for line in text.splitlines())
                snippet = f"--- /dev/null\n+++ b/{rel}\n{added}\n"
        except (OSError, RuntimeError, ValueError):
            continue
        sections.append(snippet)
        remaining -= len(snippet)
    return "\n".join(sections)


def shared_workspace_diff(rec: DelegationSessionRecord, max_chars: int = 60000) -> dict[str, object]:
    """Tracked changes in the actual workspace, not attributed to a single round."""
    root = Path(rec.workspace_dir)
    if not rec.workspace_dir or not root.is_absolute() or not root.is_dir():
        return {"available": False, "error": "工作目录不可用"}
    try:
        args = ["-c", "core.quotepath=false", "diff", "--no-ext-diff", "--no-textconv"]
        diff = run_git(root, [*args, "HEAD", "--", "."])
        if diff.returncode:
            diff = run_git(root, [*args, "--", "."])
        if diff.returncode:
            return {"available": False, "error": "工作目录没有可用的 Git 差异"}
        status = run_git(root, ["-c", "core.quotepath=false", "status", "--short", "--", "."])
        return {"available": True, "shared": True, "worktree_path": str(root),
                "status_lines": status.stdout.splitlines()[:200], "diff": diff.stdout[:max_chars],
                "truncated": len(diff.stdout) > max_chars or len(status.stdout.splitlines()) > 200}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "error": str(exc)}


def get_session_worktree_diff(
    store: DelegationStore,
    session_id: str,
    *,
    max_diff_chars: int = 60000,
) -> dict[str, object]:
    """Return git status, unmerged commits, and unified diff preview for a session's managed worktree."""
    rec = store.get_by_session_id(session_id, verify_liveness=True)
    if rec is None:
        return {"available": False, "error": "Session delegation record not found."}
    wt_path, err = _resolve_managed_worktree(store, rec.worktree_path)
    if wt_path is None:
        return {
            "available": False,
            "worktree_path": rec.worktree_path,
            "branch": rec.worktree_branch,
            "error": err,
        }

    try:
        status_proc = run_git(wt_path, ["status", "--porcelain=v1", "-z", "-uall"])
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "worktree_path": str(wt_path),
            "branch": rec.worktree_branch,
            "error": str(exc),
        }
    if status_proc.returncode != 0:
        return {
            "available": False,
            "worktree_path": str(wt_path),
            "branch": rec.worktree_branch,
            "error": (status_proc.stderr or status_proc.stdout).strip() or "Failed to read worktree status.",
        }
    status_lines: list[str] = []
    untracked_paths: list[str] = []
    entries = iter(status_proc.stdout.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        xy = entry[:2]
        path_part = entry[3:]
        if "R" in xy or "C" in xy:
            orig_path = next(entries, None)
            if orig_path:
                status_lines.append(f"{xy} {orig_path} -> {path_part}")
            else:
                status_lines.append(f"{xy} {path_part}")
        else:
            status_lines.append(f"{xy} {path_part}")
            if xy == "??":
                untracked_paths.append(path_part)

    try:
        diff_proc = run_git(wt_path, ["-c", "core.quotepath=false", "diff", "HEAD"])
        if diff_proc.returncode != 0:
            diff_proc = run_git(wt_path, ["-c", "core.quotepath=false", "diff"])
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "worktree_path": str(wt_path),
            "branch": rec.worktree_branch,
            "error": str(exc),
        }
    if diff_proc.returncode != 0:
        return {
            "available": False,
            "worktree_path": str(wt_path),
            "branch": rec.worktree_branch,
            "error": (diff_proc.stderr or diff_proc.stdout).strip() or "Failed to read worktree diff.",
        }

    unmerged_commits: list[str] = []
    if rec.workspace_dir and Path(rec.workspace_dir).is_dir():
        with suppress(OSError, subprocess.SubprocessError):
            base_proc = run_git(Path(rec.workspace_dir), ["rev-parse", "HEAD"])
            if base_proc.returncode == 0 and base_proc.stdout.strip():
                base_sha = base_proc.stdout.strip()
                log_proc = run_git(wt_path, ["log", "--oneline", "-n", "20", f"{base_sha}..HEAD"])
                if log_proc.returncode == 0:
                    unmerged_commits = [line for line in log_proc.stdout.splitlines() if line.strip()]

    raw_diff = diff_proc.stdout or ""
    if untracked_paths and len(raw_diff) < max_diff_chars:
        untracked_preview = _preview_untracked_files(wt_path, untracked_paths, max_diff_chars - len(raw_diff))
        if untracked_preview:
            raw_diff = f"{raw_diff}\n{untracked_preview}".lstrip("\n")

    truncated = len(raw_diff) > max_diff_chars
    diff_text = raw_diff[:max_diff_chars] if truncated else raw_diff
    return {
        "available": True,
        "worktree_path": str(wt_path),
        "branch": rec.worktree_branch,
        "status_lines": status_lines,
        "unmerged_commits": unmerged_commits,
        "diff": diff_text,
        "truncated": truncated,
        "error": None,
    }


def remove_session_worktree(store: DelegationStore, session_id: str) -> dict[str, object]:
    """Safely remove a single idle session's managed worktree."""
    rec = store.get_by_session_id(session_id, verify_liveness=True)
    if rec is None:
        return {"removed": False, "error": "Session delegation record not found."}
    if any(rnd.status in BUSY_STATES for rnd in rec.rounds):
        return {
            "removed": False,
            "worktree_path": rec.worktree_path,
            "error": "Cannot remove worktree while the session has a running task.",
        }
    wt_path, err = _resolve_managed_worktree(store, rec.worktree_path)
    if wt_path is None:
        # Only clear stale metadata when the target truly does not exist (not a dangling link)
        # and belonged inside the managed worktrees directory.
        if rec.worktree_path:
            raw_target = Path(rec.worktree_path).expanduser()
            exists_or_link = raw_target.exists() or _is_reparse_or_symlink(raw_target)
            if not exists_or_link:
                with suppress(OSError, RuntimeError, ValueError):
                    root = store.worktrees_dir.resolve(strict=False)
                    candidate = raw_target.resolve(strict=False)
                    if candidate.is_relative_to(root) and candidate != root:
                        stale = rec.worktree_path
                        rec.worktree_path = None
                        rec.worktree_branch = None
                        for rnd in rec.rounds:
                            if rnd.worktree_path == stale:
                                rnd.worktree_path = None
                                rnd.worktree_branch = None
                        store._save(rec)
                        return {"removed": True, "worktree_path": stale, "error": None}
        return {"removed": False, "worktree_path": rec.worktree_path, "error": err}

    try:
        git_error = _remove_git_worktree(wt_path, rec.workspace_dir)
        if git_error:
            return {"removed": False, "worktree_path": str(wt_path), "error": git_error}
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return {"removed": False, "worktree_path": str(wt_path), "error": str(exc)}

    removed_str = str(wt_path)
    rec.worktree_path = None
    rec.worktree_branch = None
    for rnd in rec.rounds:
        if rnd.worktree_path and Path(rnd.worktree_path).resolve(strict=False) == wt_path:
            rnd.worktree_path = None
            rnd.worktree_branch = None
    try:
        store._save(rec)
    except OSError as exc:
        return {"removed": True, "worktree_path": removed_str, "error": f"Worktree removed, but metadata save failed: {exc}"}
    return {"removed": True, "worktree_path": removed_str, "error": git_error}
