"""Read-only Desktop inventory. Never infer section membership from a project name."""
from __future__ import annotations

import json
import threading
from server.models import BUSY_STATES
import time
import uuid
import sqlite3
from contextlib import closing
from pathlib import Path

from server.codex_desktop import _AppServerSession, _path_key, locate_codex_binary
from server.delegation_store import _atomic_write_json


def _readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)


def _desktop_settings(home):
    file = home / ".codex-global-state.sqlite"
    if not file.exists():
        return {}, {}
    with closing(_readonly(file)) as db:
        settings = {k: json.loads(v) for k, v in db.execute(
            "SELECT key,value FROM settings WHERE scope='global' AND key IN "
            "('local-projects','thread-project-assignments')")}
    return settings.get("local-projects", {}), settings.get("thread-project-assignments", {})


def inventory(home, store, session_id=""):
    records = store.load_all(verify_liveness=False)
    by_id = {r.session_id or r.record_id: r for r in reversed(records)}
    ids = [session_id] if session_id else list(by_id)
    legacy, assignments = _desktop_settings(home)
    projects, rows = {}, []
    with closing(_readonly(home / "state_5.sqlite")) as db:
        for pid, name, root in db.execute(
            "SELECT p.id,p.name,r.path FROM projects p JOIN project_roots r ON r.project_id=p.id"
        ):
            projects.setdefault(pid, {"name": name, "roots": []})["roots"].append(root)
        for sid in ids:
            rec = by_id.get(sid)
            row = db.execute(
                "SELECT t.cwd,t.project_id,t.thread_section_id,s.name,t.archived,t.source,t.name "
                "FROM threads t LEFT JOIN thread_sections s ON s.id=t.thread_section_id WHERE t.id=?", (sid,)
            ).fetchone()
            cwd, pid, section, group, archived, source, name = row or (None,) * 7
            folder = (rec.workspace_dir if rec else None) or cwd or ""
            key = _path_key(folder) if folder else ""
            matches = [k for k, p in projects.items() if any(_path_key(r) == key for r in p["roots"])]
            local_id = (assignments.get(sid) or {}).get("projectId")
            local = legacy.get(local_id, {})
            project = projects.get(pid, {})
            roots = project.get("roots") or local.get("rootPaths", [])
            aligned = any(_path_key(r) == key for r in roots)
            problems, choices = [], {}
            if not row:
                problems.append("未找到桌面端记录")
            if not folder or not Path(folder).is_dir():
                problems.append("目录不可用")
            if rec and rec.worktree_path and not Path(rec.worktree_path).is_dir():
                problems.append("工作树目录不可用")
            if len(matches) > 1:
                problems.append("多个项目指向同一目录")
            if row and (pid or local_id) and not aligned:
                problems.append("项目路径冲突")
            if pid and local_id and local and not any(_path_key(r) == key for r in local.get("rootPaths", [])):
                problems.append("桌面端项目映射不一致")
            if row and not pid and not local_id:
                problems.append("缺少项目绑定")
                actual = {_path_key(p) for p in (folder, rec.worktree_path if rec else None) if p}
                if cwd and _path_key(cwd) not in actual:
                    problems.append("运行目录冲突")
                elif len(matches) == 1 and folder and Path(folder).is_dir() and rec:
                    choices["bind"] = "关联项目 · " + projects[matches[0]]["name"]
            if group and group == (project.get("name") or local.get("name")):
                problems.append("项目与分组同名")
            if section and row:
                choices["ungroup"] = "移出分组 · " + (group or section)
            if row and rec and bool(archived) != rec.archived:
                problems.append("归档状态不同步")
                choices["archive"] = "按桌面端状态" + ("归档" if archived else "恢复") + "本地记录"
            if not row and rec and not rec.archived and rec.session_id:
                choices["hide"] = "仅归档 Review 记录（保留文件）"
            if rec and any(r.status in BUSY_STATES for r in rec.rounds):
                choices.clear()
                problems.append("运行中，暂不整理")
            rows.append(dict(id=sid, title=name or (rec.title if rec else None) or sid,
                             folder=folder, cwd=cwd, source="Codex Review" if rec else source,
                             project=project.get("name") or local.get("name"), project_id=pid,
                             local_id=local_id, target=matches[0] if len(matches) == 1 else None,
                             section=group, section_id=section, matched=aligned,
                             archived=bool(archived), review_archived=rec.archived if rec else None,
                             problems=problems, choices=choices))
    return rows


_FIELDS = {"bind": "project_id", "ungroup": "section_id", "archive": "review_archived", "hide": "review_archived"}


