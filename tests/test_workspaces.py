"""Several workspaces and importing libraries (libimport), from Python and the GUI.

    python3 tests/test_workspaces.py TMPDIR          (needs DISPLAY for the GUI part)

Runs with HOME and XDG_CONFIG_HOME inside TMPDIR: the user's own preferences
and ~/.xschem are never touched.
"""

import json
import os
import sys
import time
from pathlib import Path

T = Path(sys.argv[1]).resolve()
T.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(T / "home")
os.environ["XDG_CONFIG_HOME"] = str(T / "home" / ".config")
for v in ("FOSSEDALAB_WORKSPACE", "FOSSEDALAB_WORKSPACE_SET", "FOSSEDALAB_FROM_TOOL", "FOSSEDALAB_COURSES"):
    os.environ.pop(v, None)
HOME = Path(os.environ["HOME"])
HOME.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from fossedalab import config, libimport, tools  # noqa: E402
from fossedalab.workspace import Workspace  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    if not cond:
        fails.append(name)


def raises(f, *a):
    try:
        f(*a)
    except (ValueError, PermissionError, FileNotFoundError):
        return True
    return False


# --- a source workspace: lib "blocks" (inv) used by lib "top" (buf, tb_buf) -------------
src = Workspace(HOME / "fossedalab-workspaces" / "old")
src.init()
src.add_library("blocks")
src.add_library("top")
for lib, cell, body in [
        ("blocks", "inv", "C {sg13g2_pr/sg13_lv_nmos.sym} 0 0 0 0 {name=M1}\n"),
        ("top", "buf", "C {blocks/inv/inv.sym} 0 0 0 0 {name=x1}\nC {blocks/inv/inv.sym} 0 0 0 0 {name=x2}\n"),
        ("top", "tb_buf", "C {top/buf/buf.sym} 0 0 0 0 {name=x1}\n")]:
    d = src.new_cell(lib, cell)
    (d / f"{cell}.sch").write_text("v {xschem version=3.4.8RC file_version=1.2}\n" + body)
    (d / f"{cell}.sym").write_text("v {xschem version=3.4.8RC file_version=1.2}\nK {type=subcircuit}\n")
(src.cell_dir("top", "tb_buf") / "tb_buf.simenv.json").write_text(json.dumps(
    {"variables": {}, "views": {"blocks/inv": {"view": "schematic"}, "top/buf": "schematic"}}))

s = libimport.scan(src.root)
check("scan a workspace", s.kind == "workspace" and [l.name for l in s.libs] == ["work", "blocks", "top"])
check("scan by its fossedalab.lib", libimport.scan(src.lib_file).kind == "workspace")
top = next(l for l in s.libs if l.name == "top")
check("uses: what a library instantiates", top.uses == {"blocks"} and top.cells == 2)
check("scan a library folder", [l.name for l in libimport.scan(src.root / "libs" / "top").libs] == ["top"])
check("scan a folder of libraries",
      [l.name for l in libimport.scan(src.root / "libs").libs] == ["blocks", "top"])
check("scan a folder that has none", raises(libimport.scan, HOME / "fossedalab-workspaces"))

# --- new workspace --------------------------------------------------------------------
dst_dir = HOME / "fossedalab-workspaces" / "new"
check("new workspace: checks", libimport.check_new_workspace(dst_dir) == [])
check("not in a folder that has files", libimport.check_new_workspace(src.root) != [])
ws = libimport.create_workspace(dst_dir)
check("new workspace created", ws.exists() and [l.name for l in ws.own_libraries()] == ["work"])
check("outside home is flagged", libimport.outside_home(Path("/opt/x")) and not libimport.outside_home(dst_dir))

