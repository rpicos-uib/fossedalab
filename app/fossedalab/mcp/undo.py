"""Undo for the assistant's changes: <workspace>/.fossedalab/mcp-undo/<n>/.

Before a change, every path it may touch (files or folders) is copied; after
it, each is fingerprinted. ``undo_last`` puts the copies back, but only if
nobody changed those paths since (the person may have kept working in xschem):
then it refuses, in words, and changes nothing. A change that fails half-way
is rolled back at once.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

KEEP = 30


def fingerprint(p: Path) -> str:
    """'' for a missing path; a hash of the content (of every file, for a folder)."""

    if not p.exists():
        return ""
    h = hashlib.sha1()
    if p.is_file():
        h.update(p.read_bytes())
        return "f" + h.hexdigest()
    for f in sorted(x for x in p.rglob("*") if x.is_file()):
        h.update(str(f.relative_to(p)).encode() + b"\0")
        h.update(f.read_bytes())
    return "d" + h.hexdigest()


class Undo:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _entries(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return sorted((d for d in self.root.iterdir() if (d / "entry.json").is_file()),
                      key=lambda d: int(d.name) if d.name.isdigit() else 0)

    @contextmanager
    def change(self, tool: str, what: str, paths: list[Path]):
        """``with undo.change("new_cell", "new cell work/inv", [dir]) as e: ...``"""

        paths = list(dict.fromkeys(Path(p).resolve() for p in paths))
        n = (int(self._entries()[-1].name) + 1) if self._entries() else 1
        d = self.root / str(n)
        d.mkdir(parents=True, exist_ok=True)
        items = []
        for i, p in enumerate(paths):
            kind = "dir" if p.is_dir() else ("file" if p.exists() else "missing")
            if kind == "dir":
                shutil.copytree(p, d / str(i), symlinks=True)
            elif kind == "file":
                shutil.copy2(p, d / str(i))
            items.append({"path": str(p), "before": kind, "before_print": fingerprint(p)})
        entry = {"n": n, "tool": tool, "what": what, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "items": items}
        try:
            yield entry
        except BaseException:
            self._restore(d, items)                       # half a change is worse than none
            shutil.rmtree(d, ignore_errors=True)
            raise
        for it in items:
            it["after"] = fingerprint(Path(it["path"]))
        entry["changed"] = [it["path"] for it in items if it["after"] != it["before_print"]]
        (d / "entry.json").write_text(json.dumps(entry, indent=1))
        self._prune()

    def last(self) -> dict | None:
        es = self._entries()
        return json.loads((es[-1] / "entry.json").read_text()) if es else None

    def undo_last(self) -> dict:
        es = self._entries()
        if not es:
            raise LookupError("nothing to undo: the assistant has made no change in this workspace "
                              "(or all of them were undone)")
        d = es[-1]
        entry = json.loads((d / "entry.json").read_text())
        moved = [it["path"] for it in entry["items"] if fingerprint(Path(it["path"])) != it.get("after")]
        if moved:
            raise RuntimeError(f"cannot undo '{entry['what']}': changed since by someone else: "
                               + ", ".join(moved) + ". Undo it by hand (nothing was changed).")
        self._restore(d, entry["items"])
        shutil.rmtree(d, ignore_errors=True)
        return entry

    @staticmethod
    def _restore(d: Path, items: list[dict]) -> None:
        for i, it in enumerate(items):
            p = Path(it["path"])
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.exists() or p.is_symlink():
                p.unlink()
            if it["before"] == "dir":
                shutil.copytree(d / str(i), p, symlinks=True)
            elif it["before"] == "file":
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(d / str(i), p)

    def _prune(self) -> None:
        for d in self._entries()[:-KEEP]:
            shutil.rmtree(d, ignore_errors=True)

