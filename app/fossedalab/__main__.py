"""fossedalab command line. ``fossedalab`` alone starts the Library Manager.

Every action of the GUI is also a command, which is how the FOSSEDAlab menus
inside xschem and KLayout work, e.g.

    fossedalab open --file ~/fossedalab/libs/work/opamp/opamp.sch --view layout
    fossedalab lvs work opamp --show
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__, simenv, config, flows, hierarchy, ipc, templates, tools, verbose
from .workspace import KIND_BY_NAME, VIEW_KINDS, Workspace, fmt_time


def workspace_from_env(path: str | None = None) -> Workspace:
    root = Path(path).expanduser() if path else config.default_workspace()
    run_root = os.environ.get("FOSSEDALAB_RUN_ROOT")
    readonly = root.exists() and not os.access(root, os.W_OK)
    return Workspace(root, readonly=readonly, run_root=Path(run_root) if run_root else None)


def _target(ws: Workspace, args) -> tuple[str, str]:
    """(lib, cell) from --file or from the LIB CELL arguments."""

    if getattr(args, "file", None):
        loc = ws.locate(Path(args.file))
        if loc is None:
            sys.exit(f"fossedalab: {args.file} is not in a library of workspace {ws.root}")
        return loc[0].name, loc[1]
    if not args.lib or not args.cell:
        sys.exit("fossedalab: give LIB CELL or --file FILE")
    return args.lib, args.cell


def _add_target(p: argparse.ArgumentParser) -> None:
    p.add_argument("lib", nargs="?")
    p.add_argument("cell", nargs="?")
    p.add_argument("--file", help="a file of the cell (any view)")


# --- commands --------------------------------------------------------------------

def cmd_gui(ws: Workspace, args) -> int:
    from .gui.app import run_gui

    select = None
    if args.select and "/" in args.select:
        select = tuple(args.select.split("/", 1))
    return run_gui(ws, supervisor=args.supervisor, select=select)


def cmd_init(ws: Workspace, args) -> int:
    ws.init(pdk=args.pdk)
    tools.xschem_setup(ws)
    tools.ensure_user_xschemrc(ws)
    print(f"workspace ready: {ws.root}   (PDK {ws.pdk_name})")
    return 0


def cmd_pdks(ws: Workspace, args) -> int:
    from . import pdks
    here = ws.pdk_name if ws.exists() else ""
    for name in pdks.names():
        try:
            p = pdks.get(name)
            line = pdks.describe(p) + ("" if p.root.is_dir() else f"   (not installed: {p.root})")
        except ValueError as e:
            line = f"error: {e}"
        print(f"{'*' if name == here else ' '} {name:18s} {line}")
    if here:
        print(f"(* this workspace's PDK: {ws.root})")
    return 0


def cmd_libs(ws: Workspace, args) -> int:
    for lib in ws.libraries():
        flag = " (read only)" if lib.readonly else ""
        print(f"{lib.name:20s} {lib.path}{flag}")
    return 0


def cmd_cells(ws: Workspace, args) -> int:
    for c in ws.cells(args.lib):
        views = ", ".join(v.kind for v in ws.views(args.lib, c) if not v.derived)
        st = ws.status(args.lib, c)
        flags = " ".join(f"{f}:{st.get(f)}" for f in ("drc", "lvs", "pex", "sim") if st.get(f))
        print(f"{c:24s} {views:40s} {flags}")
    return 0


def cmd_new_lib(ws: Workspace, args) -> int:
    lib = ws.add_library(args.name, Path(args.path) if args.path else None)
    print(f"library {lib.name} -> {lib.path}")
    _notify_refresh()
    return 0


def cmd_import_lib(ws: Workspace, args) -> int:
    from . import libimport
    src = libimport.scan(Path(args.source))
    names = [l.name for l in src.libs]
    if args.list:
        print(f"{src.kind}: {src.path}")
        for l in src.libs:
            uses = f"   uses {', '.join(sorted(l.uses))}" if l.uses else ""
            print(f"  {l.name:20s} {l.cells:4d} cells   {l.path}{uses}")
        return 0
    how = "include" if args.include else "link" if args.link else "copy"
    chosen = args.libs or ([] if how == "include" else names)
    unknown = [n for n in chosen if n not in names]
    if unknown:
        raise ValueError(f"no library {', '.join(unknown)} in {src.path} (it has: {', '.join(names)})")
    if args.as_ and len(chosen) != 1:
        raise ValueError("--as needs exactly one library")
    picks = {n: (args.as_ if args.as_ else n) for n in chosen}
    for lib, need in libimport.missing(ws, src, picks).items():
        print(f"warning: {lib} uses {', '.join(sorted(need))}, not imported", file=sys.stderr)
    added = libimport.run(ws, src, picks, how)
    print(f"{how}: " + ", ".join(added))
    tools.xschem_setup(ws)
    _notify_refresh()
    return 0


def cmd_pdk_detect(ws: Workspace, args) -> int:
    from . import pdkdetect, pdks
    found = pdkdetect.detect(Path(args.folder), name=args.name)
    text = pdkdetect.to_toml(found)
    if not args.save:
        print(text, end="")
        return 0
    name = found.data["name"]
    if name in pdks.names():
        raise ValueError(f"FOSSEDAlab already knows a PDK called {name}: use --name")
    d = pdks.search_dirs()[0]
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.toml").write_text(text)
    print(f"saved {d / (name + '.toml')}: check it, then run  fossedalab selftest --pdk {name}")
    for n in found.notes:
        print(f"  - {n}")
    return 0


def cmd_replace_devices(ws: Workspace, args) -> int:
    from . import replace
    uses = replace.scan(ws, args.libs)
    if not uses:
        print("no device of another PDK in " + ", ".join(args.libs))
        return 0
    rules = {r.old: r for r in replace.propose(ws, uses)}
    for item in args.map or []:
        old, _, new = item.partition("=")
        if old not in rules:
            raise ValueError(f"{old} is not used in these libraries")
        rules[old].new = new
    if args.scale is not None:
        for r in rules.values():
            r.scale = args.scale
    for u in uses:
        r = rules[u.symbol]
        print(f"{u.symbol:36s} x{u.count:<3d} -> {r.new or '(by hand)'}" + (f"  scale {r.scale:g}" if r.new else ""))
    report = replace.apply(ws, args.libs, list(rules.values()), dry_run=args.dry_run)
    print(("would change:" if args.dry_run else "changed:") + f" {len(report)} devices")
    for line in report:
        print("  " + line)
    _notify_refresh()
    return 0


def cmd_new_cell(ws: Workspace, args) -> int:
    ws.new_cell(args.lib, args.cell)
    for kind in [k for k in (args.views or "").split(",") if k]:
        print(templates.create_view(ws, args.lib, args.cell, kind))
    _notify_refresh()
    return 0


def cmd_new_view(ws: Workspace, args) -> int:
    lib, cell = args.lib, args.cell
    p = templates.create_view(ws, lib, cell, args.kind)
    print(p)
    if args.open:
        view = next(v for v in ws.views(lib, cell) if v.path == p)
        tools.open_view(ws, view)
    _notify_refresh()
    return 0


def cmd_open(ws: Workspace, args) -> int:
    lib, cell = _target(ws, args)
    views = [v for v in ws.views(lib, cell) if v.kind == args.view]
    if not views:
        label = KIND_BY_NAME[args.view].label if args.view in KIND_BY_NAME else args.view
        msg = f"{lib}/{cell} has no {label.lower()} view."
        if args.view in KIND_BY_NAME and not ws.library(lib).readonly and _from_tool():
            if _ask_yes_no("FOSSEDAlab", msg + "\nCreate it now?"):
                p = templates.create_view(ws, lib, cell, args.view)
                views = [v for v in ws.views(lib, cell) if v.path == p]
        if not views:
            _message("FOSSEDAlab", msg)
            return 1
    # Prefer the cell's own view (cell.sch over tb_*.sch)
    views.sort(key=lambda v: v.path.stem != cell)
    tools.open_view(ws, views[0], tool=args.tool)
    return 0


def cmd_reveal(ws: Workspace, args) -> int:
    lib, cell = _target(ws, args)
    msg = {"cmd": "reveal", "lib": lib, "cell": cell, "workspace": str(ws.root)}
    if ipc.send(msg):
        return 0
    tools.spawn([sys.executable, "-m", "fossedalab", "gui", "--select", f"{lib}/{cell}"],
                env=tools.ws_env(ws))
    return 0


def cmd_hier(ws: Workspace, args) -> int:
    if args.file and Path(args.file).suffix == ".sch":
        sch = Path(args.file)
    else:
        lib, cell = _target(ws, args)
        sch = ws.view_path(lib, cell, "schematic")
    if not sch.is_file():
        sys.exit(f"fossedalab: no schematic {sch}")
    if args.gui:
        from .gui.app import run_hierarchy

        return run_hierarchy(ws, sch)
    print(hierarchy.to_text(hierarchy.build(ws, sch)))
    return 0


def cmd_symbol(ws: Workspace, args) -> int:
    lib, cell = _target(ws, args)
    p = templates.update_symbol(ws, lib, cell)
    print(f"symbol written: {p}")
    _message("FOSSEDAlab", f"Symbol of {lib}/{cell} created from the schematic's pins.\n\n{p}")
    _notify_refresh()
    return 0


def cmd_testbench(ws: Workspace, args) -> int:
    lib, cell = _target(ws, args)
    sch = templates.create_testbench(ws, lib, cell, args.name)
    print(f"testbench: {sch}")
    if args.open:
        tools.open_xschem(ws, sch)
    _notify_refresh()
    return 0


def cmd_flow(ws: Workspace, args) -> int:
    lib, cell = _target(ws, args)
    kwargs = {}
    if args.flow == "sim":
        if args.file and Path(args.file).suffix == ".sch":
            kwargs["schematic"] = Path(args.file)
        if args.extracted:
            kwargs["use_extracted"] = [c for c in args.extracted.split(",") if c]
        if args.setup:
            kwargs["setup"] = args.setup
    if args.flow == "va" and args.view:
        kwargs["stem"] = args.view
    if args.show:
        from .gui.app import run_flow_window

        return run_flow_window(ws, args.flow, lib, cell, **kwargs)
    res = flows.FLOWS[args.flow](ws, lib, cell, **kwargs)
    print(f"\n{args.flow.upper()} {lib}/{cell}: {res.status.upper()}: {res.summary}")
    print(f"run folder: {res.run_dir}")
    return 0 if res.ok else 1


def cmd_simenv(ws: Workspace, args) -> int:
    lib, cell = _target(ws, args)
    from .gui.app import run_simenv

    return run_simenv(ws, lib, cell, args.setup or "")


def cmd_views(ws: Workspace, args) -> int:
    """Show (or set) which view of each cell a testbench's setup simulates."""

    from . import views

    lib, cell = _target(ws, args)
    setup = simenv.Setup.load(ws, lib, cell, args.setup or "")
    for item in args.set or []:
        k, _, view = item.partition("=")
        if "/" not in k:
            k = views.key(lib if ws.cell_dir(lib, k).is_dir() else flows._lib_of(ws, lib, k), k)
        b = setup.bindings().get(k, views.Binding())
        b.view = view or views.SCHEMATIC
        setup.set_binding(k, b)
    if args.set:
        print(f"saved: {setup.save(ws, lib, cell)}")
    bound = setup.bindings()
    sch = ws.view_path(lib, cell, "schematic")
    print(f"setup '{setup.name or 'default'}' of {lib}/{cell} (others: "
          f"{', '.join(n for n in simenv.Setup.names(ws, lib, cell) if n) or 'none'})")
    for cl, cc in views.candidates(ws, sch):
        b = bound.get(views.key(cl, cc), views.Binding())
        avail = ", ".join(v for v, _ in views.choices(ws, cl, cc))
        print(f"  {cl}/{cc}: {b.view}   (available: {avail})")
        for p, v in b.params.items():
            print(f"      {p} = {v}")
    return 0


