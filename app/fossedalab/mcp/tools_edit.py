"""Change tools (step 4), only with ``fossedalab mcp --allow-edit``.

Every change goes through undo.Undo (a copy first, undo_last puts it back),
is written into the record, and asks a running Library Manager to refresh.
Deleting and renaming need ``--allow-destructive`` as well.

copy_library / move_library take libraries to another of the person's workspaces.
Cautions: the target must be a workspace with the same PDK, inside the home, that
the user can write; names must be free there; libraries the copied ones use must
go along (or the person says to leave them); the target's record gets a line too;
a move also needs --allow-destructive, takes only libraries whose folder is inside
this workspace, and refuses while other libraries here still use them. Both are
undone by undo_last, in both workspaces.
"""

from __future__ import annotations

from pathlib import Path

import os

from .. import analyses as an, ipc, libimport, simenv, templates
from ..workspace import KIND_BY_NAME, Workspace, check_name
from .protocol import Tool, ToolError
from .tools_read import CELL, LIB, _cell, _lib
from .tools_run import SETUP
from . import record
from .undo import Undo

OUTPUT_FIELDS = set(simenv.Output.__dataclass_fields__)
MC_FIELDS = set(simenv.MonteCarlo.__dataclass_fields__)
NEW_VIEWS = [k.name for k in KIND_BY_NAME.values() if k.creatable]


