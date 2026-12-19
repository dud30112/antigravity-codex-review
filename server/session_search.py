"""Cancelable fielded search. Keep bounded hit locations, never persist body text."""
from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Callable
from threading import Lock


class SearchCancelled(RuntimeError):
    """Superseded by a newer search in the same UI panel."""


class SearchCoordinator:
    """Separate generations by panel. A list cache hit can cancel an older scan."""

    def __init__(self):
        self._lock = Lock()
        self._generation = OrderedDict()
        self._results = OrderedDict()

    def begin(self, token: str) -> Callable[[], None]:
        panel, _, seq = token.rpartition(":")
        if not panel or not seq.isascii() or not seq.isdecimal() or len(seq) > 18:
            return lambda: None
        version = int(seq)
        with self._lock:
            self._generation[panel] = max(self._generation.get(panel, -1), version)
            self._generation.move_to_end(panel)
            if len(self._generation) > 128:
                self._generation.popitem(last=False)

        def check():
            with self._lock:
                if self._generation.get(panel) != version:
                    raise SearchCancelled("Superseded session search")

        check()
        return check

    def result(self, key, scan):
        with self._lock:
            if key in self._results:
                self._results.move_to_end(key)
                return self._results[key]
        value = scan()
        with self._lock:
            self._results[key] = value
            if len(self._results) > 4096:
                self._results.popitem(last=False)
        return value


def source_of(row):
    if row.is_delegated:
        return "mixed" if row.mixed or "desktop" in (row.originator or "").lower() else "review"
    return "native" if row.originator or row.file_size else "unknown"


class Query:
    def __init__(self, query: str):
        self.filters = []
        self.files = []
        self.terms = []
        self.body = False
        for raw in re.findall(r'(?:[^\s"]|"[^"]*")+', query.casefold()):
            key, sep, value = raw.replace('"', '').partition(":")
            if not sep or not value:
                self.terms.append(raw.strip('"'))
            elif key in ("project", "model", "status", "source", "after", "before"):
                self.filters.append((key, value))
            elif key == "in" and value == "body":
                self.body = True
            elif key == "file":
                self.files.append(value.replace("\\", "/"))
            else:
                self.terms.append(raw.strip('"'))

    def locate(self, row, files, body_search) -> bool:
        fields = {"project": row.project_dir + " " + row.project_name, "model": row.model or "",
                  "status": row.status, "source": source_of(row)}
        day = (row.updated_at or row.started_at or "")[:10]
        for key, value in self.filters:
            if key in ("after", "before"):
                if not day or (day < value if key == "after" else day >= value):
                    return False
            elif key in ("source", "status"):
                if value != fields[key].casefold():
                    return False
            elif value not in fields[key].casefold():
                return False

        text = " ".join(filter(None, [row.title, row.session_id, row.git_branch, row.source_model,
                                      row.reasoning_effort, row.isolation_mode, *fields.values()])).casefold()
        missing = tuple(term for term in self.terms if term not in text)
        if missing and not self.body:
            return False
        if self.files:
            paths = [(path.casefold().replace("\\", "/"), index) for path, index in files().items()]
            for value in self.files:
                position = max((index for path, index in paths if value in path), default=0)
                if not position:
                    return False
                row.match_round = position
        if self.body and self.terms:
            position = body_search(missing or tuple(self.terms))
            if position:
                row.match_round = position
            elif missing:
                return False
        return True


def locate_body(turns, terms, check):
    """Keep multi-round AND matching, pointing to the latest matching message."""
    remaining = set(terms)
    location = None
    for turn in reversed(turns):
        check()
        text = " ".join([turn.prompt, *(m.text for m in turn.assistant_messages if m.phase != "commentary")]).casefold()
        found = {term for term in remaining if term in text}
        if found:
            location = location or turn.round_index
            remaining -= found
            if not remaining:
                return location
    return None