def cmd_sweep(ws: Workspace, args) -> int:
    """Corners or Monte Carlo from the command line, with the saved setup."""

    lib, cell = _target(ws, args)
    setup = simenv.Setup.load(ws, lib, cell, args.setup or "")
    if args.cmd == "mc":
        if args.runs:
            setup.montecarlo.runs = args.runs
        if args.variation:
            setup.montecarlo.variation = args.variation
        if args.seed is not None:
            setup.montecarlo.seed = args.seed
        rs = simenv.run_montecarlo(ws, lib, cell, setup)
        print(f"\n{'output':16s} {'mean':>12s} {'std':>12s} {'min':>12s} {'max':>12s}")
        for o in rs.outputs:
            st = o.shown_stats(rs.stats(o.name))
            if st:
                print(f"{o.name:16s} {simenv.fmt(st['mean']):>12s} {simenv.fmt(st['std']):>12s} "
                      f"{simenv.fmt(st['min']):>12s} {simenv.fmt(st['max']):>12s}")
        y = rs.yield_()
        if y is not None:
            print(f"yield: {100 * y:.1f} %")
    else:
        rs = simenv.run_corners(ws, lib, cell, setup)
        names = [r.name for r in rs.results]
        print("\n" + f"{'output':16s}" + "".join(f"{n:>14s}" for n in names))
        for o in rs.outputs:
            print(f"{o.name:16s}" + "".join(f"{simenv.fmt(o.show(r.values.get(o.name))):>14s}" for r in rs.results))
    print(f"results: {rs.run_dir}/results.csv")
    return 0 if all(r.ok for r in rs.results) else 1


