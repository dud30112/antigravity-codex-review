"""Separate explicit Codex file events from unrelated or unattributed Git changes."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from server.delegation_store import run_git


@dataclass
class GitSnapshot:
    root: Path
    entries: dict[str, tuple[str, int | None, int | None]]


def snapshot(cwd: Path) -> GitSnapshot | None:
    """Read only status and file metadata. Skip attribution on an incomplete snapshot."""
    try:
        top = run_git(cwd, ["rev-parse", "--show-toplevel"], timeout=5)
        if top.returncode or not top.stdout.strip():
            return None
        root = Path(top.stdout.rstrip("\r\n"))
        status = run_git(cwd, ["--no-optional-locks", "status", "--porcelain=v1", "-z", "-uall", "--", "."], timeout=10)
        if status.returncode:
            return None
        signatures = {}
        entries = iter(status.stdout.split("\0"))
        for item in entries:
            if len(item) < 4:
                continue
            flag, path = item[:2], item[3:]
            # In NUL porcelain rename destinations come first.
            if "R" in flag or "C" in flag:
                next(entries, None)
            try:
                st = (root / path).lstat()
                signatures[path] = (flag, st.st_size, st.st_mtime_ns)
            except FileNotFoundError:
                signatures[path] = (flag, None, None)
        return GitSnapshot(root, signatures)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def classify(cwd: Path, confirmed: set[str], before: GitSnapshot | None, after: GitSnapshot | None):
    if before is None or after is None or before.root != after.root:
        return [], []
    # Event paths are absolute or relative to the CLI cwd. Git paths are relative
    # to the repository root, which may be a parent of the selected project.
    known = {os.path.normcase(os.path.normpath(cwd / p)) for p in confirmed}
    changed, previous = [], []
    for name in sorted(before.entries.keys() | after.entries.keys()):
        if os.path.normcase(os.path.normpath(before.root / name)) in known:
            continue
        if before.entries.get(name) != after.entries.get(name):
            changed.append(Path(os.path.relpath(before.root / name, cwd)).as_posix())
        else:
            previous.append(Path(os.path.relpath(before.root / name, cwd)).as_posix())
    return changed, previous
