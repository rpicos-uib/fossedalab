"""The record of the assistant's work: <workspace>/.fossedalab/assistant/log.jsonl.

One JSON object per line, only ever appended. The supervisor reads it
(gui/supervisor.py) and so does the Library Manager (Help > Assistant record).
It holds tool calls, not the conversation: the server never sees that.
"""

from __future__ import annotations

import getpass
import grp
import json
import os
import time
from pathlib import Path

from .. import config, course

LOG = Path(".fossedalab") / "assistant" / "log.jsonl"
MAX_VALUE = 400          # characters kept of one argument value


def log_path(ws_root: Path) -> Path:
    return Path(ws_root) / LOG


def my_courses() -> list[str]:
    """The user's courses: from the host wrapper's FOSSEDALAB_COURSES and from the
    groups fl-<id> (so clearing the variable does not hide them)."""

    ids = set(config.courses())
    for gid in os.getgroups():
        try:
            name = grp.getgrgid(gid).gr_name
        except KeyError:
            continue
        if name.startswith("fl-") and not name.endswith("-t"):
            ids.add(name[3:])
    return sorted(ids)


def is_student() -> bool:
    return bool(my_courses())


def assistant_off() -> dict | None:
    """The first active course of the user that turned the assistant off (index entry), or None."""

    mine = set(my_courses())
    for e in course.public_index():
        if e["id"] in mine and e.get("state") == "active" and e.get("assistant") == "off":
            return e
    return None


def notice(student: bool) -> str:
    if student:
        return ("Notice: FOSSEDAlab keeps a record of what this assistant does in your workspace "
                "(tools, runs, changed files). Your teacher can read it in the supervisor. "
                "It does not record your conversation.")
    return ("Notice: FOSSEDAlab keeps a record of what this assistant does in your workspace "
            "(tools, runs, changed files), in .fossedalab/assistant/. "
            "It does not record your conversation.")


