"""Local execution guards shared by the Review server and CLI wrapper."""
from __future__ import annotations

import ctypes
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing, contextmanager
from functools import wraps
from pathlib import Path

from server.models import BUSY_STATES


def request_run_id(request_id: str) -> str:
    return "run-" + (uuid.UUID(request_id).hex if request_id else uuid.uuid4().hex[:10])


def blocked(summary) -> bool:
    return bool(summary.active_run_id or summary.status == "running"
                or summary.activity in {"waiting", "unknown", "cancelling", "stop_failed"})


def process_identity(pid: int | None) -> str | None:
    """Read creation time, so a recycled PID cannot be used to cancel another task."""
    if not pid or pid < 1:
        return None
    try:
        if sys.platform == "win32":
            from ctypes import wintypes as w
            dll = ctypes.WinDLL("kernel32", use_last_error=True)
            dll.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
            dll.OpenProcess.restype = w.HANDLE
            dll.CloseHandle.argtypes = (w.HANDLE,)
            dll.GetProcessTimes.argtypes = (w.HANDLE,) + (ctypes.POINTER(w.FILETIME),) * 4
            handle = dll.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                times = [w.FILETIME() for _ in range(4)]
                if dll.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
            finally:
                dll.CloseHandle(handle)
        elif sys.platform.startswith("linux"):
            return Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")[2].split()[19].decode()
        else:
            return subprocess.check_output(["ps", "-p", str(pid), "-o", "lstart="],
                                           timeout=2, text=True).strip() or None
    except (OSError, subprocess.SubprocessError, IndexError, ValueError, OverflowError):
        return None
    return None


@contextmanager
def reservation(root: Path, filename="followup.sqlite", timeout=3.0):
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / filename, timeout=timeout)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield


def serialize_record(fn):
    @wraps(fn)
    def locked(self, *args, **kwargs):
        with reservation(self.data_dir, "rounds.sqlite"):
            return fn(self, *args, **kwargs)
    return locked


def conflicts(store, workspace: Path, mode: str, worktree: str | None = None, *, sessions=None):
    # Newly created isolated worktrees do not share the original checkout.
    if mode == "worktree" and not worktree:
        return None
    target = Path(worktree or workspace).resolve()
    shared = None
    for rec in store.load_all():
        for rnd in rec.rounds:
            if rnd.status not in BUSY_STATES:
                continue
            if mode == rnd.isolation_mode == "read-only":
                continue
            location = rnd.worktree_path or rnd.workspace_dir or rec.workspace_dir
            if not location:
                continue
            other = Path(location).resolve()
            if target.is_relative_to(other) or other.is_relative_to(target):
                if mode != "read-only" and rnd.isolation_mode != "read-only":
                    return "writer"
                shared = "reader"
    if sessions is not None:
        # Desktop has no shared reservation with us. Cover observable active turns.
        for row in sessions.list_sessions(limit=None):
            if row.active_run_id or row.status != "running":
                continue
            location = row.execution_dir or row.project_dir
            if not location or not Path(location).is_absolute():
                continue
            try:
                other = Path(location).resolve()
            except (ValueError, RuntimeError, OSError):
                continue
            if target.is_relative_to(other) or other.is_relative_to(target):
                if mode != "read-only" and row.isolation_mode == "workspace-write":
                    return "writer"
                shared = "reader"
    return shared
