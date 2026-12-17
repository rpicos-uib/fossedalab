"""The assistant record in the GUI (MCP step 5), with a fake roster (no root, no real
accounts): the roster's Assistant column, the Assistant record panel, the
"record changed" check (a record cut short, one edited in place, one deleted), and
the student's side (status bar line, Help > Assistant record).

    DISPLAY=:N python3 tests/test_assistant_gui.py TMPDIR SHOTDIR
(run by tests/run_all.sh inside the image)
"""
import json, os, sys, time, struct, subprocess, tkinter as tk
from pathlib import Path
T = Path(sys.argv[1]); OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
H = T / "homes"
os.environ["XDG_CONFIG_HOME"] = str(T / "xdg")
os.environ["FOSSEDALAB_PREFIX"] = str(T / "prefix")
STUDENTS = ("ann", "bob", "eve")            # made-up students
for u in STUDENTS:
    ws = H / u / "fossedalab"; (ws / "libs" / "work").mkdir(parents=True, exist_ok=True)
    (ws / "fossedalab.lib").write_text("DEFINE work libs/work\n")
os.environ["FOSSEDALAB_ROSTER"] = ";".join(f"{u}:{H / u}" for u in STUDENTS)
os.environ.pop("FOSSEDALAB_COURSES", None)

from fossedalab import config
from fossedalab.mcp import record
from fossedalab.gui import style
from fossedalab.gui.app import MainWindow
from fossedalab.gui.supervisor import RosterWindow, assistant_state
from fossedalab.gui import assistant_record
from fossedalab.workspace import Workspace
from tkinter import messagebox as _mb
for _n in ("showinfo", "showerror", "showwarning"):
    setattr(_mb, _n, lambda *a, **k: None)

fails = 0
def check(what, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + what); fails += not cond

def screen():
    raw = subprocess.run("xwd -root -silent", shell=True, capture_output=True).stdout
    h = struct.unpack(">25I", raw[:100]); off = h[0] + h[19] * 12
    from PIL import Image
    return Image.frombuffer("RGB", (h[4], h[5]), raw[off:off + h[12] * h[5]], "raw", "BGRX", h[12], 1)

def pump(t=0.8):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.02)

def grab(w, name):
    w.lift(); pump()
    x, y = w.winfo_rootx(), w.winfo_rooty()
    screen().crop((x, y, x + w.winfo_width(), y + w.winfo_height())).save(OUT / f"{name}.png")

def session(ws_root, client="claude-code", flags=None):
    r = record.Record(ws_root)
    r.write("session", user="student", client={"name": client, "version": "2.1"},
            flags=flags or {"allow_edit": False, "allow_destructive": False}, courses=[])
    return r

def ann_work(r):
    r.write("note", text="Asked why the phase margin drops at 125 C.")
    r.write("tool", tool="workspace_info", args={}, ok=True)
    r.write("result", tool="run_corners", testbench="opamp_tut/tb_opamp_ac", kind="corners", runs=15,
            failed_runs=0, **{"yield": 0.5333}, failing_runs=["tt_125C", "ss_27C"], job="corners-1")
    r.write("tool", tool="run_corners", args={"lib": "opamp_tut", "cell": "tb_opamp_ac", "wait": 120}, ok=True)
    r.write("tool", tool="run_project", args={"name": "nosuch"}, ok=False, error="no project 'nosuch'")

# ann: two sessions; bob: one, with a change; eve: none
A = H / "ann" / "fossedalab"; B = H / "bob" / "fossedalab"; E = H / "eve" / "fossedalab"
ann_work(session(A))
r = session(A); r.write("result", tool="simulate", testbench="opamp_tut/tb_opamp_ac", kind="nominal", runs=1,
                        values={"ok": True, "pm": 60.38, "meets_specs": True})
r.write("tool", tool="simulate", args={"lib": "opamp_tut", "cell": "tb_opamp_ac"}, ok=True)
r = session(B, flags={"allow_edit": True})
r.write("change", tool="update_setup", what="setup (default) of opamp_tut/tb_opamp_ac", undo=1,
        files=["libs/opamp_tut/tb_opamp_ac/tb_opamp_ac.simenv.json"])
r.write("tool", tool="update_setup", args={"lib": "opamp_tut", "cell": "tb_opamp_ac",
                                           "variables": {"ibias": "20u"}}, ok=True)

# --- record.py on its own -------------------------------------------------------------------
ev = record.read(record.log_path(A))
check("column: 2 sessions and the date", record.column(ev) == f"2 sessions, {time.strftime('%Y-%m-%d')}")
check("column empty without a record", record.column(record.read(record.log_path(E))) == "")
txt = record.format_text(ev)
check("text: the note", "note: Asked why the phase margin drops" in txt)
check("text: the result follows its tool line",
      txt.index("run_corners lib=opamp_tut") < txt.index("result: run_corners") < txt.index("run_project"))
