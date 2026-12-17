"""The MCP server's GUI tools (step 6) with a real Library Manager, and the
Simulation Environment's reload of a setup changed outside it.

    DISPLAY=:N python3 tests/test_gui_tools.py TMPDIR SHOTDIR
(run by tests/run_all.sh inside the image; the sockets live in TMPDIR, never a real
manager's; programs are not started: tools.spawn records them)
"""
import json, os, subprocess, sys, threading, time, struct, tkinter as tk
from pathlib import Path

T = Path(sys.argv[1]).resolve(); OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
T.mkdir(parents=True, exist_ok=True)
APP = Path(__file__).resolve().parent.parent / "app"
os.environ.update(HOME=str(T / "home"), XDG_CONFIG_HOME=str(T / "home" / ".config"), FOSSEDALAB_IPC_DIR=str(T / "ipc"))
for v in ("FOSSEDALAB_WORKSPACE", "FOSSEDALAB_WORKSPACE_SET", "FOSSEDALAB_COURSES"):
    os.environ.pop(v, None)
(T / "ipc").mkdir(parents=True, exist_ok=True)
(T / "home").mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(APP))
env = dict(os.environ, PYTHONPATH=str(APP))

from fossedalab import ipc, simenv, tools  # noqa: E402
from fossedalab.gui import style  # noqa: E402
from fossedalab.gui.app import MainWindow  # noqa: E402
from fossedalab.workspace import Workspace  # noqa: E402
from tkinter import messagebox as _mb  # noqa: E402

SPAWNED: list = []
tools.spawn = lambda argv, cwd=None, env=None, log=None: SPAWNED.append(argv)   # no xschem on the screen
ANSWER = {"yes": True}
ASKED: list = []
_mb.askyesno = lambda *a, **k: (ASKED.append(a), ANSWER["yes"])[1]
for _n in ("showinfo", "showerror", "showwarning"):
    setattr(_mb, _n, lambda *a, **k: None)

fails = 0


def check(what, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + what + (f"   ({detail})" if detail and not cond else ""), flush=True)
    fails += not cond


def fl(*args):
    return subprocess.run([sys.executable, "-m", "fossedalab", *args], env=env, capture_output=True, text=True)


def pump(t=0.6):
    end = time.time() + t
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def screen():
    raw = subprocess.run("xwd -root -silent", shell=True, capture_output=True).stdout
    h = struct.unpack(">25I", raw[:100]); off = h[0] + h[19] * 12
    from PIL import Image
    return Image.frombuffer("RGB", (h[4], h[5]), raw[off:off + h[12] * h[5]], "raw", "BGRX", h[12], 1)


def grab(w, name):
    w.lift(); pump()
    x, y = w.winfo_rootx(), w.winfo_rooty()
    screen().crop((x, y, x + w.winfo_width(), y + w.winfo_height())).save(OUT / f"{name}.png")


def mcp(ws, calls, flags=()):
    """One MCP session with these tool calls, while Tk keeps running here."""
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "gui-test"}}}]
    for i, (name, args) in enumerate(calls, start=2):
        msgs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})
    box = {}

    def run():
        box["r"] = subprocess.run([sys.executable, "-m", "fossedalab", "-w", str(ws), "mcp", *flags], env=env,
                                  input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True,
                                  text=True, timeout=300)
    th = threading.Thread(target=run)
    th.start()
    while th.is_alive():
        pump(0.1)
    pump(0.8)                                   # the messages reach the manager's inbox
    out = {}
    for ln in box["r"].stdout.splitlines():
        d = json.loads(ln)
        out[d["id"]] = d
    return [out.get(i) for i in range(2, 2 + len(calls))]


def text(reply):
    return " ".join(c.get("text", "") for c in reply["result"]["content"] if c.get("type") == "text")


W, W2 = T / "home" / "ws", T / "home" / "other"
check("workspaces", fl("-w", str(W), "init").returncode == 0 and fl("-w", str(W2), "init").returncode == 0)
check("op-amp example", fl("-w", str(W), "example", "opamp", "--no-layout").returncode == 0)
ws = Workspace(W)
LIB, TB = "opamp_tut", "tb_opamp_ac"

root = tk.Tk(); style.apply(root); root.geometry("1180x700+0+0")
win = MainWindow(root, ws)
pump()
check("the manager answers with its workspace", any(os.path.realpath(m["workspace"]) == os.path.realpath(W)
                                                    for m in ipc.managers()), ipc.managers())

r = mcp(W, [("reveal_cell", {"lib": LIB, "cell": "opamp"}),
            ("open_view", {"lib": LIB, "cell": "opamp", "view": "schematic"}),
            ("open_view", {"lib": LIB, "cell": "opamp", "view": "layout"}),
            ("open_simenv", {"lib": LIB, "cell": TB, "setup": "model", "tab": "Results"}),
            ("open_simenv", {"lib": LIB, "cell": TB, "setup": "nosuch"}),
            ("refresh_manager", {})])