def _short(v):
    if isinstance(v, str):
        return v if len(v) <= MAX_VALUE else v[:MAX_VALUE] + f"... ({len(v)} characters)"
    if isinstance(v, dict):
        return {k: _short(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_short(x) for x in v[:50]]
    return v


class Record:
    def __init__(self, ws_root: Path):
        self.path = log_path(ws_root)
        self.session = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
        self.started = False

    def writable(self) -> str:
        """'' if the record can be written, else why not."""

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a"):
                pass
            return ""
        except OSError as e:
            return f"cannot write the record {self.path}: {e.strerror}"

    def write(self, event: str, **fields) -> None:
        d = {"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "session": self.session, "event": event}
        d.update({k: _short(v) for k, v in fields.items()})
        line = (json.dumps(d, ensure_ascii=False, default=str) + "\n").encode()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
        try:
            os.write(fd, line)          # one write per line: lines never interleave
        finally:
            os.close(fd)

    def start(self, client: dict, flags: dict, blocked: str = "") -> None:
        self.write("session", user=getpass.getuser(), client=client, flags=flags,
                   courses=my_courses(), **({"blocked": blocked} if blocked else {}))
        self.started = True


def read(path: Path) -> list[dict]:
    """The record's events (lines that do not parse are skipped)."""

    out = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


# --- reading the record: the supervisor's roster and panel, Help > Assistant record ----------

def summary(events: list[dict]) -> dict:
    """Sessions, last use (date), runs, changes, notes and blocked starts."""

    sessions = [e for e in events if e.get("event") == "session"]
    return {"sessions": sum(not e.get("blocked") for e in sessions),
            "blocked": sum(bool(e.get("blocked")) for e in sessions),
            "last": max((str(e.get("t", ""))[:10] for e in events), default=""),
            "runs": sum(e.get("event") == "result" for e in events),
            "changes": sum(e.get("event") == "change" for e in events),
            "notes": sum(e.get("event") == "note" for e in events)}


def column(events: list[dict]) -> str:
    """The roster's Assistant column: "3 sessions, 2026-12-20" (or "")."""

    s = summary(events)
    if not s["sessions"] and not s["blocked"]:
        return ""
    out = f"{s['sessions']} session{'s' if s['sessions'] != 1 else ''}, {s['last']}"
    if s["blocked"]:
        out += f" ({s['blocked']} blocked)"
    return out


def _when(e: dict) -> str:
    return str(e.get("t", ""))[11:16]


def _args(a) -> str:
    if not isinstance(a, dict) or not a:
        return ""
    parts = []
    for k, v in a.items():
        v = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
        parts.append(f"{k}={v if len(v) <= 60 else v[:57] + '...'}")
    return " ".join(parts)


def _result(e: dict) -> str:
    """One line for a run's numbers."""

    what = e.get("testbench") or e.get("project") or ""
    tool = e.get("tool", "")
    bits: list[str] = []
    if "summary" in e:                              # DRC, LVS, PEX
        bits.append(str(e["summary"]))
    elif "value" in e:                              # evaluate_output
        bits.append(f"value {e['value']}")
    elif isinstance(e.get("table"), list):          # a project
        rows = e["table"]
        bad = [f"{r.get('step')}/{r.get('output')}" for r in rows if r.get("pass") is False]
        bits.append(f"{len(rows)} outputs, " + (f"failing: {', '.join(bad[:8])}" if bad else "all pass"))
    else:
        kind = e.get("kind", "")
        if kind:
            bits.append(f"{kind}, {e.get('runs', '?')} run{'s' if e.get('runs') != 1 else ''}")
        vals = e.get("values")
        if isinstance(vals, dict):
            bits.append(" ".join(f"{k}={v}" for k, v in vals.items() if k not in ("ok", "meets_specs")))
            if "meets_specs" in vals:
                bits.append("specs met" if vals["meets_specs"] else "specs NOT met")
        if "yield" in e and kind != "nominal":
            y = e["yield"]
            bits.append(f"yield {y * 100:.0f}%" if isinstance(y, (int, float)) else f"yield {y}")
        if e.get("failing_runs"):
            fr = e["failing_runs"]
            bits.append(f"failing: {', '.join(map(str, fr[:4]))}" + (f" (+{len(fr) - 4} more)" if len(fr) > 4 else ""))
        st = e.get("statistics")
        if isinstance(st, dict):
            bits.append(" ".join(f"{k}={v.get('mean')}\u00b1{v.get('std')}" for k, v in list(st.items())[:6]
                                 if isinstance(v, dict)))
        if e.get("errors"):
            bits.append(f"errors: {str(e['errors'])[:120]}")
    if e.get("cancelled"):
        bits.insert(0, "CANCELLED, partial")
    return f"{tool} {what}: " + "; ".join(b for b in bits if b)


def format_text(events: list[dict]) -> str:
    """The record as text, grouped by session: what was asked (the notes), the runs and
    their results, and the files changed."""

    if not events:
        return "No record: the AI assistant has not been used through FOSSEDAlab in this workspace.\n"
    out: list[str] = []
    pending: list[str] = []     # a result or change is written before its tool's line: put it after
    for e in events:
        ev = e.get("event")
        if ev == "session":
            out += pending
            pending = []
            c = e.get("client") or {}
            flags = [k for k, v in (e.get("flags") or {}).items() if v]
            out += ["", f"=== {str(e.get('t', ''))[:16].replace('T', ' ')}  "
                        f"{c.get('name', '?')} {c.get('version', '')}".rstrip()
                    + (f"  [{', '.join(flags)}]" if flags else "")
                    + (f"  from the workspace {e['from_workspace']}" if e.get("from_workspace") else "")]
            if e.get("blocked"):
                out.append(f"  blocked: {e['blocked']}")
        elif ev == "note":
            out.append(f"  {_when(e)}  note: {e.get('text', '')}")
        elif ev == "tool":
            if e.get("tool") == "add_note" and e.get("ok", True):
                continue                                # the note line says it
            line = f"  {_when(e)}  {e.get('tool', '?')} {_args(e.get('args'))}".rstrip()
            if not e.get("ok", True):
                err = str(e.get("error", "")).splitlines()
                line += f"  -> error: {err[0] if err else ''}"
            out.append(line)
            out += pending
            pending = []
        elif ev == "result":
            pending.append(f"           result: {_result(e)}")
        elif ev == "change":
            files = e.get("files") or []
            pending.append(f"           changed (undo {e.get('undo', '?')}): {e.get('what', '')}"
                           + (f" [{', '.join(map(str, files[:6]))}{' ...' if len(files) > 6 else ''}]"
                              if files else ""))
        elif ev == "undo":
            pending.append(f"           undone {e.get('undo', '?')}: {e.get('what', '')}")
    out += pending
    return "\n".join(out).lstrip("\n") + "\n"


def check_seen(log: Path, state: Path) -> list[str]:
    """Compare the record with the part of it seen last time (size and sha1 kept in
    `state`, in the supervisor's own folder), then remember what is seen now.

    Returns the dates on which the record was found shorter or changed (it keeps them:
    a later look does not clear them)."""

    import hashlib
    try:
        data = Path(log).read_bytes()
    except OSError:
        data = b""
    try:
        old = json.loads(Path(state).read_text())
    except (OSError, ValueError):
        old = {}
    changed = list(old.get("changed", []))
    size = int(old.get("size", 0) or 0)
    if old and (len(data) < size or hashlib.sha1(data[:size]).hexdigest() != old.get("sha1")):
        changed.append(time.strftime("%Y-%m-%d %H:%M"))
    new = {"size": len(data), "sha1": hashlib.sha1(data).hexdigest(), "changed": changed}
    if new != old:
        try:
            Path(state).parent.mkdir(parents=True, exist_ok=True)
            Path(state).write_text(json.dumps(new) + "\n")
        except OSError:
            pass
    return changed
