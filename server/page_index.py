"""Disposable local byte index. Stores summaries and positions, not conversation bodies."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, suppress
from pathlib import Path

from server.models import SessionDetail
from server.rollout_parser import PARSER_VERSION, RolloutParseState


class PageIndex:
    def __init__(self, root: Path):
        self.path = root / "session_index.sqlite"

    def save(self, state: RolloutParseState, detail: SessionDetail):
        if (detail.cursor != detail.file_size or detail.summary.status == "running"
                or detail.summary.activity in ("waiting", "unknown") or not detail.turns):
            return
        with suppress(OSError, sqlite3.Error, ValueError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=.1)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS pages(path TEXT PRIMARY KEY, stamp INTEGER, size INTEGER, meta TEXT, spans TEXT)")
                db.execute("INSERT OR REPLACE INTO pages VALUES(?,?,?,?,?)", (
                    str(state.path), detail.file_mtime_ns, detail.file_size,
                    detail.model_dump_json(exclude={"turns"}),
                    json.dumps([PARSER_VERSION, [
                        (t.turn_id, t.model, t.effort, t.started_at, state.lines.get(t.turn_id, [])) for t in detail.turns
                    ]]),
                ))

    def prune(self, paths):
        if not self.path.exists():
            return
        with suppress(sqlite3.Error), closing(sqlite3.connect(self.path, timeout=.05)) as db, db:
            missing = [(p,) for p, in db.execute("SELECT path FROM pages") if p not in paths and not Path(p).exists()]
            if missing:
                db.executemany("DELETE FROM pages WHERE path=?", missing)

    def read(self, path: Path, limit: int, before: int, full_outputs=False):
        if not self.path.exists():
            return
        with suppress(sqlite3.Error, OSError, ValueError, IndexError, TypeError, KeyError, AttributeError):
            stat = path.stat()
            with closing(sqlite3.connect(self.path, timeout=.05)) as db:
                row = db.execute("SELECT meta,spans FROM pages WHERE path=? AND stamp=? AND size=?",
                                 (str(path),stat.st_mtime_ns,stat.st_size)).fetchone()
            if not row:
                return
            detail = SessionDetail.model_validate_json(row[0])
            if detail.file_mtime_ns!=stat.st_mtime_ns or detail.file_size!=stat.st_size:
                return
            detail.rollout_path = str(path)
            version, spans = json.loads(row[1])
            if version != PARSER_VERSION:
                return
            end = min(len(spans), before-1) if before > 0 else len(spans)
            start = max(0, end-limit)
            with path.open("rb") as fh:
                for i in range(start,end):
                    tid, model, effort, started, offsets = spans[i]
                    if not offsets:
                        return
                    state = RolloutParseState(path=path, model=model, reasoning_effort=effort, full_outputs=full_outputs)
                    state._get_or_create_turn(tid)
                    for pos in offsets:
                        fh.seek(pos)
                        rec = json.loads(fh.readline())
                        state._apply_record(rec)
                    if state.turn_order != [tid]:
                        return
                    turn = state.build_turns()[0]
                    turn.round_index = i+1
                    turn.model, turn.effort = model, effort
                    turn.started_at = started
                    detail.turns.append(turn)
            after = path.stat()
            if (after.st_mtime_ns,after.st_size)==(stat.st_mtime_ns,stat.st_size):
                return detail