# --- copy, renaming -------------------------------------------------------------------
check("missing dependency reported", libimport.missing(ws, s, {"top": "top"}) == {"top": {"blocks"}})
check("clash with an existing name", libimport.problems(ws, s, {"work": "work"}, "copy") != [])
check("renaming a link is refused", libimport.problems(ws, s, {"top": "top2"}, "link") != [])
added = libimport.run(ws, s, {"blocks": "cells130", "top": "top"}, "copy")
check("copy: both added", added == ["cells130", "top"]
      and {"cells130", "top"} <= {l.name for l in ws.own_libraries()})
buf = (ws.root / "libs" / "top" / "buf" / "buf.sch").read_text()
check("copy: references follow the rename", buf.count("C {cells130/inv/inv.sym}") == 2 and "blocks/" not in buf)
tb = (ws.root / "libs" / "top" / "tb_buf" / "tb_buf.sch").read_text()
check("copy: other references unchanged", "C {top/buf/buf.sym}" in tb)
inv = (ws.root / "libs" / "cells130" / "inv" / "inv.sch").read_text()
check("copy: PDK devices unchanged", "C {sg13g2_pr/sg13_lv_nmos.sym}" in inv)
views = json.loads((ws.root / "libs" / "top" / "tb_buf" / "tb_buf.simenv.json").read_text())["views"]
check("copy: setup views follow the rename", set(views) == {"cells130/inv", "top/buf"})
check("copy: the source is untouched", "C {blocks/inv/inv.sym}" in (src.root / "libs/top/buf/buf.sch").read_text())
check("copy again: refused (already here)", raises(libimport.run, ws, s, {"top": "top"}, "copy"))

# --- link and include -----------------------------------------------------------------
ws2 = libimport.create_workspace(HOME / "fossedalab-workspaces" / "linked")
libimport.run(ws2, s, {"blocks": "blocks"}, "link")
lib = ws2.library("blocks")
check("link: the original folder", lib.path.resolve() == (src.root / "libs" / "blocks").resolve()
      and not lib.readonly)
ws3 = libimport.create_workspace(HOME / "fossedalab-workspaces" / "teacher_libs")
libimport.run(ws3, s, {}, "include")
inc = {l.name: l for l in ws3.libraries(include_pdk=False)}
check("include: the source's libraries, read only", {"blocks", "top"} <= set(inc) and inc["top"].readonly
      and inc["top"].included)
check("include: same names here win", libimport.shadowed(ws3, s) == ["work"]
      and not ws3.library("work").included)
check("include twice refused", libimport.problems(ws3, s, {}, "include") != [])
check("include of oneself refused", libimport.problems(ws3, libimport.scan(ws3.root), {}, "include") != [])
check("include from a plain folder refused",
      libimport.problems(ws3, libimport.scan(src.root / "libs"), {}, "include") != [])

# --- the command line -----------------------------------------------------------------
from fossedalab.__main__ import main  # noqa: E402

rc = main(["-w", str(ws2.root), "import-lib", str(src.root), "top", "--as", "top_copy"])
check("CLI import-lib --as", rc == 0 and "top_copy" in {l.name for l in ws2.own_libraries()})
rc = main(["-w", str(ws2.root), "import-lib", str(src.root), "nothere"])
check("CLI: unknown library is an error", rc == 1)

# --- recent workspaces, the one opened at start-up, ~/.xschem/xschemrc --------------------
check("no last workspace yet", config.last_workspace() is None
      and config.default_workspace() == HOME / "fossedalab")
libimport.remember(ws)
libimport.remember(ws2)
check("recent: newest first", libimport.recent()[:2] == [ws2.root, ws.root])
check("start-up opens the last one", config.default_workspace() == ws2.root)
old_course = HOME / "fossedalab-micro-2025"
Workspace(old_course).init()
libimport.remember(Workspace(old_course))
check("a course that ended does not come back", config.last_workspace() is None)
os.environ["FOSSEDALAB_COURSES"] = "micro-2025"
check("... while the course is on, it does", config.last_workspace() == old_course)
os.environ.pop("FOSSEDALAB_COURSES")
rc_file = HOME / ".xschem" / "xschemrc"
tools.xschem_setup(ws)
tools.ensure_user_xschemrc(ws)
tools.xschem_setup(ws2)
tools.ensure_user_xschemrc(ws2)
check("~/.xschem/xschemrc follows the workspace", str(ws2.setup_dir) in rc_file.read_text()
      and str(ws.setup_dir) not in rc_file.read_text())