check("reveal_cell: selected in the manager", not r[0]["result"]["isError"]
      and win.current_lib().name == LIB and win.current_cell() == "opamp", text(r[0]))
check("open_view: xschem started by the manager, on opamp.sch", not r[1]["result"]["isError"]
      and any(a[0] == "xschem" and a[-1].endswith("opamp/opamp.sch") for a in SPAWNED), SPAWNED)
check("open_view: a view the cell lacks, in words", r[2]["result"]["isError"] and "no layout view" in text(r[2]))
se = win.simenvs.get((LIB, TB))
check("open_simenv: the window, setup model, tab Results", se is not None and se.winfo_exists()
      and se.setup.name == "model" and se.nb.tab(se.nb.select(), "text") == "Results", text(r[3]))
check("open_simenv: an unknown setup, in words", r[4]["result"]["isError"] and "no setup 'nosuch'" in text(r[4]))
check("refresh_manager", not r[5]["result"]["isError"])
check("learn line on GUI tools", "learn:" in text(r[0]))

r = mcp(W, [("open_simenv", {"lib": LIB, "cell": TB, "tab": "Design variables"})])
se2 = win.simenvs.get((LIB, TB))
check("open_simenv again: the same window, switched to the default setup", se2 is se and se.setup.name == ""
      and se.nb.tab(se.nb.select(), "text") == "Design variables", text(r[0]))

# the assistant changes the setup the window shows: on focus the window loads it again
r = mcp(W, [("update_setup", {"lib": LIB, "cell": TB, "variables": {"ibias": "12u"}})], flags=("--allow-edit",))
check("update_setup", not r[0]["result"]["isError"], text(r[0]))
se.event_generate("<FocusIn>")
pump()
check("no unsaved edits: reloaded without asking", se.setup.variables.get("ibias") == "12u" and not ASKED,
      se.setup.variables.get("ibias"))
check("the variables tab shows it", se.var_tree.set("ibias", "#1") == "12u" if se.var_tree.exists("ibias") else False)
grab(se, "simenv_reloaded")

# unsaved edits here, and a change outside: it asks; "No" keeps them, and saving keeps them
se.setup.variables["cl"] = "2p"
r = mcp(W, [("update_setup", {"lib": LIB, "cell": TB, "variables": {"ibias": "8u"}})], flags=("--allow-edit",))
ANSWER["yes"] = False
se.event_generate("<FocusIn>")
pump()
check("unsaved edits: asked first", len(ASKED) == 1 and "changed outside this window" in ASKED[0][1])
check("'No': the window keeps its version", se.setup.variables.get("cl") == "2p"
      and se.setup.variables.get("ibias") == "12u")
se.event_generate("<FocusIn>")
pump()
check("asked once per outside change", len(ASKED) == 1)
se.save(quiet=True)
saved = simenv.Setup.load(ws, LIB, TB)
check("saving then writes the window's version", saved.variables.get("cl") == "2p" and saved.variables.get("ibias") == "12u")

# "Yes": the window takes the other version
se.setup.variables["cl"] = "3p"
mcp(W, [("update_setup", {"lib": LIB, "cell": TB, "variables": {"ibias": "6u"}})], flags=("--allow-edit",))
ANSWER["yes"] = True
se.save(quiet=True)                             # a run saves first: it must not overwrite the new version
check("before saving: asked, and 'Yes' loads the other version", len(ASKED) == 2
      and simenv.Setup.load(ws, LIB, TB).variables.get("ibias") == "6u" and se.setup.variables.get("ibias") == "6u"
      and se.setup.variables.get("cl") == "2p")

# a manager showing another workspace: the tools say so, and messages for another workspace are ignored
r = mcp(W2, [("reveal_cell", {"lib": "work", "cell": "x"}), ("refresh_manager", {})])
check("another workspace: the tool says what the manager shows", r[1]["result"]["isError"]
      and "shows another workspace" in text(r[1]), text(r[1]))
win.refresh_libraries(select="work")
pump()
ipc.send({"cmd": "reveal", "lib": LIB, "cell": "opamp", "ws": str(W2)})
pump()
check("a message for another workspace is ignored", win.current_lib().name == "work")
ipc.send({"cmd": "reveal", "lib": LIB, "cell": "opamp"})          # as xschem's menu sends it
pump()
check("a message without a workspace still works (xschem, KLayout menus)", win.current_cell() == "opamp")

root.destroy()
print("\nFAILURES", fails)
sys.exit(1 if fails else 0)
