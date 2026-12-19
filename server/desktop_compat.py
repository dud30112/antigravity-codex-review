"""Conservative file updates for optional Codex Desktop compatibility sync."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path


def revision(path: Path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def replace_if_current(path: Path, expected, data: bytes, *, backup=False, remainder=None):
    """Stage in the same folder; abandon the update if another writer was observed."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".review-", suffix=".tmp", delete=False) as out:
        temp = Path(out.name)
    try:
        with temp.open("wb") as out:
            out.write(data)
            if remainder is not None:
                shutil.copyfileobj(remainder, out, length=1024 * 1024)
                remainder.close()
            out.flush()
            os.fsync(out.fileno())
        if backup:
            backup_path = path.with_name(path.name + ".agy-orbit.bak")
            if backup_path.is_symlink():
                raise OSError("Backup target is a symbolic link.")
            shutil.copy2(path, backup_path)
        if revision(path) != expected:
            raise OSError(f"{path.name} changed during synchronization. Please retry.")
        os.replace(temp, path)
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)


def promote_rollout(home: Path, session_id: str, rollout: str):
    """Only update the matching, closed exec rollout under the active sessions directory."""
    path = Path(rollout).resolve(strict=True)
    if not path.is_relative_to((home / "sessions").resolve()) or path.suffix != ".jsonl":
        raise ValueError("Unexpected rollout path. Source update skipped.")
    current = revision(path)
    with path.open("rb") as src:
        first = src.readline(2 * 1024 * 1024)
        if not first.endswith(b"\n"):
            raise ValueError("Incomplete session header.")
        record = json.loads(first)
        payload = record.get("payload") if isinstance(record, dict) else None
        if (not isinstance(payload, dict) or record.get("type") != "session_meta"
                or payload.get("id") != session_id or payload.get("source") not in ("exec", "vscode")):
            raise ValueError("Rollout identity or source mismatch.")
        if payload["source"] == "vscode":
            return
        # A complete last line alone does not prove a turn is closed.
        start = src.tell()
        src.seek(max(start, current[2] - 512 * 1024))
        tail = src.read()
        if not tail.endswith(b"\n"):
            raise ValueError("Rollout is still being written.")
        for line in reversed(tail.splitlines()):
            if b'"event_msg"' not in line:
                continue
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("type") != "event_msg":
                continue
            body = event.get("payload")
            kind = body.get("type") if isinstance(body, dict) else None
            if kind in ("task_complete", "turn_aborted", "task_aborted"):
                break
            if kind == "task_started":
                raise ValueError("Rollout has an active turn.")
        else:
            raise ValueError("Could not confirm rollout completion.")
        payload["source"] = "vscode"
        header = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        src.seek(start)
        replace_if_current(path, current, header, remainder=src)
    with path.open("rb") as check:
        if check.readline(len(header)) != header:
            raise ValueError("Could not verify rollout update.")