rc_file.write_text(rc_file.read_text() + "set my_own 1\n")
tools.ensure_user_xschemrc(ws)
check("... unless the user added lines", "set my_own 1" in rc_file.read_text())

# --- GUI --------------------------------------------------------------------------------
if os.environ.get("DISPLAY"):
    import tkinter as tk
    from fossedalab.gui import style
    from fossedalab.gui.app import MainWindow
    from fossedalab.gui.workspace_dialogs import ImportDialog, NewWorkspaceDialog

    def pump(root, seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            root.update()
            time.sleep(0.02)

    from tkinter import messagebox
    shown = []
    messagebox.showerror = lambda *a, **k: shown.append(a)     # never block the test
    messagebox.showinfo = lambda *a, **k: shown.append(a)
    root = tk.Tk()
    style.apply(root)
    win = MainWindow(root, ws)
    pump(root)

    d = NewWorkspaceDialog(root)
    d.name.set("inv130")
    pump(root)
    check("dialog: folder follows the name", d.folder.get() == "~/fossedalab-workspaces/inv130")
    check("dialog: can create", "disabled" not in d.ok_btn.state())
    d.name.set("bad name")
    pump(root)
    check("dialog: bad name stops it", "disabled" in d.ok_btn.state())
    d.name.set("inv130")
    d.import_after.set(True)
    d._ok()
    check("dialog: result", d.result == (HOME / "fossedalab-workspaces" / "inv130", True))

    d = ImportDialog(root, ws, libimport.recent())
    d.load(src.root)
    pump(root)
    check("import dialog: lists the source", list(d.rows) == ["work", "blocks", "top"])
    # here: work, cells130, top. The source: work, blocks, top.
    check("import dialog: what is here is unticked",
          [on.get() for on, _ in d.rows.values()] == [False, True, False])
    d.rows["top"][0].set(True)
    d._refresh()
    check("import dialog: clash shown, Import disabled",
          "already exists" in d.msg.cget("text") and "disabled" in d.ok_btn.state())
    d.rows["top"][1].set("top2")
    pump(root)
    check("import dialog: renamed, can import", "disabled" not in d.ok_btn.state())
    d.how.set("link")
    d._refresh()
    check("import dialog: link keeps names", d.picks() == {"blocks": "blocks", "top": "top"}
          and "disabled" in d.entries["top"].state())
    d.how.set("copy")
    d._refresh()
    d._ok()
    check("import dialog: result", d.result is not None and d.result[1] == {"blocks": "blocks", "top": "top2"}
          and d.result[2] == "copy")

    check("open another workspace", win.open_workspace(ws3.root) and win.ws.root == ws3.root)
    pump(root)
    names = [win.lib_tree.item(i, "text") for p in win.lib_tree.get_children()
             for i in win.lib_tree.get_children(p)]
    check("its libraries are listed", "top" in names and "blocks" in names)
    check("... and remembered", libimport.recent()[0] == ws3.root)
    check("not a workspace: refused, with a message", not win.open_workspace(HOME) and shown)
    win._fill_recent_menu()
    labels = [win.recent_menu.entrycget(i, "label") for i in range(win.recent_menu.index("end") + 1)]
    check("recent menu: the others", "~/fossedalab-workspaces/linked" in labels
          and "~/fossedalab-workspaces/teacher_libs" not in labels)
    root.destroy()
else:
    print("(no DISPLAY: GUI part skipped)")

print(f"{'FAILED' if fails else 'ALL PASS'}: {len(fails)} failures")
sys.exit(1 if fails else 0)