check("text: errors shown", "-> error: no project 'nosuch'" in txt)
check("text: two session headers", txt.count("=== ") == 2)
bt = record.format_text(record.read(record.log_path(B)))
check("text: a change with its undo number", "changed (undo 1): setup (default)" in bt and "[allow_edit]" in bt)
st = T / "state" / "x.json"
check("first look: nothing changed", record.check_seen(record.log_path(A), st) == [])
check("unchanged: still nothing", record.check_seen(record.log_path(A), st) == [])
session(A).write("note", text="appended later")
check("appended: not a change", record.check_seen(record.log_path(A), st) == [])

# --- the supervisor's roster ------------------------------------------------------------------
me = Workspace(T / "me" / "fossedalab"); me.init()
root = tk.Tk(); style.apply(root); root.geometry("1180x640+0+0")
win = MainWindow(root, me, supervisor=True)
pump()
ros = RosterWindow(root, me, on_open=lambda u: None)
ros.geometry("1240x660+0+0")
pump(2.5)
col = {u: ros.tree.set(u, "assistant") for u in STUDENTS}
check("roster: ann's column", col["ann"].startswith("3 sessions, "))
check("roster: bob's column", col["bob"].startswith("1 session, "))
check("roster: eve has none", col["eve"] == "")
notes = me.root / ".fossedalab" / "supervisor" / "notes"
check("seen state stored in the supervisor's notes", assistant_state(notes, "ann").is_file()
      and json.loads(assistant_state(notes, "ann").read_text())["size"] == record.log_path(A).stat().st_size)
check("no state for a student without a record", not assistant_state(notes, "eve").exists())
check("nothing written in the students' workspaces",
      sorted(p.name for p in (A / ".fossedalab").iterdir()) == ["assistant"])
ros.tree.selection_set("ann"); pump()
ros.tabs.select(ros.record); pump()
shown = ros.record.text.get("1.0", "end")
check("panel: ann's record", "note: Asked why the phase margin drops" in shown and "result: run_corners" in shown)
check("panel: header counts", ros.record.head.cget("text").startswith("3 session(s)"))
grab(ros, "roster_assistant")

# a record cut short, one edited in place (same size), one deleted
la, lb = record.log_path(A), record.log_path(B)
data = la.read_bytes(); la.write_bytes(data[: data.rindex(b"\n", 0, len(data) - 1) + 1])
db = lb.read_bytes(); lb.write_bytes(db.replace(b'"20u"', b'"10u"'))
eve_log = record.log_path(E); session(E).write("note", text="tried it once")
ros.refresh(); pump(2.5)
check("eve: first record seen", ros.tree.set("eve", "assistant").startswith("1 session"))
eve_log.unlink()
ros.refresh(); pump(2.5)
col = {u: ros.tree.set(u, "assistant") for u in STUDENTS}
check("cut short: record changed", col["ann"].startswith("record changed; 3 sessions"))
check("edited in place: record changed", col["bob"].startswith("record changed; 1 session"))
check("deleted: record changed", col["eve"] == "record changed")
check("changed rows marked", "bad" in ros.tree.item("ann", "tags"))
session(A).write("note", text="a new session after the cut")
ros.refresh(); pump(2.5)
check("it stays changed after later use", ros.tree.set("ann", "assistant").startswith("record changed"))
ros.tree.selection_set("bob"); pump()
ros.tabs.select(ros.record); pump()
check("panel: says the record changed", "Record changed" in ros.record.head.cget("text"))
grab(ros, "roster_record_changed")
ros.destroy()

# --- the student's side: the status bar and Help > Assistant record ----------------------------
win2 = MainWindow(tk.Toplevel(root), Workspace(A))
pump()
check("status bar: the record is mentioned", win2.assistant_note.cget("text").startswith("AI assistant record: 4 sessions"))
win3 = MainWindow(tk.Toplevel(root), Workspace(E))
pump()
check("status bar: nothing without a record", win3.assistant_note.cget("text") == "")
os.environ["FOSSEDALAB_COURSES"] = "micro-2026"
w = assistant_record.open_window(root, A, student=True)
w.geometry("900x520+0+0"); pump()
check("student window: same text as the teacher's panel",
      w.view.text.get("1.0", "end").strip() == record.format_text(record.read(la)).strip())
heads = [c.cget("text") for c in w.winfo_children()[0].winfo_children() if isinstance(c, tk.ttk.Label)]
check("student window: says the teacher sees it", any("Your teacher sees exactly this" in h for h in heads))
grab(w, "student_assistant_record")
win2.show_assistant_record(); pump()
check("Help > Assistant record opens", any(isinstance(c, tk.Toplevel) and c.title() == "FOSSEDAlab: assistant record"
                                           for c in win2.root.winfo_children()))
print("\nFAILURES", fails)
sys.exit(1 if fails else 0)