def cmd_analyses(ws: Workspace, args) -> int:
    """Show or change the analyses of a testbench's setup (the forms of the
    Simulation Environment's tab Analyses), and the .control block they make."""

    from . import analyses as an

    lib, cell = _target(ws, args)
    setup = simenv.Setup.load(ws, lib, cell, args.setup or "")
    tb = setup.schematic_text(ws, lib, cell)
    if args.clear:
        setup.analyses = []
    setup.analyses = an.sync(setup.analyses, tb)
    if args.import_tb:          # the testbench's own ones as it has them; added ones stay
        setup.analyses = an.from_testbench(tb) + [a for a in setup.analyses if not a.tb]
    for cmd in args.add or []:
        a = an.parse_command(cmd)
        if a is None:
            sys.exit(f"fossedalab: '{cmd}' is not an analysis (op, dc, ac, tran or noise with all its numbers)")
        setup.analyses.append(a)
    for a in setup.analyses:
        for e in a.errors() if a.edited() else []:
            print(f"warning: {e}")
    if args.clear or args.import_tb or args.add:
        if ws.readonly:
            sys.exit("fossedalab: read-only workspace: the setup is not saved")
        print(f"saved: {setup.save(ws, lib, cell)}")
    if not setup.analyses:
        print(f"{lib}/{cell}: the testbench has no analyses and none is added")
        return 0
    for i, a in enumerate(setup.analyses, 1):
        what = "added" if not a.tb else f"testbench: {a.tb}" if a.edited() else "testbench"
        print(f"{i}. [{'x' if a.enabled else ' '}] {an.SPEC[a.kind][0]:20s} {a.summary()}  ({what})")
    print("\n" + an.apply(an.control_text(tb), setup.analyses, f"{cell}.raw"), end="")
    return 0


