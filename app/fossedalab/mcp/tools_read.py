"""Read tools: the workspace, its cells, a schematic's hierarchy, a view's text, a testbench's setup."""

from __future__ import annotations

from pathlib import Path

from .. import analyses as an, hierarchy, pdks, simenv
from ..workspace import Workspace, fmt_time
from .protocol import Tool, ToolError

BINARY = {"layout", "osdi"}          # views with no text to show
MAX_CELLS = 400
LIB = {"type": "string", "description": "library name (see workspace_info)"}
CELL = {"type": "string", "description": "cell name (see list_cells)"}


def _lib(ws: Workspace, name: str):
    try:
        return ws.library(name)
    except KeyError:
        raise ToolError(f"no library '{name}' in this workspace (libraries: "
                        f"{', '.join(l.name for l in ws.libraries())})")


def _cell(ws: Workspace, lib: str, cell: str):
    L = _lib(ws, lib)
    if cell not in ws.cells(L):
        raise ToolError(f"no cell '{cell}' in library {lib}")
    return L


def _status(ws: Workspace, lib: str, cell: str) -> dict:
    return {f: {"status": r.get("status", ""), "summary": r.get("summary", ""),
                "time": fmt_time(r.get("time", 0))}
            for f, r in ws.status(lib, cell).results.items()}


def _inside(path: Path, roots: list[Path]) -> bool:
    p = path.resolve()
    for r in roots:
        try:
            p.relative_to(r.resolve())
            return True
        except ValueError:
            continue
    return False