def register(server, ctx, destructive: bool) -> None:
    ws: Workspace = ctx.ws
    undo = Undo(ws.setup_dir / "mcp-undo")

    def own_lib(name: str):
        L = _lib(ws, name)
        defined = {l.name: l for l in ws.libraries(include_pdk=False)}
        if name not in defined or defined[name].included:
            raise ToolError(f"library {name} is not one of this workspace's own libraries (PDK or included "
                            "from another workspace): it cannot be changed here")
        if L.readonly or ws.readonly:
            raise ToolError(f"library {name} is read only")
        return L

    def rel(p) -> str:
        try:
            return str(Path(p).resolve().relative_to(ws.root.resolve()))
        except ValueError:
            return str(p)

    def changed(tool: str, entry: dict, extra: dict | None = None) -> dict:
        files = [rel(p) for p in entry.get("changed", [])]
        if ctx.record:
            ctx.record.write("change", tool=tool, what=entry["what"], undo=entry["n"], files=files)
        ipc.send({"cmd": "refresh", "ws": str(ws.root)})  # a running Library Manager shows it
        return {"done": entry["what"], "changed": files, "undo": "undo_last puts it back", **(extra or {})}

    def do(tool: str, what: str, paths: list[Path], func):
        try:
            with undo.change(tool, what, paths) as entry:
                result = func()
        except ToolError:
            raise
        except (ValueError, KeyError, PermissionError, FileExistsError, FileNotFoundError) as e:
            raise ToolError(f"{what}: {e.args[0] if e.args else e}")
        return changed(tool, entry, result if isinstance(result, dict) else None)

    # --- the Simulation Environment's setup ---------------------------------------------

    def update_setup(lib: str, cell: str, setup: str = "", variables: dict | None = None,
                     outputs: list | None = None, corners: list | None = None, montecarlo: dict | None = None,
                     sweep: dict | None = None, analyses: list | None = None, wave: str | None = None):
        own_lib(lib)
        _cell(ws, lib, cell)
        try:
            s = simenv.Setup.load(ws, lib, cell, setup)
        except Exception as e:
            raise ToolError(str(e))
        notes = []
        if variables:
            for k, v in variables.items():
                if v is None:
                    s.variables.pop(k, None)
                else:
                    s.variables[k] = str(v)
        if outputs:
            by = {o.name: o for o in s.outputs}
            for o in outputs:
                if not isinstance(o, dict) or not o.get("name"):
                    raise ToolError("each output needs a 'name'")
                if o.get("remove"):
                    by.pop(o["name"], None)
                    continue
                bad = set(o) - OUTPUT_FIELDS
                if bad:
                    raise ToolError(f"output fields: {', '.join(sorted(OUTPUT_FIELDS))} (not {', '.join(sorted(bad))})")
                old = by.get(o["name"])
                fields = {**(old.__dict__ if old else {}), **o}
                by[o["name"]] = simenv.Output(**fields)
            s.outputs = list(by.values())
        if corners:
            fams = {f.name: f for f in simenv.families(ws.pdk)}
            by = {c.name: c for c in s.corners}
            for c in corners:
                if not isinstance(c, dict) or not c.get("name"):
                    raise ToolError("each corner needs a 'name'")
                if c.get("remove"):
                    by.pop(c["name"], None)
                    continue
                old = by[c["name"]].to_json() if c["name"] in by else {}
                new = simenv.Corner.from_json({**old, **c})
                for fam, sec in new.sections.items():
                    if fam not in fams or sec not in fams[fam].sections:
                        raise ToolError(f"corner {new.name}: '{fam}: {sec}' is not a model section of {ws.pdk_name} "
                                        f"(families: " + "; ".join(f"{n}: {', '.join(f.sections)}"
                                                                   for n, f in fams.items()) + ")")
                by[new.name] = new
            s.corners = list(by.values())
        if montecarlo:
            bad = set(montecarlo) - MC_FIELDS
            if bad:
                raise ToolError(f"montecarlo fields: {', '.join(sorted(MC_FIELDS))}")
            allowed = simenv.variations(ws.pdk)
            if "variation" in montecarlo and montecarlo["variation"] not in allowed:
                raise ToolError(f"variation: one of {', '.join(allowed) or '(none in this PDK)'}")
            for k, v in montecarlo.items():
                setattr(s.montecarlo, k, type(getattr(s.montecarlo, k))(v))
        if sweep is not None:
            s.sweep = an.Sweep.from_json(sweep)
            if s.sweep.active():
                try:
                    s.sweep.points()
                except ValueError as e:
                    raise ToolError(f"sweep: {e}")
        if analyses is not None:
            items = [an.Analysis.from_json(a) for a in analyses]
            errs = [e for a in items if a.enabled for e in a.errors()]
            if errs:
                raise ToolError("analyses: " + "; ".join(errs))
            sch_text = s.schematic_text(ws, lib, cell)
            s.analyses = an.sync(items, sch_text) if sch_text else items
            notes.append("the testbench's .control block is not rewritten: only the changed commands are "
                         "replaced when it runs, and its measurements still run")
        if wave is not None:
            s.wave = wave
        path = simenv.Setup.path(ws, lib, cell, setup)
        what = f"setup {'(default)' if not setup else setup} of {lib}/{cell}"
        return do("update_setup", what, [path],
                  lambda: (s.save(ws, lib, cell), {"notes": notes} if notes else {})[1])

    server.add(Tool("update_setup",
                    "Change a testbench's Simulation Environment setup and save it (as 'Save setup'). Only the "
                    "parts given change. variables: {name: value, or null to remove}. outputs and corners: "
                    "objects matched by name (fields given are changed; {'name': x, 'remove': true} removes). "
                    "montecarlo: {runs, variation, seed, jobs}. sweep: {vars: [{name, mode, values|start, stop, "
                    "n, enabled}], corners}. analyses: the full list, as get_setup shows it. wave: the waveform to "
                    "draw, e.g. 'vdb(out)'.",
                    update_setup,
                    {"lib": LIB, "cell": {"type": "string", "description": "the testbench cell"}, "setup": SETUP,
                     "variables": {"type": "object"}, "outputs": {"type": "array", "items": {"type": "object"}},
                     "corners": {"type": "array", "items": {"type": "object"}}, "montecarlo": {"type": "object"},
                     "sweep": {"type": "object"}, "analyses": {"type": "array", "items": {"type": "object"}},
                     "wave": {"type": "string"}},
                    ["lib", "cell"], read_only=False))

    # --- libraries, cells, views -----------------------------------------------------------

    def new_library(name: str):
        try:
            name_ = check_name(name, "library name")
        except ValueError as e:
            raise ToolError(str(e))
        return do("new_library", f"new library {name_}", [ws.lib_file, ws.root / "libs" / name_],
                  lambda: ws.add_library(name_) and None)

    def new_cell(lib: str, cell: str, views: list | None = None):
        L = own_lib(lib)
        for v in views or []:
            if v not in NEW_VIEWS:
                raise ToolError(f"view '{v}': one of {', '.join(NEW_VIEWS)}")

        def go():
            ws.new_cell(lib, cell)
            for v in views or []:
                templates.create_view(ws, lib, cell, v)
        return do("new_cell", f"new cell {lib}/{cell}", [L.path / cell], go)

    def new_view(lib: str, cell: str, kind: str):
        own_lib(lib)
        _cell(ws, lib, cell)
        if kind not in NEW_VIEWS:
            raise ToolError(f"view '{kind}': one of {', '.join(NEW_VIEWS)}")
        return do("new_view", f"new {kind} view of {lib}/{cell}", [ws.view_path(lib, cell, kind)],
                  lambda: templates.create_view(ws, lib, cell, kind) and None)

    def update_symbol(lib: str, cell: str):
        own_lib(lib)
        _cell(ws, lib, cell)
        sym = ws.view_path(lib, cell, "symbol")
        return do("update_symbol", f"symbol of {lib}/{cell} from the schematic's pins",
                  [sym, sym.with_suffix(".sym.bak")], lambda: templates.update_symbol(ws, lib, cell) and None)

    def new_testbench(lib: str, cell: str, name: str = ""):
        L = own_lib(lib)
        _cell(ws, lib, cell)
        tb = name or f"tb_{cell}"
        return do("new_testbench", f"new testbench {lib}/{tb} for {cell}", [L.path / tb],
                  lambda: templates.create_testbench(ws, lib, cell, tb) and None)

    def install_example(lib: str = "opamp_tut", with_layout: bool = True, supervisor: bool = False):
        from ..examples import opamp
        existing = {l.name: l for l in ws.libraries()}
        if lib in existing:
            raise ToolError(f"library {lib} exists already: pick another name (lib)")
        if supervisor and ctx.student:
            raise ToolError("the supervisor's example has the tutorial's walkthroughs done: it is for teachers. "
                            "Students do them by hand (install_example without supervisor)")
        path = ws.root / "libs" / lib
        build = opamp.build_supervisor if supervisor else opamp.build

        def go():
            return {"steps": build(ws, lib, with_layout=with_layout)}
        return do("install_example", f"the tutorial's op-amp{' (supervisor)' if supervisor else ''} as library {lib}",
                  [ws.lib_file, path, ws.root / "projects"], go)

    server.add(Tool("new_library", "Make a new library in the workspace (File > New library...).",
                    new_library, {"name": {"type": "string"}}, ["name"], read_only=False))
    server.add(Tool("new_cell", "Make a new cell, optionally with empty views from templates (File > New cell...).",
                    new_cell, {"lib": LIB, "cell": {"type": "string", "description": "the new cell's name"},
                               "views": {"type": "array", "items": {"type": "string", "enum": NEW_VIEWS}}},
                    ["lib", "cell"], read_only=False))
    server.add(Tool("new_view", "Add a view to a cell from its template (Cell > New view): an empty schematic, a "
                                "symbol from the schematic's pins, a Verilog-A or SPICE skeleton, notes...",
                    new_view, {"lib": LIB, "cell": CELL, "kind": {"type": "string", "enum": NEW_VIEWS}},
                    ["lib", "cell", "kind"], read_only=False))
    server.add(Tool("update_symbol", "Create or update a cell's symbol from its schematic's pins "
                                     "(Cell > Create/update symbol from schematic pins).",
                    update_symbol, {"lib": LIB, "cell": CELL}, ["lib", "cell"], read_only=False))
    server.add(Tool("new_testbench", "A new testbench cell tb_<cell> with the cell's symbol, the PDK's models and an "
                                     "ngspice block to fill in (Cell > New testbench for this cell...).",
                    new_testbench, {"lib": LIB, "cell": CELL,
                                    "name": {"type": "string", "description": "default tb_<cell>"}},
                    ["lib", "cell"], read_only=False))
    server.add(Tool("install_example", "Install the tutorial's op-amp (schematics, layout, testbenches, setups, "
                                       "projects) as a new library, for this workspace's PDK. Never the exercise's "
                                       "solution.",
                    install_example, {"lib": {"type": "string", "description": "library name (default opamp_tut)"},
                                      "with_layout": {"type": "boolean"},
                                      "supervisor": {"type": "boolean",
                                                     "description": "teachers only: also the end state of the "
                                                                    "tutorial's walkthroughs (chapters 8b, 10, 13), "
                                                                    "as the tutorial's own workspace has it"}},
                    [], read_only=False))

    # --- undo ------------------------------------------------------------------------------

    def undo_last():
        try:
            entry = undo.undo_last()
        except LookupError as e:
            raise ToolError(str(e))
        except RuntimeError as e:
            raise ToolError(str(e))
        if ctx.record:
            ctx.record.write("undo", what=entry["what"], undo=entry["n"])
        ipc.send({"cmd": "refresh", "ws": str(ws.root)})
        return {"undone": entry["what"], "made": entry["time"],
                "restored": [rel(it["path"]) for it in entry["items"]]}

    def _target(to_workspace: str) -> Workspace:
        dst = Path(to_workspace).expanduser()
        if not dst.is_dir():
            raise ToolError(f"{to_workspace}: no such folder (list_workspaces shows the person's workspaces)")
        dst = dst.resolve()
        tw = Workspace(dst)
        if not tw.exists():
            raise ToolError(f"{dst} is not a FOSSEDAlab workspace (it has no fossedalab.lib)")
        if dst == ws.root.resolve():
            raise ToolError("that is this workspace: to copy a cell inside it, use the Library Manager "
                            "(Cell > Copy cell...)")
        if libimport.outside_home(dst):
            raise ToolError(f"{dst} is outside the home folder: libraries go only to the person's own workspaces")
        if not (os.access(dst, os.W_OK) and os.access(tw.lib_file, os.W_OK)):
            raise ToolError(f"{dst} cannot be written by this user (a teacher's or another person's workspace?)")
        if tw.pdk_name != ws.pdk_name:
            raise ToolError(f"{dst} is for {tw.pdk_name} and this workspace for {ws.pdk_name}: a library moves "
                            "only between workspaces of the same PDK. For another PDK the person imports it "
                            "(File > Import libraries...) and replaces its devices (Tools > Replace devices...)")
        return tw

    def _transfer(tool: str, libs: list, to_workspace: str, rename: dict | None, leave_missing: bool,
                  move: bool):
        if not libs:
            raise ToolError(f"{tool}: name at least one library")
        for name in libs:
            own_lib(name)
        tw = _target(to_workspace)
        src = libimport.scan(ws.root)
        rename = rename or {}
        bad = [k for k in rename if k not in libs]
        if bad:
            raise ToolError(f"{tool}: rename names libraries that are not being copied: {', '.join(bad)}")
        picks = {name: str(rename.get(name, name)) for name in libs}
        errs = libimport.problems(tw, src, picks, "copy")
        if errs:
            raise ToolError(f"{tool}: " + "; ".join(errs))
        need = libimport.missing(tw, src, picks)
        if need and not leave_missing:
            raise ToolError(f"{tool}: " + "; ".join(f"{k} uses {', '.join(sorted(v))}" for k, v in need.items())
                            + f", which {tw.root} does not have. Add them to libs, or say leave_missing=true "
                              "(their symbols will then be missing there).")
        if move:
            for name in libs:
                L = ws.library(name)
                if not L.path.resolve().is_relative_to(ws.root.resolve()):
                    raise ToolError(f"{name} lives outside this workspace ({L.path}): it is linked, not owned; "
                                    "copy it instead")
            users = {}
            for other in ws.own_libraries():
                if other.name in libs or not other.path.is_dir():
                    continue
                used = libimport._uses(other.path) & set(libs)
                if used:
                    users[other.name] = used
            if users:
                raise ToolError(f"{tool}: " + "; ".join(f"{k} here uses {', '.join(sorted(v))}"
                                                        for k, v in users.items())
                                + ". Moving would break it: copy instead, or move those too.")
        paths = [tw.lib_file] + [tw.root / "libs" / picks[n] for n in libs]
        if move:
            paths += [ws.lib_file] + [ws.library(n).path for n in libs]
        verb = "move" if move else "copy"
        what = (f"{verb} {', '.join(f'{n}' + (f' as {picks[n]}' if picks[n] != n else '') for n in libs)} "
                f"to {tw.root}")

        def body():
            added = libimport.run(tw, src, picks, "copy")
            if move:
                for n in libs:
                    ws.remove_library(n, delete_files=True)
            try:                    # the other workspace's record says it too
                r = record.Record(tw.root)
                if not r.writable():
                    r.write("session", user=os.environ.get("USER", ""), client=ctx.client, flags=ctx.flags,
                            courses=record.my_courses(), from_workspace=str(ws.root))
                    r.write("change", tool=tool, what=what, files=[f"libs/{a}" for a in added],
                            undo=f"from {ws.root}")
            except OSError:
                pass
            ipc.send({"cmd": "refresh", "ws": str(tw.root)})      # a manager showing the other one
            return {"to": str(tw.root), "libraries there": added,
                    "next": "open that workspace in the Library Manager (File > Open workspace...) to see them"
                            + ("; undo_last (here) brings them back" if move else "")}
        return do(tool, what, paths, body)

    def copy_library(libs: list, to_workspace: str, rename: dict | None = None, leave_missing: bool = False):
        return _transfer("copy_library", libs, to_workspace, rename, leave_missing, move=False)

    TRANSFER = {"libs": {"type": "array", "items": {"type": "string"},
                         "description": "this workspace's libraries to take (with the ones they use)"},
                "to_workspace": {"type": "string",
                                 "description": "the other workspace's folder (list_workspaces shows them)"},
                "rename": {"type": "object", "description": "new names there, {old: new}, for names taken there"},
                "leave_missing": {"type": "boolean",
                                  "description": "go ahead although a library they use is not taken along"}}
    server.add(Tool("copy_library",
                    "Copy libraries of this workspace into another of the person's workspaces (same PDK), as "
                    "File > Import libraries... does from the other side. References between the copied libraries "
                    "follow a rename. undo_last removes the copy.",
                    copy_library, TRANSFER, ["libs", "to_workspace"], read_only=False))

    server.add(Tool("undo_last",
                    "Undo the assistant's last change in this workspace (also from an earlier session). Refuses, "
                    "changing nothing, if those files were changed since by someone else.",
                    undo_last, {}, [], read_only=False))

    if not destructive:
        return do

    def move_library(libs: list, to_workspace: str, rename: dict | None = None, leave_missing: bool = False):
        return _transfer("move_library", libs, to_workspace, rename, leave_missing, move=True)

    server.add(Tool("move_library",
                    "Move libraries of this workspace to another of the person's workspaces (same PDK): copied "
                    "there, then removed here (files too). Refuses while other libraries here use them. "
                    "undo_last (here) puts both workspaces back.",
                    move_library, TRANSFER, ["libs", "to_workspace"], read_only=False, destructive=True))

    def delete_cell(lib: str, cell: str):
        L = own_lib(lib)
        _cell(ws, lib, cell)
        return do("delete_cell", f"delete cell {lib}/{cell}", [L.path / cell],
                  lambda: ws.delete_cell(lib, cell))

    def rename_cell(lib: str, cell: str, new_name: str):
        L = own_lib(lib)
        _cell(ws, lib, cell)
        try:
            check_name(new_name, "cell name")
        except ValueError as e:
            raise ToolError(str(e))
        old_ref = f"{lib}/{cell}/{cell}.sym"
        users = [sch for l in ws.libraries(include_pdk=False) if not l.readonly and not l.included
                 for sch in Path(l.path).rglob("*.sch") if old_ref in sch.read_text(errors="replace")]
        return do("rename_cell", f"rename {lib}/{cell} to {new_name}", [L.path / cell, L.path / new_name, *users],
                  lambda: ws.rename_cell(lib, cell, new_name) and None)

    server.add(Tool("delete_cell", "Delete a cell and its results (Cell > Delete cell). undo_last brings back its "
                                   "views (not its old results).",
                    delete_cell, {"lib": LIB, "cell": CELL}, ["lib", "cell"], read_only=False, destructive=True))
    server.add(Tool("rename_cell", "Rename a cell and update every schematic that uses it (Cell > Rename cell...).",
                    rename_cell, {"lib": LIB, "cell": CELL, "new_name": {"type": "string"}},
                    ["lib", "cell", "new_name"], read_only=False, destructive=True))
    return do