def cmd_param_sweep(ws: Workspace, args) -> int:
    """A parametric sweep: the testbench once per combination of values."""

    from . import analyses as an

    lib, cell = _target(ws, args)
    setup = simenv.Setup.load(ws, lib, cell, args.setup or "")
    try:
        if args.var:
            setup.sweep.vars = [an.parse_cli(v) for v in args.var]
        if args.corners is not None:
            setup.sweep.corners = args.corners
        n = len(simenv.sweep_jobs(setup))
    except ValueError as e:
        sys.exit(f"fossedalab: {e}")
    if args.save and not ws.readonly:
        print(f"saved: {setup.save(ws, lib, cell)}")
    print(f"{n} runs")
    rs = simenv.run_sweep(ws, lib, cell, setup, jobs=args.jobs)
    swept = rs.swept()
    outs = rs.outputs or [simenv.Output(k) for k in sorted({k for r in rs.results for k in r.values})]
    head = (["corner"] if rs.corners else []) + swept + [o.name for o in outs]
    print("\n" + "".join(f"{h:>14s}" for h in head))
    for r in rs.results:
        p = rs.points.get(r.name, {})
        row = ([rs.corners.get(r.name, "")] if rs.corners else []) + [p.get(v, "") for v in swept]
        row += [simenv.fmt(o.show(r.values.get(o.name))) + (" x" if o.passes(r.values.get(o.name)) is False
                                                             else "") for o in outs]
        print("".join(f"{c:>14s}" for c in row) + ("" if r.ok else f"   FAILED {r.error}"))
    print(f"results: {rs.run_dir}/results.csv")
    return 0 if all(r.ok for r in rs.results) else 1


def cmd_project(ws: Workspace, args) -> int:
    """Projects: several simulations in order, some using others' results."""

    from . import project as pj

    if args.action == "list" or not args.name:
        names = pj.Project.names(ws)
        if not names:
            print(f"no projects in {pj.Project.dir(ws)}")
        for n in names:
            try:
                p = pj.Project.load(ws, n)
                print(f"{n:20s} {len(p.steps)} steps  {p.title}")
            except pj.ProjectError as e:
                print(f"{n:20s} ERROR {e}")
        return 0
    if args.action == "gui":
        from .gui.app import run_project
        return run_project(ws, args.name)
    p = pj.Project.load(ws, args.name)
    if args.action == "show":
        print(f"project {p.name}: {p.title}")
        try:
            order = [s.name for s in p.order()]
        except pj.ProjectError:
            order = [s.name for s in p.steps]
        for s in sorted(p.steps, key=lambda s: order.index(s.name) if s.name in order else 99):
            print(f"  {s.name:12s} {s.label():34s} {pj.KIND_LABEL.get(s.analysis, s.analysis):12s}"
                  + ("" if s.enabled else " (disabled)"))
            for var, expr in s.inputs.items():
                print(f"  {'':12s}   {var} = {expr}")
        for prob in p.problems(ws):
            print("  problem:", prob)
        res = pj.load_results(ws, p)
        if res:
            _print_project_table(p, res)
        return 0
    try:
        res = pj.run(ws, p, only=args.steps or None, force=args.force)
    except pj.ProjectError as e:
        sys.exit(f"fossedalab: {e}")
    _print_project_table(p, {**pj.load_results(ws, p), **res})
    print(f"results: {pj.run_root(ws, p.name)}/results.csv")
    return 0 if all(r.ok for x in res.values() for r in x.rs.results) else 1


def _print_project_table(p, results) -> None:
    from . import project as pj

    print(f"\n{'step':12s} {'output':10s} {'spec':>12s} {'mean':>11s} {'σ':>10s} {'min':>11s} {'max':>11s} {'pass':>7s}")
    for r in pj.table(results, p):
        rate = "" if r["pass_rate"] is None else f"{100 * r['pass_rate']:.0f} %"
        std = simenv.fmt(r.get("std")) if r["kind"] == "montecarlo" else ""
        print(f"{r['step']:12s} {r['output']:10s} {r['spec']:>12s} {simenv.fmt(r.get('mean')):>11s} {std:>10s} "
              f"{simenv.fmt(r.get('min')):>11s} {simenv.fmt(r.get('max')):>11s} {rate:>7s}")


