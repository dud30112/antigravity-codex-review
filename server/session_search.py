"""Fielded search. Message bodies are consulted only on an explicit request."""
import re


def source_of(row):
    if row.is_delegated:
        return "mixed" if row.mixed or "desktop" in (row.originator or "").lower() else "review"
    return "native" if row.originator or row.file_size else "unknown"


def matches(row, query, details):
    parts = re.findall(r'(?:[^\s"]|"[^"]*")+',query.casefold())
    terms = []
    fields = {"project":row.project_dir+" "+row.project_name,"model":row.model or "",
              "status":row.status,"source":source_of(row)}
    day = (row.updated_at or row.started_at or "")[:10]
    body = False
    for raw in parts:
        key, sep, value = raw.replace('"','').partition(":")
        if not sep or not value:
            terms.append(raw.strip('"'))
        elif key in fields:
            actual = fields[key].casefold()
            if not (value == actual if key in ("source","status") else value in actual):
                return False
        elif key in ("after","before"):
            if not day or (day < value if key=="after" else day >= value):
                return False
        elif key=="in" and value=="body":
            body = True
        elif key=="file":
            if not any(value in f.path.casefold() for t in details() for f in t.changed_files):
                return False
        else:
            terms.append(raw.strip('"'))
    text = " ".join(filter(None,[row.title,row.session_id,row.git_branch,row.source_model,
        row.reasoning_effort,row.isolation_mode,*fields.values()])).casefold()
    if all(term in text for term in terms):
        return True
    if not body:
        return False
    for turn in details():
        text += " " + turn.prompt.casefold() + " " + " ".join(
            msg.text.casefold() for msg in turn.assistant_messages if msg.phase != "commentary")
    return all(term in text for term in terms)
