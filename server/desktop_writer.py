"""Identify the Windows Store Codex process holding a thread, without touching its lock."""
from __future__ import annotations

import ctypes as c
import sys
from ctypes import wintypes as w
from pathlib import Path

from server.execution import process_identity


class _Process(c.Structure):
    _fields_ = [("pid", w.DWORD), ("started", w.FILETIME)]


class _Record(c.Structure):
    _fields_ = [
        ("process", _Process), ("application", w.WCHAR * 256), ("service", w.WCHAR * 64),
        ("kind", w.DWORD), ("state", w.DWORD), ("session", w.DWORD), ("restartable", w.BOOL),
    ]


def desktop_writer(lock: Path) -> tuple[int, str] | None:
    """Fail closed on unknown packages, inaccessible handles, PID reuse or multiple users."""
    if sys.platform != "win32" or not lock.is_file():
        return None
    try:
        return _identify(lock)
    except (AttributeError, OSError, ValueError):
        return None


def _identify(lock: Path) -> tuple[int, str] | None:
    rm = c.WinDLL("rstrtmgr")
    session, key = w.DWORD(), c.create_unicode_buffer(33)
    if rm.RmStartSession(c.byref(session), 0, key):
        return None
    try:
        if rm.RmRegisterResources(session, 1, (w.LPCWSTR * 1)(str(lock)), 0, None, 0, None):
            return None
        need, count, why = w.UINT(), w.UINT(1), w.DWORD()
        record = _Record()
        if rm.RmGetList(session, c.byref(need), c.byref(count), c.byref(record), c.byref(why)) or count.value != 1:
            return None
    finally:
        rm.RmEndSession(session)

    kernel = c.WinDLL("kernel32")
    kernel.OpenProcess.restype = w.HANDLE
    pid = record.process.pid
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    handle = w.HANDLE(handle)
    try:
        start = record.process.started
        identity = str((start.dwHighDateTime << 32) | start.dwLowDateTime)
        if process_identity(pid) != identity:
            return None
        family, length = c.create_unicode_buffer(256), w.UINT(256)
        if kernel.GetPackageFamilyName(handle, c.byref(length), family):
            return None
        image, size = c.create_unicode_buffer(1024), w.DWORD(1024)
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, c.byref(size)):
            return None
        if family.value == "OpenAI.Codex_2p2nqsd0c76g0" and Path(image.value).name.lower() == "codex.exe":
            return pid, identity
        return None
    finally:
        kernel.CloseHandle(handle)
