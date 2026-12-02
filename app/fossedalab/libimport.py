"""Import libraries from another workspace or from a folder.

    copy      an independent copy under libs/ (may be renamed on the way)
    link      DEFINE pointing at the original folder: shared with the source
    include   INCLUDE the source's whole fossedalab.lib (read only, e.g. a teacher's)

A source is a workspace (its folder or its fossedalab.lib) or a plain folder
that is a library (<cell>/<cell>.sch|.sym|...) or holds several.

Copies renamed on import get their references rewritten: schematic and
symbol instances ``C {old/cell/cell.sym}`` and the views of the simulation
setups (``"old/cell"``), in every library copied in the same import.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import config, pdks
from .workspace import LIB_FILE, Workspace, check_name, pdk_of_file

VIEW_SUFFIXES = (".sch", ".sym", ".gds", ".va", ".v", ".spice", ".md")
_INST_RE = re.compile(r"^C \{([^/{}\s]+)/", re.M)


@dataclass
class SourceLib:
    name: str
    path: Path
    cells: int
    uses: set[str] = field(default_factory=set)    # other libraries its schematics instantiate


@dataclass
class Source:
    path: Path                      # what the user picked
    kind: str                       # "workspace" or "folder"
    libs: list[SourceLib]
    lib_file: Path | None = None    # the workspace's fossedalab.lib
    pdk: str | None = None          # its PDK (a folder: the one its devices belong to, if any)

    def other_pdk(self, ws: Workspace) -> str | None:
        """The source's PDK when it is not the workspace's."""
        return self.pdk if self.pdk and self.pdk != ws.pdk_name else None


def _is_library(d: Path) -> bool:
    """A folder of cells: some <cell>/<cell>.<view>."""
    try:
        return any(c.is_dir() and any((c / f"{c.name}{s}").is_file() for s in VIEW_SUFFIXES)
                   for c in d.iterdir())
    except OSError:
        return False


def _cells(d: Path) -> list[Path]:
    return [c for c in sorted(d.iterdir())
            if c.is_dir() and not c.name.startswith(".")
            and any((c / f"{c.name}{s}").is_file() for s in VIEW_SUFFIXES)]


def _uses(d: Path) -> set[str]:
    used: set[str] = set()
    for f in list(d.rglob("*.sch")) + list(d.rglob("*.sym")):
        try:
            used.update(_INST_RE.findall(f.read_text(errors="replace")))
        except OSError:
            pass
    return used


def _source_lib(name: str, path: Path) -> SourceLib:
    return SourceLib(name, path, len(_cells(path)) if path.is_dir() else 0,
                     _uses(path) - {name} if path.is_dir() else set())


def detect_pdk(libs: list[SourceLib]) -> str | None:
    """The PDK whose device libraries these libraries instantiate (None: none / unknown)."""
    used = set().union(*(l.uses for l in libs)) if libs else set()
    for name in pdks.names():
        try:
            prefixes = {d.rstrip("/") for d in pdks.get(name).devices}
        except (KeyError, ValueError):
            continue
        if used & prefixes:
            return name
    return None


def scan(path: Path) -> Source:
    """What can be imported from ``path``."""

    path = Path(path).expanduser()
    lib_file = None
    if path.is_file() and path.name in (LIB_FILE, "fosslab.lib"):
        lib_file = path
    elif path.is_dir():
        cand = config.renamed(path / LIB_FILE)
        if cand.is_file():
            lib_file = cand
    if lib_file is not None:
        ws = Workspace(lib_file.parent, readonly=True)
        libs = [_source_lib(lib.name, lib.path) for lib in ws.own_libraries()]
        return Source(path, "workspace", libs, lib_file, pdk_of_file(lib_file))
    if not path.is_dir():
        raise FileNotFoundError(f"{path}: no such folder")
    if _is_library(path):
        libs = [_source_lib(path.name, path)]
        return Source(path, "folder", libs, None, detect_pdk(libs))
    libs = [_source_lib(d.name, d) for d in sorted(path.iterdir())
            if d.is_dir() and not d.name.startswith(".") and _is_library(d)]
    if not libs:
        raise ValueError(f"{path} is neither a workspace nor holds libraries "
                         "(folders of <cell>/<cell>.sch, .sym, ...)")
    return Source(path, "folder", libs, None, detect_pdk(libs))


def problems(ws: Workspace, src: Source, picks: dict[str, str], how: str) -> list[str]:
    """What stops the import (empty: it can go ahead). ``picks``: source name -> name here."""

    out = []
    other = src.other_pdk(ws)
    if other and how != "copy":
        return [f"the source is for {other} and this workspace for {ws.pdk_name}: "
                "only a copy is possible (its devices must then be replaced)"]
    if how == "include":
        if src.lib_file is None:
            return ["only a workspace (with its fossedalab.lib) can be included"]
        if src.lib_file.resolve() == ws.lib_file.resolve():
            return ["that is this workspace"]
        if any(src.lib_file.resolve() == l.resolve() for l in _included(ws)):
            return ["that workspace is already included"]
        return []        # same names: the libraries here win (see shadowed)
    if not picks:
        return ["choose at least one library"]
    here = {lib.name for lib in ws.libraries()}
    seen: set[str] = set()
    by_name = {l.name: l for l in src.libs}
    for old, new in picks.items():
        try:
            check_name(new, "library name")
        except ValueError as e:
            out.append(str(e))
            continue
        if new in here:
            out.append(f"'{new}' already exists here: import it with another name")
        if new in seen:
            out.append(f"'{new}' is chosen twice")
        seen.add(new)
        lib = by_name.get(old)
        if how == "link" and lib is not None:
            if new != old:
                out.append(f"a linked library keeps its name ({old}): only copies can be renamed")
            if lib.path.resolve().is_relative_to(ws.root.resolve()):
                out.append(f"{old} is already inside this workspace")
        if how == "copy" and new not in here and (ws.root / "libs" / new).exists():
            out.append(f"the folder libs/{new} already exists")
    return out


def _included(ws: Workspace) -> list[Path]:
    out = []
    for raw in ws.lib_file.read_text(errors="replace").splitlines():
        parts = raw.split("#", 1)[0].split()
        if len(parts) >= 2 and parts[0].upper() in ("INCLUDE", "SOFTINCLUDE"):
            p = Path(parts[1]).expanduser()
            out.append(p if p.is_absolute() else ws.lib_file.parent / p)
    return out


def shadowed(ws: Workspace, src: Source) -> list[str]:
    """Included libraries hidden by one of the same name here (e.g. work)."""
    here = {lib.name for lib in ws.libraries() if not lib.included}
    return [l.name for l in src.libs if l.name in here]


def foreign_cells(ws: Workspace, libs: list[str]) -> dict[str, list[str]]:
    """Cells of these libraries (in ``ws``) that instantiate another PDK's devices:
    {library: [cell, ...]}."""

    own = {d.rstrip("/") for d in ws.pdk.devices}
    others = set()
    for name in pdks.names():
        if name != ws.pdk_name:
            try:
                others |= {d.rstrip("/") for d in pdks.get(name).devices}
            except (KeyError, ValueError):
                pass
    others -= own
    out: dict[str, list[str]] = {}
    for lib in libs:
        d = ws.library(lib).path
        for cell in sorted(c.name for c in d.iterdir() if c.is_dir()):
            if _uses(d / cell) & others:
                out.setdefault(lib, []).append(cell)
    return out


def missing(ws: Workspace, src: Source, picks: dict[str, str]) -> dict[str, set[str]]:
    """Libraries the chosen ones use that are neither chosen nor here
    (nor a PDK / xschem library): imported alone they would show missing symbols."""

    here = {lib.name for lib in ws.libraries()}
    src_names = {l.name for l in src.libs}
    out: dict[str, set[str]] = {}
    for l in src.libs:
        if l.name in picks:
            need = {u for u in l.uses if u in src_names and u not in picks and u not in here}
            if need:
                out[l.name] = need
    return out


def _rewrite(root: Path, renames: dict[str, str]) -> None:
    """Point the references of a copied library at the renamed libraries."""

    if not renames:
        return
    pat = re.compile(r"^(C \{)(" + "|".join(map(re.escape, renames)) + r")/", re.M)
    for f in list(root.rglob("*.sch")) + list(root.rglob("*.sym")):
        text = f.read_text(errors="replace")
        new = pat.sub(lambda m: m.group(1) + renames[m.group(2)] + "/", text)
        if new != text:
            f.write_text(new)
    for f in root.rglob("*.simenv.json"):
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        views = data.get("views")
        if isinstance(views, dict):
            fixed = {}
            for key, v in views.items():
                lib, _, cell = key.partition("/")
                fixed[f"{renames.get(lib, lib)}/{cell}" if cell else key] = v
            if fixed != views:
                data["views"] = fixed
                f.write_text(json.dumps(data, indent=2) + "\n")


def run(ws: Workspace, src: Source, picks: dict[str, str], how: str = "copy") -> list[str]:
    """Import; returns the names of the libraries added here."""

    if ws.readonly:
        raise PermissionError("read-only workspace")
    errs = problems(ws, src, picks, how)
    if errs:
        raise ValueError("; ".join(errs))
    by_name = {l.name: l for l in src.libs}
    if how == "include":
        with ws.lib_file.open("a") as f:
            f.write(f"INCLUDE {src.lib_file.resolve()}\n")
        return [l.name for l in src.libs]
    added = []
    if how == "link":
        with ws.lib_file.open("a") as f:
            for old in picks:
                p = by_name[old].path.resolve()
                ro = "" if os.access(p, os.W_OK) else " ro"
                f.write(f"DEFINE {old} {p}{ro}\n")
                added.append(old)
        return added
    renames = {old: new for old, new in picks.items() if new != old}
    skip = [".git", "__pycache__", "*.raw"]
    if src.other_pdk(ws):
        skip.append("*.gds")            # another PDK's layers: a layout must be drawn again
    for old, new in picks.items():
        dst = ws.root / "libs" / new
        shutil.copytree(by_name[old].path, dst, symlinks=True, ignore=shutil.ignore_patterns(*skip))
        _rewrite(dst, renames)
        with ws.lib_file.open("a") as f:
            f.write(f"DEFINE {new} libs/{new}\n")
        added.append(new)
    return added


# --- workspaces -----------------------------------------------------------------------

def check_new_workspace(folder: Path) -> list[str]:
    folder = Path(folder).expanduser()
    out = []
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        out.append(f"{folder} exists and is not empty")
    parent = folder.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not os.access(parent, os.W_OK):
        out.append(f"you cannot write in {parent}")
    for c in config.courses():
        from .course import workspace_of
        if folder.resolve() == Path(workspace_of(c, Path.home())).resolve():
            out.append(f"{folder} is the workspace of course {c}")
    return out


def outside_home(folder: Path) -> bool:
    """Folders outside the home may not be visible to the tools' container."""
    try:
        return not Path(folder).expanduser().resolve().is_relative_to(Path.home().resolve())
    except OSError:
        return True


def create_workspace(folder: Path, pdk: str | None = None) -> Workspace:
    errs = check_new_workspace(folder)
    if errs:
        raise ValueError("; ".join(errs))
    ws = Workspace(Path(folder).expanduser())
    ws.init(pdk=pdk)
    return ws


# --- recent workspaces (preferences) ---------------------------------------------------

MAX_RECENT = 8


def recent() -> list[Path]:
    out = []
    for p in config.prefs().get("recent_workspaces", []):
        path = Path(p)
        if Workspace(path).exists() and path not in out:
            out.append(path)
    return out


def remember(ws: Workspace) -> None:
    """The workspace now open: first in the recent list, and opened next time."""

    root = str(ws.root)
    lst = [root] + [p for p in config.prefs().get("recent_workspaces", []) if p != root]
    config.save_pref("recent_workspaces", lst[:MAX_RECENT])
    config.save_pref("workspace", root)