class Organizer:
    """Only apply server-generated, single-use previews. Keep reversible per-item receipts."""

    def __init__(self, home, store):
        self.home, self.store = home, store
        self.lock = threading.Lock()
        self.receipts = store.data_dir / "organization"
        self.pending = {}

    def _rows(self, sid):
        rows = inventory(self.home, self.store, sid)
        index = {row["id"]: row for row in rows}
        latest = {}
        for file in self.receipts.glob("*.json"):
            try:
                receipt = json.loads(file.read_text(encoding="utf8"))
                row = index.get(receipt["id"])
                if not row:
                    continue
                key = (row["id"], _FIELDS[receipt["kind"]])
                if key not in latest or receipt["time"] > latest[key]["time"]:
                    latest[key] = receipt
            except (OSError, KeyError, TypeError, ValueError):
                continue
        for (key, field), item in latest.items():
            row = index[key]
            if item["state"] == "pending":
                row["problems"].append("上次操作中断，请核对当前归属")
            if (item["state"] in ("done", "pending") and not item["undo"] and row[field] == item["after"]
                    and not any(p.startswith("运行中") for p in row["problems"])):
                row["choices"]["undo:" + item["receipt"]] = "撤销 · " + item["label"]
        return rows

    def _entry(self, row, choice):
        if choice not in row["choices"]:
            raise ValueError("归属已变化，请重新扫描")
        undo = choice.startswith("undo:")
        if undo:
            uid = uuid.UUID(hex=choice[5:]).hex
            old = json.loads((self.receipts / (uid + ".json")).read_text(encoding="utf8"))
            kind, after = old["kind"], old["before"]
            if old["id"] != row["id"] or row[_FIELDS[kind]] != old["after"]:
                raise ValueError("已被其他操作更改")
        else:
            kind = choice
            after = {"bind": row["target"], "ungroup": None, "archive": row["archived"], "hide": True}[kind]
        return dict(id=row["id"], kind=kind, undo=undo, label=row["choices"][choice],
                    before=row[_FIELDS[kind]], after=after)

    def _change(self, entry):
        sid, kind, dest = entry["id"], entry["kind"], entry["after"]
        if kind in ("archive", "hide"):
            record = self.store.get_by_session_id(sid, verify_liveness=False)
            if not record or record.archived != entry["before"] or any(r.status in BUSY_STATES for r in record.rounds):
                raise ValueError("本地记录已变化")
            saved = self.store.set_archived(sid, dest)
            if not saved or saved.archived != dest:
                raise ValueError("无法确认本地归档")
            return
        with _AppServerSession(locate_codex_binary(None), timeout=12, codex_home=self.home) as rpc:
            def current():
                thread = rpc.call("thread/read", {"threadId": sid, "includeTurns": False})["thread"]
                if thread["id"] != sid or (thread.get("status") or {}).get("type") == "active":
                    raise ValueError("会话正在运行或标识不匹配")
                if kind == "bind":
                    return thread["projectId"]
                return (thread["section"] or {}).get("id")

            if current() != entry["before"]:
                raise ValueError("桌面端归属已变化")
            if kind == "bind":
                rpc.call("thread/metadata/update", {"threadId": sid, "projectId": dest or ""})
            else:
                rpc.call("thread/section/move", {"threadId": sid, "sectionId": dest})
            if current() != dest:
                raise ValueError("未能验证归属变更")

    def run(self, action, sid="", selections=None, token=""):
        with self.lock:
            now = time.monotonic()
            self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
            if action == "scan":
                return {"rows": self._rows(sid)}
            if action == "preview":
                index = {r["id"]: r for r in self._rows(sid)}
                if not selections or len(selections) > 100:
                    raise ValueError("请选择 1 至 100 项")
                entries, seen = [], set()
                for item in selections:
                    row = index[item["id"]]
                    entry = self._entry(row, item["choice"])
                    identity = (row["id"], _FIELDS[entry["kind"]])
                    if identity in seen:
                        raise ValueError("不能同时更改和撤销同一项")
                    seen.add(identity)
                    entries.append((row, item["choice"], entry))
                key = uuid.uuid4().hex
                self.pending[key] = (now + 300, sid, entries)
                return {"token": key, "lines": [r["title"] + " · " + e["label"] for r, _, e in entries]}
            if action != "apply" or token not in self.pending:
                raise ValueError("预览已过期或已使用，请重新扫描")
            _, scope, entries = self.pending.pop(token)
            current = {r["id"]: r for r in self._rows(scope)}
            for row, choice, entry in entries:
                if current.get(row["id"]) != row or self._entry(row, choice) != entry:
                    raise ValueError("记录已变动，未执行，请重新扫描")
            lines = []
            for row, _, entry in entries:
                uid = uuid.uuid4().hex
                path = self.receipts / (uid + ".json")
                entry.update(receipt=uid, state="pending", time=time.time_ns())
                _atomic_write_json(path, entry)
                try:
                    self._change(entry)
                except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                    lines.append("未确认，后续已暂停 · " + row["title"] + " · " + str(exc))
                    break
                entry["state"] = "done"
                _atomic_write_json(path, entry)
                lines.append("已完成 · " + row["title"] + " · " + entry["label"])
            return {"lines": lines}
