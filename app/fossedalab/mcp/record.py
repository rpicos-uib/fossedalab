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