def cmd_example(ws: Workspace, args) -> int:
    if args.name == "crossbar":
        from .examples import crossbar
        if args.solution:
            print("fossedalab: the crossbar example has no exercise solution", file=sys.stderr)
            return 2
        try:
            lines = crossbar.build(ws, args.lib or "xbar_tut", with_layout=not args.no_layout)
        except ValueError as e:
            print(f"fossedalab: {e}", file=sys.stderr)
            return 2
        for line in lines:
            print(" ", line)
        _notify_refresh()
        return 0
    from .examples import opamp

    args.lib = args.lib or "opamp_tut"
    build = opamp.build_supervisor if args.name == "opamp-supervisor" else opamp.build
    for line in build(ws, args.lib, with_layout=not args.no_layout):
        print(" ", line)
    if args.solution:
        print("  exercise solution:", opamp.write_solution(ws, args.lib))
    _notify_refresh()
    return 0


def cmd_shots(ws: Workspace, args) -> int:
    from . import pdks
    from .examples import capture

    out = Path(args.out).expanduser() if args.out else capture.default_out()
    pdk = args.pdk or "ihp-sg13g2"
    if pdk not in pdks.names():
        print(f"fossedalab: unknown PDK {pdk} (fossedalab pdks lists them)", file=sys.stderr)
        return 2
    rc = capture.run(out, live=args.live, pdk=pdk)
    if rc != 0:
        print(f"fossedalab: the capture failed (code {rc}), log in {out / 'shots.log'}", file=sys.stderr)
        return rc
    print(f"\n{'':46s}{'this machine':>24s}   tutorial")
    rows = capture.compare(out, pdk)
    for label, here, quoted in rows:
        print(f"{label:46s}{here:>24s}   {quoted}{'' if here == quoted or quoted == '(new)' else '   <-- differs'}")
    differ = sum(1 for _, here, quoted in rows if here != quoted and quoted != "(new)")
    values = capture.write_values(out, pdk)
    print(f"\n{len(rows)} values, {differ} differ from the tutorial's (content/values/{pdk}.json)")
    print(f"screenshots: {out / 'screenshots'}   values: {values}   all numbers: {out / 'work' / 'results.json'}")
    return 0


def cmd_copy(ws: Workspace, args) -> int:
    src = workspace_from_env(args.from_workspace) if args.from_workspace else ws
    p = ws.copy_cell(src, args.src_lib, args.cell, args.dst_lib, args.new_name)
    print(f"copied to {p}")
    _notify_refresh()
    return 0


def cmd_rename(ws: Workspace, args) -> int:
    p = ws.rename_cell(args.lib, args.cell, args.new_name)
    print(f"renamed to {p}")
    _notify_refresh()
    return 0


def cmd_delete(ws: Workspace, args) -> int:
    ws.delete_cell(args.lib, args.cell)
    _notify_refresh()
    return 0


def cmd_waves(ws: Workspace, args) -> int:
    """The waveform viewer on a .raw file or a run folder."""
    import tkinter as tk
    from .gui import style
    from .gui.waveviewer import open_viewer

    path = Path(args.path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"no such file or folder: {path}")
    root = tk.Tk()
    root.withdraw()
    style.apply(root)
    w = open_viewer(root, path, select=args.signal or None)
    if w is None:
        return 1
    w.protocol("WM_DELETE_WINDOW", root.destroy)
    verbose.mainloop(root, "the waveform viewer")
    return 0


def cmd_status(ws: Workspace, args) -> int:
    for lib in ws.libraries(include_pdk=False):
        for c in ws.cells(lib):
            st = ws.status(lib.name, c)
            if not st.results:
                continue
            for flow, r in st.results.items():
                print(f"{lib.name}/{c:20s} {flow:4s} {r.get('status', ''):6s} "
                      f"{fmt_time(r.get('time', 0))}  {r.get('summary', '')}")
    print(f"last change: {fmt_time(ws.last_modified())}")
    return 0


def cmd_mcp(ws: Workspace, args) -> int:
    if args.print_setup:
        from .mcp.setup import print_setup
        flags = [f for f, on in (("--allow-edit", args.allow_edit), ("--allow-destructive", args.allow_destructive),
                                 ("--allow-pdk", args.allow_pdk)) if on]
        print(print_setup(ws.root, flags))
        return 0
    from .mcp.server import main as mcp_main

    return mcp_main(ws, allow_edit=args.allow_edit, allow_destructive=args.allow_destructive,
                    allow_pdk=args.allow_pdk)


def cmd_selftest(ws: Workspace, args) -> int:
    from .selftest import run_selftest

    return run_selftest(Path(args.dir) if args.dir else None, args.pdk)


# --- small helpers ------------------------------------------------------------------

def _notify_refresh() -> None:
    ipc.send({"cmd": "refresh"})


