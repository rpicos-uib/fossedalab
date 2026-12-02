"""Paths and settings, all from the environment set by runtime/container-env.sh."""

from __future__ import annotations

import os
from pathlib import Path

PREFIX = Path(os.environ.get("FOSSEDALAB_PREFIX", Path(__file__).resolve().parents[2]))
TOOLS = Path(os.environ.get("TOOLS", "/foss/tools"))
PDK_ROOT = Path(os.environ.get("PDK_ROOT", "/foss/pdks"))
PDK = os.environ.get("PDK", "ihp-sg13g2")
PDK_PATH = PDK_ROOT / PDK

INTEGRATIONS = Path(__file__).resolve().parent / "integrations"

TUTORIAL_URL = os.environ.get("FOSSEDALAB_TUTORIAL_URL") or "https://memristors.uib.es/index.php/education/fosslab/"


def renamed(new: Path, old_name: str = "") -> Path:
    """``new``, or what it was called before FOSSEDAlab was renamed (FOSSLab)
    if only that exists: ~/fosslab, fosslab.lib, ~/.config/fosslab/..."""

    old = new.with_name(old_name or new.name.replace("fossedalab", "fosslab"))
    return old if not new.exists() and old.exists() else new


STUDENT_GROUP = os.environ.get("FOSSEDALAB_STUDENT_GROUP", "fossedalab")
WS_NAME = os.environ.get("FOSSEDALAB_WS_NAME") or "fossedalab"     # renamed() finds ~/fosslab

def prefs() -> dict:
    """Per-user preferences of the GUI (~/.config/fossedalab/gui.json)."""

    import json
    try:
        return json.loads(_prefs_path().read_text())
    except (OSError, ValueError):
        return {}


def save_pref(key: str, value) -> None:
    import json
    d = prefs()
    d[key] = value
    try:
        _prefs_path().parent.mkdir(parents=True, exist_ok=True)
        _prefs_path().write_text(json.dumps(d, indent=1) + "\n")
    except OSError:
        pass


def _prefs_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return renamed(base / "fossedalab") / "gui.json"


def courses() -> list[str]:
    """The active courses the user studies (from their groups fl-<id>, set by the host wrapper)."""

    return [c for c in os.environ.get("FOSSEDALAB_COURSES", "").split(";") if c]


def current_course() -> str | None:
    cs = courses()
    if not cs:
        return None
    last = prefs().get("course")
    return last if last in cs else cs[0]


def last_workspace() -> Path | None:
    """The workspace open when the GUI was last used (File > Open/New/Recent),
    if it still exists. A course's workspace counts only while the course is
    one of the user's: a course that ended does not come back."""

    last = prefs().get("workspace")
    if not last:
        return None
    p = Path(last)
    if not any((p / n).is_file() for n in ("fossedalab.lib", "fosslab.lib")):
        return None
    for name in ("fossedalab", "fosslab"):
        if p.parent == Path.home() and p.name.startswith(name + "-"):
            if p.name[len(name) + 1:] not in courses():
                return None
    return p


def default_workspace() -> Path:
    """A workspace given explicitly (-w, or by the program that started us)
    wins; then the last one opened; then the student's current course;
    then ~/fossedalab."""

    env = os.environ.get("FOSSEDALAB_WORKSPACE")
    explicit = os.environ.get("FOSSEDALAB_WORKSPACE_SET") == "1" or os.environ.get("FOSSEDALAB_FROM_TOOL") == "1"
    if env and explicit:
        return Path(env).expanduser()
    last = last_workspace()
    if last:
        return last
    c = current_course()
    if c:
        from .course import workspace_of
        return workspace_of(c, Path.home())
    if env:
        return Path(env).expanduser()
    return renamed(Path.home() / WS_NAME)


def editor() -> str:
    return os.environ.get("FOSSEDALAB_EDITOR") or os.environ.get("EDITOR") or "gedit"


def roster_entries() -> list[tuple[str, str, Path]]:
    """(course, user, home) of the supervisor's students, passed in by the host
    wrapper as "course/user:home;..." (course "" in the single-course setup)."""

    out = []
    for item in os.environ.get("FOSSEDALAB_ROSTER", "").split(";"):
        if ":" in item:
            who, home = item.split(":", 1)
            c, _, user = who.rpartition("/")
            out.append((c, user, Path(home)))
    return sorted(out)


def roster(course: str | None = None) -> list[tuple[str, Path]]:
    """Students as (user, home): of one course, or of all the supervisor's courses."""

    seen: dict[str, Path] = {}
    for c, user, home in roster_entries():
        if course is None or c == course:
            seen.setdefault(user, home)
    return sorted(seen.items())


def roster_courses() -> list[str]:
    return sorted({c for c, _, _ in roster_entries() if c})


def student_workspace(course: str, home: Path) -> Path:
    if not course:
        return renamed(home / WS_NAME)          # single-course setup
    from .course import workspace_of
    return workspace_of(course, home)