def register(server, ctx) -> None:
    """``ctx`` has .ws (Workspace) and .flags (dict)."""

    ws: Workspace = ctx.ws

    def workspace_info() -> dict:
        libs = []
        defined = {L.name for L in ws.libraries(include_pdk=False)}
        for L in ws.libraries():
            kind = "pdk" if L.name not in defined else ("included" if L.included else "own")
            libs.append({"name": L.name, "kind": kind, "readonly": L.readonly,
                         **({"description": L.description} if L.description else {})})
        try:
            pdk = pdks.describe(ws.pdk)
        except (KeyError, ValueError) as e:
            pdk = f"not described here ({e})"
        return {"workspace": str(ws.root), "pdk": ws.pdk_name, "pdk_description": pdk,
                "readonly": ws.readonly, "libraries": libs,
                "server": {"can_edit": ctx.flags.get("allow_edit", False),
                           "can_delete": ctx.flags.get("allow_destructive", False)},
                "record": ctx.notice}

    server.add(Tool("workspace_info",
                    "The workspace: its folder, its PDK (fixed per workspace), its libraries (own, included "
                    "from other workspaces, and the PDK's), and what this server may do. Start here.",
                    workspace_info))

    def list_cells(lib: str, match: str = "") -> dict:
        L = _lib(ws, lib)
        names = [c for c in ws.cells(L) if match.lower() in c.lower()]
        out = []
        for c in names[:MAX_CELLS]:
            vs = ws.views(L, c)
            out.append({"cell": c,
                        "views": sorted({v.kind for v in vs if not v.derived}),
                        "files": [v.path.name for v in vs if not v.derived and v.cell_in_file is None],
                        "results": sorted({v.kind for v in vs if v.derived}),
                        "status": _status(ws, lib, c) if not L.flat else {}})
        res = {"library": lib, "readonly": L.readonly, "cells": out}
        if len(names) > MAX_CELLS:
            res["truncated"] = f"{len(names)} cells match; showing {MAX_CELLS}. Narrow it with 'match'."
        return res

    server.add(Tool("list_cells",
                    "The cells of a library: their views (schematic, symbol, layout, veriloga...), their files, "
                    "the results the flows made (netlists, extracted views), and the last DRC/LVS/PEX/simulation status.",
                    list_cells,
                    {"lib": LIB, "match": {"type": "string", "description": "only cells whose name contains this"}},
                    ["lib"]))

    def get_hierarchy(lib: str, cell: str, file: str = "") -> dict:
        L = _cell(ws, lib, cell)
        sch = ws.view_path(L, cell, "schematic") if not file else ws.cell_dir(L, cell) / file
        if sch.suffix != ".sch" or not sch.is_file() or not _inside(sch, [ws.cell_dir(L, cell)]):
            raise ToolError(f"{lib}/{cell} has no schematic {sch.name}")
        root = hierarchy.build(ws, sch)
        return {"tree": hierarchy.to_text(root), "instances": hierarchy.flatten_counts(root)}

    server.add(Tool("get_hierarchy",
                    "The design hierarchy under a schematic: which cells it uses, down to the PDK devices, "
                    "and how many times each is used in total.",
                    get_hierarchy,
                    {"lib": LIB, "cell": CELL,
                     "file": {"type": "string", "description": "another schematic of the cell, e.g. tb_x_tran.sch "
                                                              "(default <cell>.sch)"}},
                    ["lib", "cell"]))

    def list_workspaces():
        from .. import config, libimport
        from ..course import workspace_of
        seen, out = set(), []

        def add(p: Path, why: str) -> None:
            try:
                r = Path(p).expanduser().resolve()
            except OSError:
                return
            if r in seen:
                return
            seen.add(r)
            w = Workspace(r, readonly=True)
            if not w.exists():
                return
            try:
                libs = [l.name for l in w.own_libraries()]
                pdk = w.pdk_name
            except (OSError, ValueError, KeyError):
                libs, pdk = [], "?"
            out.append({"path": str(r), "why": why, "pdk": pdk, "libraries": libs,
                        "this one": r == ws.root.resolve()})
        add(ws.root, "this workspace")
        for c in config.courses():
            add(workspace_of(c, Path.home()), f"course {c}")
        for p in libimport.recent():
            add(p, "opened recently")
        return {"workspaces": out,
                "note": "copy_library / move_library (with --allow-edit) take a library to one of these "
                        "with the same PDK."}

    server.add(Tool("list_workspaces",
                    "The person's FOSSEDAlab workspaces this server knows of (this one, their courses', the "
                    "recently opened ones), each with its PDK and own libraries.",
                    list_workspaces, {}, []))

    def read_view(lib: str, cell: str, view: str = "schematic", file: str = "",
                  offset: int = 0, max_chars: int = 60000) -> dict:
        L = _cell(ws, lib, cell)
        vs = [v for v in ws.views(L, cell) if v.kind == view]
        if file:
            vs = [v for v in vs if v.path.name == file]
        if not vs:
            have = sorted({f"{v.kind} ({v.path.name})" for v in ws.views(L, cell)})
            raise ToolError(f"{lib}/{cell} has no {view} view{' ' + file if file else ''}. It has: {', '.join(have)}")
        v = vs[0]
        if view in BINARY:
            raise ToolError(f"the {view} view is a binary file ({v.path.name}): it has no text to read. "
                            "Use the flows (DRC, LVS) or open it in KLayout.")
        roots = [ws.root, ws.run_root] + [l.path for l in ws.libraries()] + list(L.extra_dirs)
        if not _inside(v.path, roots):
            raise ToolError(f"{v.path} is outside the workspace and its libraries")
        txt = v.path.read_text(errors="replace")
        max_chars = max(1000, min(max_chars, 200000))
        part = txt[offset:offset + max_chars]
        res = {"file": v.path.name, "kind": v.kind, "derived": v.derived, "size": len(txt),
               "offset": offset, "text": part}
        if offset + max_chars < len(txt):
            res["next_offset"] = offset + max_chars
        if len(vs) > 1 and not file:
            res["other_files"] = [x.path.name for x in vs[1:]]
        return res

    server.add(Tool("read_view",
                    "The text of a view: schematic (.sch), symbol, Verilog-A, SPICE, notes, or a result the flows "
                    "made (netlist, lvs_netlist, extracted, pex). Long files come in parts (offset, next_offset).",
                    read_view,
                    {"lib": LIB, "cell": CELL,
                     "view": {"type": "string", "enum": ["schematic", "symbol", "veriloga", "verilog", "spice",
                                                         "notes", "magic", "netlist", "lvs_netlist", "extracted", "pex"],
                              "description": "default schematic"},
                     "file": {"type": "string", "description": "which file, when the cell has several of that view "
                                                              "(e.g. tb_opamp_tran.sch)"},
                     "offset": {"type": "integer", "description": "first character (default 0)"},
                     "max_chars": {"type": "integer", "description": "at most this many characters (default 60000)"}},
                    ["lib", "cell"]))

    def get_setup(lib: str, cell: str, setup: str = "") -> dict:
        _cell(ws, lib, cell)
        try:
            s = simenv.Setup.load(ws, lib, cell, setup)
        except Exception as e:
            raise ToolError(str(e))
        d = s.to_json()
        sch_text = s.schematic_text(ws, lib, cell)
        d["analyses"] = [a.to_json() for a in (an.sync(s.analyses, sch_text) if sch_text else s.analyses)]
        d["analyses_changed_here"] = an.changed(s.analyses)
        saved = simenv.Setup.path(ws, lib, cell, setup).is_file()
        return {"testbench": f"{lib}/{cell}", "setup": setup or "(default)",
                "setups": [n or "(default)" for n in simenv.Setup.names(ws, lib, cell)],
                "saved": saved,
                **({} if saved else {"note": "never saved: these are the defaults (the schematic's "
                                             "variables and the PDK's corners)"}),
                **d}

    server.add(Tool("get_setup",
                    "A testbench's Simulation Environment setup: design variables, analyses (the testbench's, "
                    "with this setup's changes), outputs with their specs, corners, Monte Carlo, parametric sweep, "
                    "and which view of each cell is simulated.",
                    get_setup,
                    {"lib": LIB, "cell": {"type": "string", "description": "the testbench cell"},
                     "setup": {"type": "string", "description": "a named setup (default: the default setup)"}},
                    ["lib", "cell"]))