def _tk_root():
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    return root


def _from_tool() -> bool:
    """Started from a menu inside xschem/KLayout (no terminal to print to)?"""

    return bool(os.environ.get("FOSSEDALAB_FROM_TOOL") and os.environ.get("DISPLAY"))


def _message(title: str, text: str) -> None:
    if not _from_tool():
        return
    from tkinter import messagebox

    root = _tk_root()
    messagebox.showinfo(title, text, parent=root)
    root.destroy()


def _ask_yes_no(title: str, text: str) -> bool:
    from tkinter import messagebox

    root = _tk_root()
    ans = messagebox.askyesno(title, text, parent=root)
    root.destroy()
    return ans


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fossedalab", description="FOSSEDAlab design manager (IHP SG13G2)")
    p.add_argument("--version", action="version", version=f"fossedalab {__version__}")
    p.add_argument("-w", "--workspace", help="workspace folder (default ~/fossedalab)")
    p.add_argument("--verbose", action="store_true",
                   help="say on stderr what starts and when (also FOSSEDALAB_VERBOSE=1)")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("gui", help="the Library Manager (default)")
    s.add_argument("--supervisor", action="store_true", help="supervise the students' workspaces")
    s.add_argument("--select", help="LIB/CELL to show")
    s.set_defaults(func=cmd_gui)

    s = sub.add_parser("init", help="create the workspace")
    s.add_argument("--pdk", help="its PDK, fixed from then on (default ihp-sg13g2; see: fossedalab pdks)")
    s.set_defaults(func=cmd_init)
    sub.add_parser("pdks", help="the PDKs FOSSEDAlab knows").set_defaults(func=cmd_pdks)
    s = sub.add_parser("pdk-detect", help="describe a PDK folder (open_pdks layout) FOSSEDAlab does not know")
    s.add_argument("folder")
    s.add_argument("--name", help="its name in FOSSEDAlab (default: the folder's)")
    s.add_argument("--save", action="store_true", help="save it in ~/.config/fossedalab/pdks (default: print it)")
    s.set_defaults(func=cmd_pdk_detect)
    s = sub.add_parser("replace-devices", help="replace another PDK's devices in libraries imported from it")
    s.add_argument("libs", nargs="+")
    s.add_argument("--map", action="append", metavar="OLD=NEW", help="e.g. sg13g2_pr/rppd.sym=sky130_fd_pr/res_high_po.sym")
    s.add_argument("--scale", type=float, help="multiply W and L by this (default: ratio of the minimum lengths)")
    s.add_argument("--dry-run", action="store_true", help="only show what would change")
    s.set_defaults(func=cmd_replace_devices)
    sub.add_parser("libs", help="list libraries").set_defaults(func=cmd_libs)
    s = sub.add_parser("cells", help="list the cells of a library")
    s.add_argument("lib")
    s.set_defaults(func=cmd_cells)

    s = sub.add_parser("new-lib", help="new library")
    s.add_argument("name")
    s.add_argument("--path", help="library folder (its name must be the library name)")
    s.set_defaults(func=cmd_new_lib)

    s = sub.add_parser("import-lib", help="import libraries from another workspace or a folder")
    s.add_argument("source", help="a workspace (folder or its fossedalab.lib), a library folder, "
                   "or a folder holding libraries")
    s.add_argument("libs", nargs="*", help="which (default: all of them)")
    s.add_argument("--as", dest="as_", metavar="NAME", help="name here of the one library copied")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--link", action="store_true", help="use the original folder (shared) instead of a copy")
    g.add_argument("--include", action="store_true", help="INCLUDE the source workspace's fossedalab.lib")
    s.add_argument("--list", action="store_true", help="only list what the source has")
    s.set_defaults(func=cmd_import_lib)

    s = sub.add_parser("new-cell", help="new cell")
    s.add_argument("lib")
    s.add_argument("cell")
    s.add_argument("--views", help="comma-separated views to create: "
                   + ",".join(k.name for k in VIEW_KINDS))
    s.set_defaults(func=cmd_new_cell)

    s = sub.add_parser("new-view", help="new view of a cell")
    s.add_argument("lib")
    s.add_argument("cell")
    s.add_argument("kind", choices=[k.name for k in VIEW_KINDS])
    s.add_argument("--open", action="store_true")
    s.set_defaults(func=cmd_new_view)

    s = sub.add_parser("open", help="open a view in its tool")
    _add_target(s)
    s.add_argument("--view", default="schematic")
    s.add_argument("--tool", choices=["xschem", "klayout", "magic", "editor"])
    s.set_defaults(func=cmd_open)

    s = sub.add_parser("reveal", help="show a cell in the Library Manager")
    _add_target(s)
    s.set_defaults(func=cmd_reveal)

    s = sub.add_parser("hier", help="design hierarchy of a schematic")
    _add_target(s)
    s.add_argument("--gui", action="store_true", help="open the Hierarchy browser window")
    s.set_defaults(func=cmd_hier)

    s = sub.add_parser("symbol", help="create/update the symbol from the schematic pins")
    _add_target(s)
    s.set_defaults(func=cmd_symbol)

    s = sub.add_parser("testbench", help="new testbench cell tb_<cell> for a cell")
    _add_target(s)
    s.add_argument("--name", help="testbench cell name (default tb_<cell>)")
    s.add_argument("--open", action="store_true")
    s.set_defaults(func=cmd_testbench)

    for flow, helptext in (("sim", "netlist and simulate with ngspice"),
                           ("drc", "design rule check (IHP KLayout deck)"),
                           ("lvs", "layout versus schematic (IHP KLayout deck)"),
                           ("pex", "parasitic extraction (Magic)"),
                           ("va", "compile the Verilog-A view with OpenVAF")):
        s = sub.add_parser(flow, help=helptext)
        _add_target(s)
        s.add_argument("--show", action="store_true", help="show progress and result in a window")
        if flow == "sim":
            s.add_argument("--extracted", help="cells to simulate from their PEX netlist (c1,c2)")
            s.add_argument("--setup", help="use the views of this named setup of the testbench")
        if flow == "va":
            s.add_argument("--view", help="another Verilog-A view of the cell: <view>.va (default <cell>.va)")
        s.set_defaults(func=cmd_flow, flow=flow)

    s = sub.add_parser("simenv", help="Simulation Environment window (variables, corners, Monte Carlo)")
    _add_target(s)
    s.add_argument("--setup", help="open this named setup")
    s.set_defaults(func=cmd_simenv)
    s = sub.add_parser("views", help="which view of each cell a testbench simulates (schematic, "
                                     "extracted, Verilog-A)")
    _add_target(s)
    s.add_argument("--setup", help="a named setup (default: the default one)")
    s.add_argument("--set", action="append", metavar="CELL=VIEW",
                   help="choose a view, e.g. opamp=veriloga, opamp=extracted, opamp=schematic")
    s.set_defaults(func=cmd_views)
    s = sub.add_parser("corners", help="run the corners of a testbench's saved setup")
    _add_target(s)
    s.add_argument("--setup", help="a named setup (default: the default one)")
    s.set_defaults(func=cmd_sweep)
    s = sub.add_parser("mc", help="run Monte Carlo with a testbench's saved setup")
    _add_target(s)
    s.add_argument("--setup", help="a named setup (default: the default one)")
    s.add_argument("-n", "--runs", type=int)
    s.add_argument("--variation", help="what Monte Carlo varies: mismatch or process (as the PDK names them)")
    s.add_argument("--seed", type=int)
    s.set_defaults(func=cmd_sweep)

    s = sub.add_parser("analyses", help="the analyses of a testbench's setup (op, dc, ac, tran, noise) "
                                        "and the ngspice commands they write")
    _add_target(s)
    s.add_argument("--setup", help="a named setup (default: the default one)")
    s.add_argument("--add", action="append", metavar="COMMAND",
                   help="add one, as ngspice writes it: 'ac dec 50 1 1G', 'tran 1n 10u', 'dc V1 0 1.2 0.01'")
    s.add_argument("--import", dest="import_tb", action="store_true",
                   help="undo the changes to the testbench's own analyses")
    s.add_argument("--clear", action="store_true",
                   help="remove every change and every added analysis")
    s.set_defaults(func=cmd_analyses)
    s = sub.add_parser("sweep", help="parametric sweep: run the testbench for every value of design "
                                     "variables (or temp)")
    _add_target(s)
    s.add_argument("--setup", help="a named setup (default: the default one)")
    s.add_argument("--var", action="append", metavar="NAME=VALUES",
                   help="vdd=1.0,1.2,1.4 (list), vdd=1.0:1.4:0.1 (by step), vdd=lin:1.0:1.4:5, "
                        "ib=dec:1u:100u:5 (points per decade), ib=log:1u:100u:7; repeat it to nest. "
                        "Default: the setup's sweep")
    s.add_argument("--corners", action=argparse.BooleanOptionalAction, default=None,
                   help="run every point at every enabled corner")
    s.add_argument("-j", "--jobs", type=int, help="parallel jobs (default: the setup's)")
    s.add_argument("--save", action="store_true", help="save these --var in the setup")
    s.set_defaults(func=cmd_param_sweep)

    s = sub.add_parser("project", help="projects: simulations in order, later ones using earlier results")
    s.add_argument("action", nargs="?", default="list", choices=["list", "show", "run", "gui"])
    s.add_argument("name", nargs="?")
    s.add_argument("steps", nargs="*", help="run only these steps (and what they need)")
    s.add_argument("--force", action="store_true", help="run again steps that have not changed")
    s.set_defaults(func=cmd_project)

    s = sub.add_parser("example", help="install a tutorial's reference library (the op-amp, "
                                       "or the memristor crossbars in openMemristorPDK); "
                                       "opamp-supervisor: the op-amp as the tutorial's own workspace has it, "
                                       "with the walkthroughs done (chapters 8b, 10, 13), for teachers")
    s.add_argument("name", choices=["opamp", "opamp-supervisor", "crossbar"])
    s.add_argument("--lib", default="", help="the library (default opamp_tut / xbar_tut)")
    s.add_argument("--no-layout", action="store_true")
    s.add_argument("--solution", action="store_true", help="also the exercise solution (teachers)")
    s.set_defaults(func=cmd_example)

    s = sub.add_parser("shots", help="retake the tutorial's screenshots and numbers (about 10 min)")
    s.add_argument("--out", help="folder for it (default ~/fossedalab-shots; never your workspace)")
    s.add_argument("--live", action="store_true", help="on your own display instead of a private one")
    s.add_argument("--pdk", help="the tutorial of this PDK (default ihp-sg13g2)")
    s.set_defaults(func=cmd_shots)

    s = sub.add_parser("copy", help="copy a cell")
    s.add_argument("src_lib")
    s.add_argument("cell")
    s.add_argument("dst_lib")
    s.add_argument("new_name", nargs="?")
    s.add_argument("--from-workspace", help="copy from another workspace (e.g. a student's)")
    s.set_defaults(func=cmd_copy)

    s = sub.add_parser("rename", help="rename a cell (updates instances)")
    s.add_argument("lib")
    s.add_argument("cell")
    s.add_argument("new_name")
    s.set_defaults(func=cmd_rename)

    s = sub.add_parser("delete", help="delete a cell")
    s.add_argument("lib")
    s.add_argument("cell")
    s.set_defaults(func=cmd_delete)

    sub.add_parser("status", help="verification status of every cell").set_defaults(func=cmd_status)
    s = sub.add_parser("waves", help="the waveform viewer on a .raw file or a run folder (every run in it)")
    s.add_argument("path", help="a .raw file, or a run folder such as sim/<lib>/<cell>/corners")
    s.add_argument("--signal", action="append", help="a signal to plot at once (repeat for more)")
    s.set_defaults(func=cmd_waves)

    s = sub.add_parser("mcp", help="serve this workspace to an AI assistant (MCP over stdio): "
                       "read and run by default; every call is recorded in .fossedalab/assistant/")
    # -w also after "mcp" (claude mcp add ... fossedalab mcp -w ~/fossedalab); SUPPRESS keeps the global one
    s.add_argument("-w", "--workspace", default=argparse.SUPPRESS, help="workspace folder (default ~/fossedalab)")
    s.add_argument("--allow-edit", action="store_true",
                   help="also let the assistant change setups and make new cells (off by default)")
    s.add_argument("--allow-destructive", action="store_true",
                   help="with --allow-edit: also delete and rename cells, and move libraries to another workspace")
    s.add_argument("--allow-pdk", action="store_true",
                   help="with --allow-edit: also save new PDK descriptions for this user (never for students)")
    s.add_argument("--print-setup", action="store_true",
                   help="print the commands that connect an assistant to this server (Claude Code, also over "
                        "ssh; Claude Desktop), and start nothing")
    s.set_defaults(func=cmd_mcp)

    s = sub.add_parser("selftest", help="check every tool and flow on real PDK data (an inverter)")
    s.add_argument("--dir", help="where to build the test workspace (default: a temp dir)")
    s.add_argument("--pdk", help="the PDK to test (default ihp-sg13g2; see: fossedalab pdks)")
    s.set_defaults(func=cmd_selftest)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "verbose", False):
        os.environ["FOSSEDALAB_VERBOSE"] = "1"
    verbose.note(f"the app is running: fossedalab {' '.join(argv if argv is not None else sys.argv[1:])}")
    if not getattr(args, "func", None):
        args.func, args.supervisor, args.select = cmd_gui, False, None
    ws = workspace_from_env(args.workspace)
    if args.func not in (cmd_gui, cmd_selftest, cmd_init, cmd_pdks, cmd_pdk_detect, cmd_mcp, cmd_waves):
        if not ws.exists():
            if ws.readonly:
                sys.exit(f"fossedalab: no workspace in {ws.root}")
            ws.init()
    try:
        if ws.exists() and args.func not in (cmd_pdks, cmd_pdk_detect):
            from . import pdks
            pdk = pdks.use(ws)              # every program started from here: the workspace's PDK
            verbose.note(f"workspace {ws.root}, PDK {pdk.name}")
        return args.func(ws, args)
    except (ValueError, KeyError, PermissionError, FileExistsError, FileNotFoundError,
            flows.FlowError) as e:
        if os.environ.get("FOSSEDALAB_DEBUG"):
            raise
        msg = str(e) if isinstance(e, OSError) or not e.args else e.args[0]
        print(f"fossedalab: {msg}", file=sys.stderr)
        _message("FOSSEDAlab", str(msg))
        return 1


if __name__ == "__main__":
    sys.exit(main())
