"""Codex Desktop integration: live quota query, `agy:` thread naming, and project binding."""

from __future__ import annotations

import hashlib
import json
import math
import ntpath
import os
import posixpath
import re
import queue
from contextlib import closing
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.desktop_compat import promote_rollout, replace_if_current, revision
from server.codex_locator import CodexBinaryNotFoundError, locate_codex_binary
from server.delegation_store import _atomic_write_json, resolve_data_dir
from server.process_control import terminate_process_tree
from server.session_store import default_codex_home

TITLE_PREFIX = "agy: "
_ANTIGRAVITY_QUOTA = {
    "available": False,
    "note": "Check the Antigravity account panel for quota details.",
}


def read_codex_model_catalog(codex_home: Path | str | None = None) -> list[dict[str, Any]]:
    """Return selectable models from the local Codex model cache."""
    home = Path(codex_home).expanduser() if codex_home is not None else default_codex_home()
    try:
        cache = json.loads((home / "models_cache.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return []
    models = cache.get("models") if isinstance(cache, dict) else None
    if not isinstance(models, list):
        return []

    available: list[tuple[int | float, dict[str, Any]]] = []
    for model in models:
        if not isinstance(model, dict) or model.get("visibility") in ("hide", "hidden"):
            continue
        slug = model.get("slug")
        if not isinstance(slug, str) or not slug.strip():
            continue
        levels = model.get("supported_reasoning_levels")
        efforts = []
        if isinstance(levels, list):
            for level in levels:
                effort = level.get("effort") if isinstance(level, dict) else level
                if isinstance(effort, str) and effort:
                    efforts.append(effort)
        priority = model.get("priority")
        if not isinstance(priority, (int, float)) or (isinstance(priority, float) and not math.isfinite(priority)):
            priority = math.inf
        default_effort = model.get("default_reasoning_level")
        available.append((priority, {
            "slug": slug,
            "display_name": str(model.get("display_name") or slug),
            "description": str(model.get("description") or ""),
            "efforts": efforts,
            "default_effort": default_effort if isinstance(default_effort, str) else None,
        }))
    available.sort(key=lambda item: item[0])
    return [model for _, model in available]


def prompt_title(prompt: str) -> str:
    """Extract one short subject locally without making a model request."""
    for line in prompt.splitlines():
        text = re.sub(r"^(?:#+\s*|(?:goal|task|目标|任务)\s*[:：]\s*)", "", line.strip(), flags=re.I)
        text = re.sub(r"^(?:请你|请|麻烦你|麻烦|帮我|帮忙|仔细|详细|一下|先)+", "", text).strip()
        text = re.split(r"[。！？；\n]|[，,](?=并|然后|要求|注意|不要|最后)", text, 1)[0].strip()
        if text:
            return text[:28 if re.search(r"[\u4e00-\u9fff]", text) else 60].rstrip(" ，,、：:")
    return "Codex Task"


def format_agy_title(raw_title: str) -> str:
    cleaned = " ".join((raw_title or "").strip().split())
    if not cleaned:
        cleaned = "Codex Task"
    if cleaned.lower().startswith("agy:"):
        rest = cleaned[4:].strip()
        cleaned = rest or "Codex Task"
    if len(cleaned) > 76:
        cleaned = cleaned[:73].rstrip() + "..."
    return f"{TITLE_PREFIX}{cleaned}"


def _norm_win_path(path: Path | str) -> str:
    return str(Path(path).expanduser().resolve())


def _path_key(path: Path | str) -> str:
    if sys.platform == "win32":
        value = ntpath.normpath(str(path).strip())
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        return ntpath.normcase(value.removeprefix("\\\\?\\"))
    return posixpath.normpath(str(path))


def _format_reset_time(epoch_sec: int | float | None) -> tuple[str | None, str | None]:
    if epoch_sec is None:
        return None, None
    try:
        ts = float(epoch_sec)
        local_dt = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone()
        iso = local_dt.strftime("%Y-%m-%d %H:%M (%z)")
        delta = max(0, int(ts - time.time()))
        if delta < 60:
            rel = f"{delta}s"
        elif delta < 3600:
            rel = f"{delta // 60}m"
        elif delta < 86400:
            h, rem = divmod(delta, 3600)
            rel = f"{h}h {rem // 60}m"
        else:
            d, rem = divmod(delta, 86400)
            rel = f"{d}d {rem // 3600}h"
        return iso, rel
    except (TypeError, ValueError, OSError, OverflowError):
        return None, None


class _AppServerSession:
    """Short-lived `codex app-server --stdio` session supporting multiple sequential RPC calls."""

    def __init__(
        self,
        codex_bin: Path,
        *,
        timeout: float = 10.0,
        codex_home: Path | None = None,
    ) -> None:
        self._codex_bin = codex_bin
        self._timeout = timeout
        self._codex_home = codex_home
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._deadline = 0.0
        self._next_id = 2
        self._eof = False
        self._broken_reason: str | None = None

    @property
    def broken_reason(self) -> str | None:
        return self._broken_reason

    def __enter__(self) -> _AppServerSession:
        self._proc = subprocess.Popen(
            [str(self._codex_bin), "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
            env={**os.environ, "CODEX_HOME": str(self._codex_home)} if self._codex_home is not None else None,
        )
        assert self._proc.stdin is not None and self._proc.stdout is not None
        stdout = self._proc.stdout

        def _read_stdout() -> None:
            try:
                for line in stdout:
                    self._lines.put(line)
            except OSError:
                pass
            finally:
                stdout.close()
                self._lines.put(None)

        # Reading on a worker lets the RPC deadline apply even if the child never returns a line.
        threading.Thread(target=_read_stdout, daemon=True).start()
        self._deadline = time.monotonic() + self._timeout

        try:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "clientInfo": {"name": "codex-review", "version": "0.3.6"},
                        "capabilities": {"experimentalApi": True},
                    },
                }
            )
            init_resp = self._recv_id(1)
            if "error" in init_resp:
                raise RuntimeError(f"app-server initialize failed: {init_resp['error']}")
            self._send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        try:
            if proc.poll() is None:
                try:
                    # Give `codex app-server --stdio` a brief window to exit cleanly on stdin EOF.
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    terminate_process_tree(proc.pid, wait_seconds=1.5)
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        try:
                            proc.wait(timeout=1.0)
                        except subprocess.TimeoutExpired:
                            pass
        except OSError:
            pass

    def _send(self, obj: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            self._broken_reason = f"Codex app-server write failed: {exc}"
            raise RuntimeError(self._broken_reason) from exc

    def _recv_id(self, target_id: int) -> dict[str, Any]:
        if self._broken_reason is not None:
            raise RuntimeError(self._broken_reason)
        if self._eof:
            self._broken_reason = "Codex app-server closed its output before responding."
            raise RuntimeError(self._broken_reason)
        while time.monotonic() < self._deadline:
            try:
                line = self._lines.get(timeout=max(0.0, self._deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                self._eof = True
                self._broken_reason = "Codex app-server closed its output before responding."
                raise RuntimeError(self._broken_reason)
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(msg, dict) and msg.get("id") == target_id:
                return msg
        self._broken_reason = f"Timed out waiting for codex app-server response id={target_id}"
        raise TimeoutError(self._broken_reason)

    def renew_deadline(self) -> None:
        self._deadline = time.monotonic() + self._timeout

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._broken_reason is not None:
            raise RuntimeError(self._broken_reason)
        req_id = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        resp = self._recv_id(req_id)
        if "error" in resp:
            raise RuntimeError(f"app-server {method} failed: {resp['error']}")
        result = resp.get("result")
        return result if isinstance(result, dict) else {"value": result}


def _call_app_server_batch(
    codex_bin: Path,
    calls: list[tuple[str, dict[str, Any]]],
    *,
    timeout: float = 10.0,
    codex_home: Path | None = None,
) -> list[dict[str, Any]]:
    """Execute one or more JSON-RPC requests on a single short-lived `codex app-server --stdio`."""
    with _AppServerSession(codex_bin, timeout=timeout, codex_home=codex_home) as session:
        return [session.call(method, params) for method, params in calls]


def _call_app_server_rpc(
    codex_bin: Path,
    method: str,
    params: dict[str, Any],
    *,
    timeout: float = 8.0,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Execute a single JSON-RPC request against a short-lived `codex app-server --stdio`."""
    return _call_app_server_batch(codex_bin, [(method, params)], timeout=timeout, codex_home=codex_home)[0]


def _format_window(win: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(win, dict):
        return None
    used = win.get("usedPercent")
    if used is None:
        used = win.get("used_percent")
    if not isinstance(used, (int, float)) or isinstance(used, bool):
        return None
    try:
        used = float(used)
    except OverflowError:
        return None
    if not math.isfinite(used):
        return None
    remaining = max(0.0, min(100.0, round(100.0 - used, 1)))
    mins = win.get("windowDurationMins") or win.get("window_minutes")
    resets_at = win.get("resetsAt") or win.get("resets_at")
    reset_local, resets_in = _format_reset_time(resets_at)

    def _as_int(value: Any) -> int | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                return int(value)
            except (ValueError, OverflowError):
                pass
        return None

    return {
        "used_percent": round(used, 1),
        "remaining_percent": remaining,
        "window_minutes": _as_int(mins),
        "resets_at": _as_int(resets_at),
        "resets_at_local": reset_local,
        "resets_in": resets_in,
    }


def _read_rollout_fallback_quota(codex_home: Path) -> dict[str, Any] | None:
    sessions_dir = codex_home / "sessions"
    try:
        files = list(sessions_dir.rglob("rollout-*.jsonl"))
    except OSError:
        return None

    def _mtime(path: Path) -> int:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    files.sort(key=_mtime, reverse=True)
    for fp in files[:3]:
        try:
            with fp.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 262144))
                tail = fh.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(tail):
            if '"token_count"' not in line:
                continue
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                continue
            pl = rec.get("payload") if isinstance(rec, dict) else None
            if isinstance(pl, dict) and pl.get("type") == "token_count" and isinstance(pl.get("rate_limits"), dict):
                rl = pl["rate_limits"]
                primary = _format_window(rl.get("primary"))
                secondary = _format_window(rl.get("secondary"))
                if primary is None and secondary is None:
                    continue
                return {
                    "source": "rollout_cache",
                    "sampled_at": rec.get("timestamp"),
                    "plan_type": rl.get("plan_type"),
                    "primary": primary,
                    "secondary": secondary,
                    "reset_credits_available": None,
                    "buckets": {},
                }
    return None


def read_cached_codex_quota(
    *,
    data_dir: Path | str | None = None,
    max_age_seconds: float = 60.0,
    allow_stale: bool = False,
    scope: str | None = None,
) -> tuple[dict[str, Any], bool] | None:
    """Load available quota from disk and report whether it is fresh."""
    try:
        path = resolve_data_dir(data_dir) / (f"quota/{scope}.json" if scope else "quota_cache.json")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        fetched_at = payload.get("fetched_at")
        if (
            not isinstance(fetched_at, (float, int))
            or isinstance(fetched_at, bool)
            or not math.isfinite(fetched_at)
        ):
            return None
        data = payload.get("data")
        codex = data.get("codex") if isinstance(data, dict) else None
        if not isinstance(codex, dict) or codex.get("available") is not True:
            return None
        # Pre-upgrade live caches have no verified account. Do not reuse them.
        if not scope and codex.get("source") == "app_server" and codex.get("plan_type"):
            return None
        is_fresh = (time.time() - fetched_at) <= max_age_seconds
    except (OSError, ValueError, OverflowError, RecursionError):
        return None
    return (data, is_fresh) if is_fresh or allow_stale else None


def write_cached_codex_quota(data: dict[str, Any], *, data_dir: Path | str | None = None, scope: str | None = None) -> None:
    """Persist available quota without making disk writes a requirement for live queries."""
    codex = data.get("codex")
    if not isinstance(codex, dict) or codex.get("available") is not True:
        return
    try:
        path = resolve_data_dir(data_dir) / (f"quota/{scope}.json" if scope else "quota_cache.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(path, {"fetched_at": time.time(), "data": data})
    except OSError:
        pass


def read_rollout_fallback_quota_status(codex_home: Path | str | None = None) -> dict[str, Any] | None:
    """Read quota from recent rollout tails without starting the app-server."""
    home = Path(codex_home).expanduser() if codex_home is not None else default_codex_home()
    fallback = _read_rollout_fallback_quota(home)
    if fallback is None:
        return None
    return {
        "codex": {"available": True, **fallback},
        "antigravity": dict(_ANTIGRAVITY_QUOTA),
    }


def _quota_scope(profile: dict) -> str | None:
    account = profile.get("account") or {}
    if not isinstance(account, dict):
        raise _InvalidQuota("Invalid Codex account response.")
    if not profile.get("userId") or not account.get("planType"):
        return None
    parts = [profile["userId"], account["planType"], account.get("workspaceName")]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


class QuotaConnection:
    """Reuse one stdio connection during active polling, releasing it between idle polls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session: _AppServerSession | None = None
        self.scope: str | None = None
        self._timer: threading.Timer | None = None

    def _close_locked(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._session:
            self._session.close()
            self._session = None

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _schedule_expiry(self) -> None:
        self._timer = threading.Timer(45, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self) -> None:
        with self._lock:
            if self._timer is threading.current_thread():
                self._close_locked()

    def read(self, binary: Path, home: Path | None, *, cache_dir=None, max_age=0) -> dict[str, Any]:
        with self._lock:
            if self._timer:
                self._timer.cancel()
            previous, self.scope = self.scope, None
            try:
                for attempt in range(2):
                    if self._session is None:
                        self._session = _AppServerSession(binary, timeout=8.0, codex_home=home).__enter__()
                    else:
                        self._session.renew_deadline()
                    plan = None
                    if cache_dir is not None:
                        profile = self._session.call("account/read", {"refreshToken": False})
                        self.scope = _quota_scope(profile)
                        plan = (profile.get("account") or {}).get("planType")
                        if not attempt and previous and previous != self.scope:
                            self.scope = None
                            self._close_locked()
                            continue
                        if self.scope and max_age and not attempt:
                            cached = read_cached_codex_quota(data_dir=cache_dir, max_age_seconds=max_age, scope=self.scope)
                            if cached:
                                sample = cached[0]["codex"]
                                if sample.get("plan_type") == plan and (sample.get("primary") or sample.get("secondary")):
                                    self._schedule_expiry()
                                    return {"cached": cached[0]}
                    result = self._session.call("account/rateLimits/read", {})
                    try:
                        _active_limits(result, plan)
                    except _InvalidQuota:
                        # A subscription change can straddle the two calls. Never cache
                        # the mismatched response or let it drive automatic routing.
                        self.scope = None
                        if attempt:
                            raise
                        self._close_locked()
                        continue
                    self._schedule_expiry()
                    return result
                raise _InvalidQuota("Unable to verify quota.")
            except Exception:
                self._close_locked()
                raise


class _InvalidQuota(RuntimeError):
    pass


def _active_limits(raw: dict, plan: str | None = None) -> dict:
    """Use the main Codex bucket only, never substitute a model-specific bucket."""
    main = raw.get("rateLimits")
    main = main if isinstance(main, dict) else {}
    by_id = raw.get("rateLimitsByLimitId")
    bucket = by_id.get("codex") if isinstance(by_id, dict) else None
    selected = main
    if not any(_format_window(main.get(k)) for k in ("primary", "secondary")):
        if not isinstance(bucket, dict) or not any(_format_window(bucket.get(k)) for k in ("primary", "secondary")):
            raise _InvalidQuota("No usable Codex quota window. Refresh to retry.")
        selected = {**bucket, "planType": bucket.get("planType") or main.get("planType")}
    if (plan and selected.get("planType") != plan) or (
        main.get("planType") and selected.get("planType") != main["planType"]
    ):
        raise _InvalidQuota("Codex subscription changed while reading quota. Refresh to retry.")
    return selected


def query_codex_quota(
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | str | None = None,
    data_dir: Path | str | None = None,
    connection: QuotaConnection | None = None,
    use_cache: bool = False,
    max_age_seconds: float = 60.0,
) -> dict[str, Any]:
    """Query live Codex rate limits with an optional disk cache and rollout fallback."""
    reader = None
    if connection is None and use_cache and data_dir is not None:
        cached = read_cached_codex_quota(data_dir=data_dir, max_age_seconds=max_age_seconds)
        if cached is not None and (codex_home is not None or not cached[0]["codex"].get("source")):
            return cached[0]

    default_home = default_codex_home()
    home = Path(codex_home).expanduser() if codex_home is not None else default_home

    try:
        binary = locate_codex_binary(codex_bin)
        rpc_home = home if home != default_home else None
        scoped = connection is not None or (data_dir is not None and home == default_home)
        if scoped:
            reader = connection or QuotaConnection()
            try:
                raw = reader.read(binary, rpc_home, cache_dir=data_dir, max_age=max_age_seconds if use_cache else 0)
                if "cached" in raw:
                    cached_data = raw["cached"]
                    if connection:
                        cached_data["codex"]["source"] = "recent_cache"
                    return cached_data
            finally:
                if not connection:
                    reader.close()
        else:
            raw = _call_app_server_rpc(binary, "account/rateLimits/read", {}, timeout=8.0, codex_home=rpc_home)
        rl = _active_limits(raw)
        buckets: dict[str, Any] = {}
        by_id = raw.get("rateLimitsByLimitId")
        if isinstance(by_id, dict):
            for bid, bval in by_id.items():
                if isinstance(bval, dict):
                    buckets[bid] = {
                        "limit_name": bval.get("limitName"),
                        "primary": _format_window(bval.get("primary")),
                        "secondary": _format_window(bval.get("secondary")),
                    }
        reset_credits = raw.get("rateLimitResetCredits")
        available_resets = (
            int(reset_credits.get("availableCount"))
            if isinstance(reset_credits, dict) and isinstance(reset_credits.get("availableCount"), int)
            else None
        )
        data = {
            "codex": {
                "available": True,
                "source": "app_server",
                "sampled_at": datetime.now(timezone.utc).isoformat(),
                "plan_type": rl.get("planType"),
                "primary": _format_window(rl.get("primary")),
                "secondary": _format_window(rl.get("secondary")),
                "reset_credits_available": available_resets,
                "buckets": buckets,
            },
            "antigravity": dict(_ANTIGRAVITY_QUOTA),
        }
    except _InvalidQuota as exc:
        return {"codex": {"available": False, "error": str(exc), "clear_previous": True},
                "antigravity": dict(_ANTIGRAVITY_QUOTA)}
    except (CodexBinaryNotFoundError, OSError, TimeoutError, RuntimeError) as exc:
        err_msg = str(exc)
    else:
        if data_dir is not None and (not scoped or (reader and reader.scope)):
            write_cached_codex_quota(data, data_dir=data_dir, scope=reader.scope if reader else None)
        return data

    if data_dir is not None and home == default_home:
        # Historical rollouts cannot prove account ownership.
        scope = reader.scope if reader else None
        prior = read_cached_codex_quota(data_dir=data_dir, scope=scope, allow_stale=True) if scope else None
        if prior:
            old = prior[0]
            old["codex"].update(source="account_cache", warning=err_msg)
            return old
        return {"codex": {"available": False, "error": err_msg, "clear_previous": True},
                "antigravity": dict(_ANTIGRAVITY_QUOTA)}
    fallback = read_rollout_fallback_quota_status(home)
    if fallback is not None:
        fallback["codex"]["warning"] = err_msg
        return fallback

    return {
        "codex": {"available": False, "error": err_msg or "Unable to query Codex quota."},
        "antigravity": dict(_ANTIGRAVITY_QUOTA),
    }


def _upsert_session_index_title(codex_home: Path, session_id: str, title: str) -> None:
    index_path = codex_home / "session_index.jsonl"
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    entry = json.dumps({"id": session_id, "thread_name": title, "updated_at": now_iso}, ensure_ascii=False)
    with index_path.open("a", encoding="utf-8") as fh:
        fh.write(entry + "\n")


def set_codex_thread_name(
    session_id: str,
    raw_title: str,
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | None = None,
    use_rpc: bool = True,
    sync_sqlite: bool = True,
    rpc_call: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Set the Codex thread display name to `agy: <title>` via official `thread/name/set`."""
    home = codex_home or default_codex_home()
    title = format_agy_title(raw_title)
    rpc_ok = False
    rpc_error: str | None = None

    if use_rpc:
        try:
            if rpc_call is not None:
                rpc_call("thread/name/set", {"threadId": session_id, "name": title})
            else:
                binary = locate_codex_binary(codex_bin)
                _call_app_server_rpc(
                    binary,
                    "thread/name/set",
                    {"threadId": session_id, "name": title},
                    timeout=8.0,
                    codex_home=home if codex_home is not None else None,
                )
            rpc_ok = True
        except (CodexBinaryNotFoundError, OSError, TimeoutError, RuntimeError) as exc:
            rpc_error = str(exc)

    local_ok = False
    if not rpc_ok and sync_sqlite:
        db_path = home / "state_5.sqlite"
        try:
            with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=rw", uri=True, timeout=3.0)) as db:
                db.execute("UPDATE threads SET name = ? WHERE id = ? AND (name IS NULL OR name != ?)",
                           (title, session_id, title))
                if db.execute("SELECT name FROM threads WHERE id=?", (session_id,)).fetchone() != (title,):
                    raise ValueError("Could not verify thread title.")
                db.commit()
            _upsert_session_index_title(home, session_id, title)
            local_ok = True
        except (sqlite3.Error, ValueError, OSError) as exc:
            rpc_error = f"Title sync incomplete: {exc}"

    return {
        "title": title,
        "via_rpc": rpc_ok,
        "synced": local_ok or rpc_ok,
        "warning": rpc_error,
    }


def _is_codex_desktop_running() -> bool:
    if sys.platform in ("darwin", "linux"):
        try:
            proc = subprocess.run(
                ["pgrep", "-x", "Codex|codex-desktop"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    if sys.platform != "win32":
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Codex.exe", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "codex.exe" in proc.stdout.lower()
    except (OSError, subprocess.TimeoutExpired):
        return False


def _ensure_sqlite_project(
    db_path: Path,
    norm_path: str,
    project_name: str,
    session_id: str | None,
    *,
    allow_create: bool,
    preferred_id: str | None = None,
    promote_source: bool = True,
    source_only: bool = False,
) -> tuple[str | None, bool, str | None]:
    """Find or create a project in `state_5.sqlite`. Returns `(project_id, created, warning)`."""
    if not db_path.is_file():
        return None, False, None

    norm_key = _path_key(norm_path)
    conn = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=3.0)
        cur = conn.cursor()
        proj_cols = {r[1] for r in cur.execute('PRAGMA table_info("projects")')}
        root_cols = {r[1] for r in cur.execute('PRAGMA table_info("project_roots")')}
        if not {"id", "name", "position", "created_at_ms", "updated_at_ms"}.issubset(proj_cols):
            return None, False, "state_5.sqlite projects schema mismatch; skipped SQLite sync."
        if not {"project_id", "position", "path"}.issubset(root_cols):
            return None, False, "state_5.sqlite project_roots schema mismatch; skipped SQLite sync."

        conn.execute("BEGIN IMMEDIATE")
        matches = {str(pid) for pid, path in cur.execute("SELECT project_id, path FROM project_roots")
                   if isinstance(path, str) and _path_key(path) == norm_key}
        if len(matches) > 1 or (matches and preferred_id and preferred_id not in matches):
            return None, False, "Multiple projects or conflicting project IDs. Select a project manually."
        matched_pid = next(iter(matches), None)
        if session_id:
            row = cur.execute("SELECT project_id FROM threads WHERE id=?", (session_id,)).fetchone()
            if row is None:
                return None, False, "Thread not found. Project binding skipped."
            if (row[0] and row[0] != matched_pid) or (source_only and row[0] != matched_pid):
                return None, False, "Conflicting project assignment. No local changes made."

        created = False
        if matched_pid is None and allow_create:
            matched_pid = preferred_id or str(uuid.uuid4())
            now_ms = int(time.time() * 1000)
            # Match Codex Desktop ordering: newest project sits at position 0 (top of sidebar).
            cur.execute("UPDATE projects SET position = position + 1")
            if "metadata" in proj_cols:
                cur.execute(
                    "INSERT INTO projects (id, name, metadata, position, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, ?)",
                    (matched_pid, project_name, "{}", 0, now_ms, now_ms),
                )
            else:
                cur.execute(
                    "INSERT INTO projects (id, name, position, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?)",
                    (matched_pid, project_name, 0, now_ms, now_ms),
                )
            cur.execute(
                "INSERT INTO project_roots (project_id, position, path) VALUES (?, ?, ?)",
                (matched_pid, 0, norm_path),
            )
            created = True

        if matched_pid and session_id:
            thread_cols = {r[1] for r in cur.execute('PRAGMA table_info("threads")')}
            if not source_only and {"id", "project_id"}.issubset(thread_cols):
                cur.execute(
                    "UPDATE threads SET project_id = ? WHERE id = ?",
                    (matched_pid, session_id),
                )
                actual = cur.execute("SELECT project_id FROM threads WHERE id=?", (session_id,)).fetchone()
                if actual != (matched_pid,):
                    return None, False, "Project binding could not be verified."
        conn.commit()
        # Project binding and optional source promotion have separate outcomes.
        # Do not touch the rollout before the project transaction is committed.
        if promote_source and matched_pid and session_id and "source" in thread_cols:
            try:
                row = cur.execute(
                    "SELECT rollout_path FROM threads WHERE id=? AND source='exec' AND project_id=?",
                    (session_id, matched_pid),
                ).fetchone()
                if row:
                    if not isinstance(row[0], str) or not row[0]:
                        raise ValueError("No rollout path for source promotion.")
                    promote_rollout(db_path.parent, session_id, row[0])
                    cur.execute(
                        "UPDATE threads SET source='vscode' WHERE id=? AND project_id=? AND source='exec' AND rollout_path=?",
                        (session_id, matched_pid, row[0]),
                    )
                    if cur.execute("SELECT source FROM threads WHERE id=? AND project_id=?",
                                   (session_id, matched_pid)).fetchone() != ("vscode",):
                        raise ValueError("Could not verify source promotion.")
                    conn.commit()
            except (sqlite3.Error, OSError, ValueError, RecursionError, RuntimeError) as exc:
                return matched_pid, created, f"Source sync incomplete: {exc}"
        return matched_pid, created, None
    except sqlite3.Error as exc:
        return None, False, f"SQLite project sync degraded: {exc}"
    finally:
        if conn is not None:
            conn.close()


def _legacy_project_id(projects: dict, key: str) -> str | None:
    """Return an empty sentinel for ambiguous roots, None for no match."""
    ids = {str(entry.get("id") or pid) for pid, entry in projects.items()
           if isinstance(entry, dict) and isinstance(entry.get("rootPaths"), list)
           and any(isinstance(r, str) and _path_key(r) == key for r in entry["rootPaths"])}
    return "" if len(ids) > 1 else next(iter(ids), None)


def _check_legacy_roots(home: Path, norm_path: str, session_id: str | None) -> str | None:
    """Verify each legacy assignment before changing the canonical project."""
    path = home / ".codex-global-state.json"
    db_path = home / ".codex-global-state.sqlite"
    stores = []
    try:
        if path.is_file():
            stores.append(json.loads(path.read_text(encoding="utf-8")))
        if db_path.is_file():
            with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
                rows = db.execute("SELECT key, value FROM settings WHERE scope='global' "
                                  "AND key IN ('local-projects','thread-project-assignments')")
                stores.append({key: json.loads(value) for key, value in rows})
        for data in stores:
            if not isinstance(data, dict) or not isinstance(data.get("local-projects", {}), dict):
                return "Unexpected local-projects schema. Project binding skipped."
            pid = _legacy_project_id(data.get("local-projects", {}), _path_key(norm_path))
            if pid == "":
                return "Multiple projects match this folder. Select a project manually."
            assignments = data.get("thread-project-assignments", {})
            if not isinstance(assignments, dict):
                return "Unexpected thread assignments schema. Update skipped."
            if session_id in assignments and (not pid or assignments[session_id] != {"projectKind": "local", "projectId": pid}):
                return "Conflicting project assignment. No local changes made."
    except (OSError, ValueError, TypeError, sqlite3.Error, RecursionError) as exc:
        return f"Could not verify legacy project roots: {exc}"
    return None


def _ensure_global_state_sqlite_project(
    gs_db_path: Path,
    codex_home: Path,
    norm_path: str,
    project_name: str,
    session_id: str | None,
    *,
    allow_create: bool,
    app_server_pid: str | None = None,
) -> tuple[str | None, bool, str | None]:
    """Sync project & thread assignment into Codex Desktop's `.codex-global-state.sqlite`."""
    if not gs_db_path.is_file():
        return None, False, None

    norm_key = _path_key(norm_path)
    conn = None
    try:
        conn = sqlite3.connect(str(gs_db_path), timeout=3.0)
        version = conn.execute("PRAGMA data_version").fetchone()
        cur = conn.cursor()
        cols = {r[1] for r in cur.execute('PRAGMA table_info("settings")')}
        if not {"scope", "key", "value"}.issubset(cols):
            conn.close()
            return None, False, ".codex-global-state.sqlite settings schema mismatch; skipped."

        def _get_json(key: str, default: Any) -> Any:
            row = cur.execute(
                "SELECT value FROM settings WHERE scope = 'global' AND key = ?",
                (key,),
            ).fetchone()
            if not row:
                return default
            value = json.loads(row[0])
            if not isinstance(value, type(default)):
                raise ValueError(f"Unexpected {key} schema.")
            return value

        def _set_json(key: str, val: Any) -> None:
            encoded = json.dumps(val, ensure_ascii=False, separators=(",", ":"))
            cur.execute(
                "INSERT INTO settings (scope, key, value) VALUES ('global', ?, ?) "
                "ON CONFLICT(scope, key) DO UPDATE SET value = excluded.value",
                (key, encoded),
            )
            if _get_json(key, type(val)()) != val:
                raise ValueError(f"Could not verify {key} update.")

        local_projects = _get_json("local-projects", {})
        if not isinstance(local_projects, dict):
            conn.close()
            return None, False, "Unexpected local-projects schema in .codex-global-state.sqlite."

        matched_legacy_pid = _legacy_project_id(local_projects, norm_key)
        if matched_legacy_pid == "":
            conn.close()
            return None, False, "Multiple projects match this folder. Select a project manually."

        changed = False
        created = False
        if matched_legacy_pid is None and allow_create:
            matched_legacy_pid = app_server_pid or str(uuid.uuid4())
            now_ms = int(time.time() * 1000)
            local_projects[matched_legacy_pid] = {
                "id": matched_legacy_pid,
                "name": project_name,
                "rootPaths": [norm_path],
                "createdAt": now_ms,
                "updatedAt": now_ms,
            }
            changed = True
            created = True

        project_order = _get_json("project-order", [])
        if matched_legacy_pid and isinstance(project_order, list) and matched_legacy_pid not in project_order:
            project_order.insert(0, matched_legacy_pid)
            changed = True

        # Keep legacy-id -> app-server-id mapping aligned so Codex Desktop resolves the folder picker entry.
        id_map_by_host = _get_json("app-server-project-id-by-legacy-project-id-by-host", {})
        if matched_legacy_pid and app_server_pid and isinstance(id_map_by_host, dict):
            host_key = next(
                (k for k in id_map_by_host if k.lower().startswith("local:")
                 and _path_key(k[6:]) == _path_key(codex_home)),
                f"local:{_norm_win_path(codex_home)}",
            )
            host_map = id_map_by_host.get(host_key)
            if host_key in id_map_by_host and not isinstance(host_map, dict):
                return None, False, "Unexpected host mapping. Update skipped."
            if host_map is None:
                host_map = {}
                id_map_by_host[host_key] = host_map
            if matched_legacy_pid in host_map and host_map[matched_legacy_pid] != app_server_pid:
                return None, False, "Conflicting host mapping. Update skipped."
            if host_map.get(matched_legacy_pid) != app_server_pid:
                host_map[matched_legacy_pid] = app_server_pid
                changed = True

        assignments = _get_json("thread-project-assignments", {})
        membership_hosts = _get_json("thread-project-membership-host-ids", {})
        projectless = _get_json("projectless-thread-ids", [])
        if matched_legacy_pid and session_id:
            if isinstance(assignments, dict):
                desired = {"projectKind": "local", "projectId": matched_legacy_pid}
                if session_id in assignments and assignments[session_id] != desired:
                    return None, False, "Conflicting SQLite project assignment. Update skipped."
                if assignments.get(session_id) != desired:
                    assignments[session_id] = desired
                    changed = True
            if isinstance(membership_hosts, dict) and membership_hosts.get(session_id) != "local":
                membership_hosts[session_id] = "local"
                changed = True
            if isinstance(projectless, list) and session_id in projectless:
                projectless.remove(session_id)
                changed = True

        if changed:
            backup_path = gs_db_path.with_name(gs_db_path.name + ".agy-orbit.bak")
            if backup_path.is_symlink():
                return None, False, "Unexpected SQLite backup target. Update skipped."
            with closing(sqlite3.connect(str(backup_path))) as bconn:
                conn.backup(bconn)

            cur.execute("BEGIN IMMEDIATE")
            if conn.execute("PRAGMA data_version").fetchone() != version:
                return None, False, "Desktop settings changed during synchronization. Please retry."
            _set_json("local-projects", local_projects)
            if isinstance(project_order, list):
                _set_json("project-order", project_order)
            if isinstance(id_map_by_host, dict) and id_map_by_host:
                _set_json("app-server-project-id-by-legacy-project-id-by-host", id_map_by_host)
            if isinstance(assignments, dict):
                _set_json("thread-project-assignments", assignments)
            if isinstance(membership_hosts, dict) and membership_hosts:
                _set_json("thread-project-membership-host-ids", membership_hosts)
            if isinstance(projectless, list):
                _set_json("projectless-thread-ids", projectless)
            conn.commit()

        return matched_legacy_pid, created, None
    except (sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
        return None, False, f".codex-global-state.sqlite sync degraded: {exc}"
    finally:
        if conn is not None:
            conn.close()


def _ensure_global_state_project(
    gs_path: Path,
    norm_path: str,
    project_name: str,
    session_id: str | None,
    *,
    allow_create: bool,
    preferred_id: str | None = None,
) -> tuple[str | None, bool, str | None]:
    """Find or create a project in `.codex-global-state.json` with backup & schema validation."""
    if not gs_path.is_file():
        return None, False, None

    try:
        expected = revision(gs_path)
        raw_text = gs_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        return None, False, f"Could not read .codex-global-state.json: {exc}"

    if not isinstance(data, dict):
        return None, False, "Unexpected .codex-global-state.json root type."

    for key, kind in (("local-projects", dict), ("project-order", list),
                      ("thread-project-assignments", dict), ("projectless-thread-ids", list)):
        if key in data and not isinstance(data[key], kind):
            return None, False, f"Unexpected {key} schema in .codex-global-state.json."
    local_projects = data.get("local-projects")
    if local_projects is None:
        local_projects = {}
        data["local-projects"] = local_projects
    if not isinstance(local_projects, dict):
        return None, False, "Unexpected local-projects schema in .codex-global-state.json."

    norm_key = _path_key(norm_path)
    matched_pid = _legacy_project_id(local_projects, norm_key)
    if matched_pid == "":
        return None, False, "Multiple projects match this folder. Select a project manually."

    changed = False
    created = False
    if matched_pid is None and allow_create:
        matched_pid = preferred_id or str(uuid.uuid4())
        now_ms = int(time.time() * 1000)
        local_projects[matched_pid] = {
            "id": matched_pid,
            "name": project_name,
            "rootPaths": [norm_path],
            "createdAt": now_ms,
            "updatedAt": now_ms,
        }
        order = data.get("project-order")
        if isinstance(order, list) and matched_pid not in order:
            order.insert(0, matched_pid)
        changed = True
        created = True

    if matched_pid and session_id:
        assignments = data.get("thread-project-assignments")
        if assignments is None:
            assignments = {}
            data["thread-project-assignments"] = assignments
        if isinstance(assignments, dict):
            desired = {"projectKind": "local", "projectId": matched_pid}
            if session_id in assignments and assignments[session_id] != desired:
                return None, False, "Conflicting JSON project assignment. Update skipped."
            if assignments.get(session_id) != desired:
                assignments[session_id] = desired
                changed = True
        projectless = data.get("projectless-thread-ids")
        if isinstance(projectless, list) and session_id in projectless:
            projectless.remove(session_id)
            changed = True

    if changed:
        try:
            data_bytes = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            replace_if_current(gs_path, expected, data_bytes, backup=True)
            if gs_path.read_bytes() != data_bytes:
                return None, False, "Could not verify .codex-global-state.json update."
        except OSError as exc:
            return None, False, f"Failed to write .codex-global-state.json: {exc}"

    return matched_pid, created, None


def _ensure_project_via_rpc(
    codex_bin: Path,
    norm_path: str,
    project_name: str,
    session_id: str | None,
    *,
    allow_create: bool,
    rpc_call: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[str | None, bool, bool, str | None]:
    """Use official `codex app-server` project RPCs (`project/list`, `project/create`, `thread/metadata/update`).

    Returns `(project_id, created, bound, warning)`.
    """
    norm_key = _path_key(norm_path)
    invoke = rpc_call or (lambda method, params: _call_app_server_rpc(codex_bin, method, params, timeout=8.0))
    try:
        ids: set[str] = set()
        cursor = None
        seen = set()
        while True:
            listed = invoke("project/list", {"cursor": cursor} if cursor else {})
            projects = listed.get("data", listed.get("projects"))
            if not isinstance(projects, list):
                raise RuntimeError("Unexpected project/list response")
            for entry in projects:
                if not isinstance(entry, dict) or not entry.get("id"):
                    continue
                for root in entry.get("roots") or []:
                    path = root.get("path") if isinstance(root, dict) else root
                    if isinstance(path, str) and _path_key(path) == norm_key:
                        ids.add(entry["id"])
            cursor = listed.get("nextCursor")
            if not cursor:
                break
            if cursor in seen:
                raise RuntimeError("Repeated project cursor")
            seen.add(cursor)
        if len(ids) > 1:
            return None, False, False, "Multiple projects match this folder. Select a project manually."
        matched_pid = next(iter(ids), None)

        created = False
        if not matched_pid and allow_create:
            idem = f"agy-orbit:{norm_key}"
            created_res = invoke(
                "project/create",
                {
                    "idempotencyKey": idem,
                    "name": project_name,
                    "roots": [{"path": norm_path}],
                },
            )
            proj_obj = created_res.get("project") if isinstance(created_res.get("project"), dict) else created_res
            pid_val = proj_obj.get("id") if isinstance(proj_obj, dict) else None
            if isinstance(pid_val, str) and pid_val:
                matched_pid = pid_val
                created = True

        bound = False
        bind_warn: str | None = None
        if matched_pid and session_id:
            try:
                invoke("thread/metadata/update", {"threadId": session_id, "projectId": matched_pid})
                current = invoke("thread/read", {"threadId": session_id, "includeTurns": False}).get("thread")
                bound = (isinstance(current, dict) and current.get("id") == session_id
                         and current.get("projectId") == matched_pid)
                if not bound:
                    bind_warn = "Project binding could not be verified."
                elif current.get("source") == "exec":
                    bind_warn = "CLI conversation may be hidden from the interactive thread list."
            except (OSError, TimeoutError, RuntimeError) as exc:
                bound = False
                bind_warn = f"thread/metadata/update degraded: {exc}"

        return matched_pid, created, bound, bind_warn
    except (OSError, TimeoutError, RuntimeError) as exc:
        return None, False, False, f"app-server project RPC degraded: {exc}"


def ensure_codex_project_and_bind(
    workspace_dir: Path | str,
    session_id: str | None = None,
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | None = None,
    allow_create: bool = True,
    use_rpc: bool | None = None,
    promote_source: bool = True,
    sync_sqlite: bool = True,
    thread_title: str | None = None,
) -> dict[str, Any]:
    """Ensure `workspace_dir` exists as a Codex Desktop project and bind `session_id` to it.

    Batches official `codex app-server` RPCs (`thread/name/set`, `project/list`, `project/create`,
    `thread/metadata/update`) inside a single short-lived app-server session.
    Direct SQLite / `.codex-global-state.*` / rollout header writes only run when `sync_sqlite=True`.
    """
    home = codex_home or default_codex_home()
    norm_path = _norm_win_path(workspace_dir)
    project_name = Path(norm_path).name or norm_path
    warnings: list[str] = []

    # Only invoke live `codex app-server` RPCs when targeting the real Codex home (not isolated test tmpdirs).
    should_use_rpc = (codex_home is None) if use_rpc is None else bool(use_rpc)
    rpc_pid: str | None = None
    rpc_created = False
    rpc_bound = False
    title_sync: dict[str, Any] | None = None
    if should_use_rpc:
        try:
            binary = locate_codex_binary(codex_bin)
            session_codex_home = home if codex_home is not None else None
            with _AppServerSession(binary, timeout=15.0, codex_home=session_codex_home) as session:
                if thread_title and session_id:
                    title_sync = set_codex_thread_name(
                        session_id,
                        thread_title,
                        codex_bin=binary,
                        codex_home=home,
                        use_rpc=True,
                        sync_sqlite=sync_sqlite,
                        rpc_call=session.call,
                    )
                if session.broken_reason is None:
                    rpc_pid, rpc_created, rpc_bound, rpc_warn = _ensure_project_via_rpc(
                        binary,
                        norm_path,
                        project_name,
                        session_id,
                        allow_create=allow_create,
                        rpc_call=session.call,
                    )
                    if rpc_warn:
                        warnings.append(rpc_warn)
                if session.broken_reason is not None and not warnings:
                    warnings.append(f"app-server session degraded: {session.broken_reason}")
        except CodexBinaryNotFoundError as exc:
            warnings.append(str(exc))
            if thread_title and session_id and title_sync is None:
                title_sync = set_codex_thread_name(
                    session_id,
                    thread_title,
                    codex_home=home,
                    use_rpc=False,
                    sync_sqlite=sync_sqlite,
                )
        except (OSError, TimeoutError, RuntimeError) as exc:
            warnings.append(f"app-server session degraded: {exc}")
            if thread_title and session_id and title_sync is None:
                title_sync = set_codex_thread_name(
                    session_id,
                    thread_title,
                    codex_home=home,
                    use_rpc=False,
                    sync_sqlite=sync_sqlite,
                )
    elif thread_title and session_id:
        title_sync = set_codex_thread_name(
            session_id,
            thread_title,
            codex_home=home,
            use_rpc=False,
            sync_sqlite=sync_sqlite,
        )

    sq_pid: str | None = None
    sq_created = False
    sq_warn: str | None = None
    gs_db_pid: str | None = None
    gs_db_created = False
    gs_db_warn: str | None = None
    gs_pid: str | None = None
    gs_created = False
    gs_warn: str | None = None
    desktop_running = _is_codex_desktop_running()

    # A verified binding needs no legacy project writes. Only hidden CLI sessions
    # may need source promotion in compatibility mode, after the writer exits.
    compatibility = sync_sqlite
    hidden = any(w.startswith("CLI conversation") for w in warnings)
    ambiguous = any(w.startswith("Multiple projects") for w in warnings)
    sync_sqlite = compatibility and not ambiguous and not rpc_bound
    promote_only = compatibility and rpc_bound and hidden and promote_source
    if promote_only:
        _, _, sq_warn = _ensure_sqlite_project(
            home / "state_5.sqlite", norm_path, project_name, session_id,
            allow_create=False, preferred_id=rpc_pid, promote_source=True, source_only=True,
        )
        if sq_warn:
            warnings.append(sq_warn)
        else:
            try:
                with sqlite3.connect((home / "state_5.sqlite").resolve().as_uri() + "?mode=ro", uri=True) as db:
                    row = db.execute("SELECT source FROM threads WHERE id=?", (session_id,)).fetchone()
                db.close()
                if row == ("vscode",):
                    hidden = False
                    warnings = [w for w in warnings if not w.startswith("CLI conversation")]
            except sqlite3.Error:
                pass
    if sync_sqlite:
        issue = _check_legacy_roots(home, norm_path, session_id)
        if issue:
            warnings.append(issue)
            sync_sqlite = False
    if sync_sqlite:
        sq_pid, sq_created, sq_warn = _ensure_sqlite_project(
            home / "state_5.sqlite",
            norm_path,
            project_name,
            session_id,
            allow_create=allow_create,
            preferred_id=rpc_pid,
            promote_source=promote_source,
        )
        if not sq_warn and not sq_pid and session_id:
            sq_warn = "No verified local project for this thread. Project binding skipped."
        if sq_warn:
            warnings.append(sq_warn)

        canonical_pid = rpc_pid or sq_pid
    else:
        canonical_pid = rpc_pid

    if sync_sqlite and (sq_pid or (not session_id and not sq_warn)):

        gs_db_pid, gs_db_created, gs_db_warn = _ensure_global_state_sqlite_project(
            home / ".codex-global-state.sqlite",
            home,
            norm_path,
            project_name,
            session_id,
            allow_create=allow_create,
            app_server_pid=canonical_pid,
        )
        if gs_db_warn:
            warnings.append(gs_db_warn)

        gs_pid, gs_created, gs_warn = _ensure_global_state_project(
            home / ".codex-global-state.json",
            norm_path,
            project_name,
            session_id,
            allow_create=allow_create,
            preferred_id=gs_db_pid or canonical_pid,
        )
        if gs_warn:
            warnings.append(gs_warn)

    project_id = canonical_pid or gs_db_pid or gs_pid
    created = rpc_created or sq_created or gs_db_created or gs_created
    local_bound = bool(sq_pid and session_id)
    verified = bool((rpc_bound or local_bound) if session_id else project_id)
    if title_sync and title_sync.get("warning"):
        warnings.append(title_sync["warning"])
    elif title_sync and not title_sync.get("synced"):
        warnings.append("Thread title was not synchronized.")
    if not verified and not warnings:
        warnings.append("Could not verify a project binding.")
    sqlite_synced = bool((sync_sqlite and sq_pid or promote_only and not hidden)
                         and not any((sq_warn, gs_db_warn, gs_warn)))
    status = "failed" if not verified else ("partial" if warnings else "ok")

    result: dict[str, Any] = {
        "workspace_dir": norm_path,
        "project_name": project_name,
        "project_id": project_id,
        "created": created,
        "bound": bool((rpc_bound or (sync_sqlite and local_bound)) and session_id),
        "via_rpc": bool(rpc_pid),
        "rpc_verified": rpc_bound,
        "sync_mode": "compatibility" if compatibility else "standard",
        "sqlite_synced": sqlite_synced,
        "sync_status": status,
        "codex_desktop_running": desktop_running,
    }
    if title_sync is not None:
        result["title_sync"] = title_sync
    if warnings:
        result["warnings"] = warnings
    if created and desktop_running:
        result["note"] = "Codex Desktop is currently open; restart Codex Desktop if the new project does not appear immediately."
    return result


_THREAD_LIFECYCLE_METHODS: dict[str, str] = {
    "archive": "thread/archive",
    "unarchive": "thread/unarchive",
    "delete": "thread/delete",
}


def batch_codex_thread_action(
    session_ids: list[str],
    action: str,
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | None = None,
    timeout: float = 20.0,
) -> dict[str, dict[str, Any]]:
    """Run thread/archive, thread/unarchive, or thread/delete for one or more threads in one app-server session."""
    method = _THREAD_LIFECYCLE_METHODS.get(action)
    if method is None:
        raise ValueError(f"Unsupported thread action: {action!r}")

    ordered_ids = [sid.strip() for sid in session_ids if isinstance(sid, str) and sid.strip()]
    if not ordered_ids:
        return {}

    try:
        binary = locate_codex_binary(codex_bin)
    except CodexBinaryNotFoundError as exc:
        return {
            sid: {"ok": False, "via_rpc": False, "error": str(exc)}
            for sid in ordered_ids
        }

    results: dict[str, dict[str, Any]] = {}
    session_codex_home = codex_home if codex_home is not None else None
    try:
        with _AppServerSession(binary, timeout=timeout, codex_home=session_codex_home) as session:
            for sid in ordered_ids:
                if session.broken_reason is not None:
                    results[sid] = {
                        "ok": False,
                        "via_rpc": False,
                        "error": f"app-server session degraded: {session.broken_reason}",
                    }
                    continue
                try:
                    session.call(method, {"threadId": sid})
                    results[sid] = {"ok": True, "via_rpc": True, "error": None}
                except (OSError, TimeoutError, RuntimeError) as exc:
                    results[sid] = {"ok": False, "via_rpc": False, "error": str(exc)}
    except (OSError, TimeoutError, RuntimeError) as exc:
        for sid in ordered_ids:
            results.setdefault(sid, {"ok": False, "via_rpc": False, "error": str(exc)})
    return results


def archive_codex_thread(
    session_id: str,
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Archive a single Codex thread via official `thread/archive` RPC."""
    sid = session_id.strip()
    if not sid:
        return {"ok": False, "via_rpc": False, "error": "session_id is required."}
    return batch_codex_thread_action(
        [sid], "archive", codex_bin=codex_bin, codex_home=codex_home,
    )[sid]


def unarchive_codex_thread(
    session_id: str,
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Restore a single archived Codex thread via official `thread/unarchive` RPC."""
    sid = session_id.strip()
    if not sid:
        return {"ok": False, "via_rpc": False, "error": "session_id is required."}
    return batch_codex_thread_action(
        [sid], "unarchive", codex_bin=codex_bin, codex_home=codex_home,
    )[sid]


def delete_codex_thread(
    session_id: str,
    *,
    codex_bin: Path | str | None = None,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Permanently delete a single Codex thread via official `thread/delete` RPC."""
    sid = session_id.strip()
    if not sid:
        return {"ok": False, "via_rpc": False, "error": "session_id is required."}
    return batch_codex_thread_action(
        [sid], "delete", codex_bin=codex_bin, codex_home=codex_home,
    )[sid]
