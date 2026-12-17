"""The MCP server (fossedalab mcp), driven over stdio as a client would.

    python3 tests/test_mcp.py TMPDIR         (inside the container: it installs the op-amp example)

Checks the protocol, the read tools, the record of the assistant's work and
its notice, the teaching rule, the course flag "assistant off", and that
nothing but JSON-RPC reaches stdout. HOME and XDG_CONFIG_HOME are inside TMPDIR.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

T = Path(sys.argv[1]).resolve()
T.mkdir(parents=True, exist_ok=True)
APP = Path(__file__).resolve().parent.parent / "app"
env = dict(os.environ, HOME=str(T / "home"), XDG_CONFIG_HOME=str(T / "home" / ".config"),
           PYTHONPATH=str(APP), FOSSEDALAB_IPC_DIR=str(T / "ipc"))      # never a real Library Manager
(T / "ipc").mkdir(parents=True, exist_ok=True)
for v in ("FOSSEDALAB_WORKSPACE", "FOSSEDALAB_WORKSPACE_SET", "FOSSEDALAB_FROM_TOOL", "FOSSEDALAB_COURSES",
          "FOSSEDALAB_COURSES_DIR"):
    env.pop(v, None)
(T / "home").mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(APP))
from fossedalab import course  # noqa: E402
from fossedalab.mcp.undo import fingerprint  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"   ({detail})" if detail and not cond else ""), flush=True)
    if not cond:
        fails.append(name)


def fl(*args, **kw):
    return subprocess.run([sys.executable, "-m", "fossedalab", *args], env=kw.get("env", env),
                          capture_output=True, text=True)


def session(ws, messages, extra_env=None, flags=()):
    """Send the messages, return (replies by id, every stdout line, stderr)."""

    e = dict(env, **(extra_env or {}))
    lines = "".join(json.dumps(m) + "\n" for m in messages)
    r = subprocess.run([sys.executable, "-m", "fossedalab", "-w", str(ws), "mcp", *flags], env=e,
                       input=lines, capture_output=True, text=True, timeout=300)
    out = [ln for ln in r.stdout.splitlines() if ln.strip()]
    replies = {}
    for ln in out:
        try:
            d = json.loads(ln)
            replies[d.get("id")] = d
        except ValueError:
            replies.setdefault("__junk", []).append(ln)
    return replies, out, r.stderr


def init(i=1, version="2025-06-18"):
    return {"jsonrpc": "2.0", "id": i, "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": {},
                       "clientInfo": {"name": "test-client", "version": "1"}}}


INITD = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def call(i, tool_, **args):
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": tool_, "arguments": args}}


def texts(reply):
    return [c.get("text", "") for c in reply["result"]["content"] if c.get("type") == "text"]


def payload(reply):
    """The JSON part of a tool result (not the notice, not the learn line)."""
    for t in texts(reply):
        try:
            return json.loads(t)
        except ValueError:
            continue
    return None


# --- a workspace with the op-amp example ---------------------------------------------
W = T / "ws"
r = fl("-w", str(W), "init")
check("workspace created", r.returncode == 0, r.stderr[-300:])
r = fl("-w", str(W), "example", "opamp")              # with the layout: DRC, LVS, PEX
check("op-amp example installed", r.returncode == 0, r.stderr[-300:])

# --- protocol --------------------------------------------------------------------------
rep, out, err = session(W, [
    init(), INITD,
    {"jsonrpc": "2.0", "id": 2, "method": "ping"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 4, "method": "no/such"},
    call(5, "workspace_info"),
    call(6, "list_cells", lib="opamp_tut"),
    call(7, "get_hierarchy", lib="opamp_tut", cell="tb_opamp_ac"),
    call(8, "read_view", lib="opamp_tut", cell="opamp", view="schematic", max_chars=1000),
    call(9, "get_setup", lib="opamp_tut", cell="tb_opamp_ac"),
    call(10, "add_note", text="The student asked what the op-amp's testbench measures."),
    call(11, "list_cells", lib="nolib"),
    call(12, "list_cells", lib="opamp_tut", bogus=1),
    call(13, "read_view", lib="opamp_tut", cell="opamp", view="layout"),
    call(14, "workspace_info"),
])
check("only JSON-RPC on stdout", "__junk" not in rep, str(rep.get("__junk"))[:200])
check("no reply to the notification", None not in rep)
i1 = rep[1]["result"]
check("initialize: version agreed", i1["protocolVersion"] == "2025-06-18")
check("initialize: tools capability", "tools" in i1["capabilities"])
check("initialize: teaching rule in the instructions",
      "guide with questions and hints" in i1.get("instructions", "")
      and "add_note" in i1.get("instructions", ""))
check("ping", rep[2].get("result") == {})
names = {t["name"] for t in rep[3]["result"]["tools"]}
check("tools/list: the read and run tools and add_note",
      {"workspace_info", "list_cells", "get_hierarchy", "read_view", "get_setup", "add_note",
       "simulate", "evaluate_output", "list_results", "get_result", "run_corners", "run_montecarlo",
       "run_sweep", "run_project", "run_drc", "run_lvs", "run_pex", "job_status", "job_log", "job_cancel"} <= names,
      names)
check("tools/list: no change tool without --allow-edit",
      not names & {"update_setup", "new_cell", "new_library", "new_view", "update_symbol", "new_testbench",
                   "install_example", "undo_last", "delete_cell", "rename_cell"}, names)
check("unknown method: -32601", rep[4].get("error", {}).get("code") == -32601)

t5 = texts(rep[5])
check("first tool result starts with the notice", t5[0].startswith("Notice: FOSSEDAlab keeps a record"))
check("the notice is not repeated", not texts(rep[14])[0].startswith("Notice:"))
info = payload(rep[5])
check("workspace_info: PDK and own library", info["pdk"] == "ihp-sg13g2"
      and any(l["name"] == "opamp_tut" and l["kind"] == "own" for l in info["libraries"]), info)
check("workspace_info: PDK libraries listed", any(l["kind"] == "pdk" for l in info["libraries"]))
check("workspace_info: read+run by default", info["server"] == {"can_edit": False, "can_delete": False})
check("learn hint with the tutorial link", any(t.startswith("learn:") and "fl=pdks" in t for t in t5))

cells = {c["cell"]: c for c in payload(rep[6])["cells"]}
check("list_cells: opamp and its testbench", "opamp" in cells and "tb_opamp_ac" in cells, list(cells))
check("list_cells: views", "schematic" in cells["opamp"]["views"] and "symbol" in cells["opamp"]["views"])
h = payload(rep[7])
check("get_hierarchy: the op-amp under the testbench", "opamp" in h["tree"] and
      any(k.endswith("opamp") for k in h["instances"]), h)
v = payload(rep[8])
check("read_view: schematic text, in parts", v["text"].startswith("v {xschem") and v.get("next_offset") == 1000, v.get("text", "")[:40])
s = payload(rep[9])
check("get_setup: variables, outputs, corners, analyses",
      all(k in s for k in ("variables", "outputs", "corners", "analyses")) and s["analyses"], list(s))
check("add_note: ok", not rep[10]["result"]["isError"])
check("unknown library: a tool error naming the libraries",
      rep[11]["result"]["isError"] and "opamp_tut" in texts(rep[11])[-1])
check("unknown argument: a tool error", rep[12]["result"]["isError"] and "unknown argument" in texts(rep[12])[-1])
check("binary layout: refused in words", rep[13]["result"]["isError"])

# --- step 2: simulate, evaluate_output, list_results, get_result ------------------------
TB = dict(lib="opamp_tut", cell="tb_opamp_ac")
rep2, out2, _ = session(W, [
    init(),
    call(2, "list_results", **TB),
    call(3, "simulate", **TB),
    call(4, "simulate", how="testbench", **TB),
    call(5, "evaluate_output", formula="vdb(out)[0]", **TB),
    call(6, "evaluate_output", formula="meas ac nosuch find vdb(nonode) at=1e6", **TB),
    call(7, "list_results", **TB),
    call(8, "get_result", with_charts=False, **TB),
    call(9, "get_result", kind="corners", **TB),
    call(10, "simulate", setup="nosuch", **TB),
])
check("step 2: only JSON-RPC on stdout", "__junk" not in rep2, str(rep2.get("__junk"))[:200])
check("list_results: nothing yet", payload(rep2[2]).get("note") == "nothing has been run yet", payload(rep2[2]))
nom = payload(rep2[3])
row = (nom or {}).get("rows", [{}])[0]
# the tutorial's numbers (IHP op-amp): A0 57.6 dB, UGF 16.17 MHz, PM 60.4 deg, 90.8 uW
check("simulate (setup): A0 57.6 dB", abs(row.get("a0", 0) - 57.61) < 0.05, row)
check("simulate (setup): UGF 16.17 MHz", abs(row.get("ugf", 0) - 16.17) < 0.02, row)
check("simulate (setup): PM 60.4 deg", abs(row.get("pm", 0) - 60.38) < 0.1, row)
check("simulate (setup): power 90.8 uW", abs(row.get("pdiss", 0) - 90.82) < 0.2, row)
check("simulate (setup): specs checked", row.get("meets_specs") is True and nom.get("yield") == 1.0)
check("simulate (setup): outputs with units and specs",
      any(o["name"] == "ugf" and o.get("unit") == "MHz" and o.get("min") == 15 for o in nom["outputs"]))
imgs = [c for c in rep2[3]["result"]["content"] if c["type"] == "image"]
check("simulate (setup): the waveform chart as an image", len(imgs) == 1 and imgs[0]["mimeType"] == "image/png"
      and len(imgs[0]["data"]) > 1000)
check("simulate (setup): learn hint names Run nominal", any("Run nominal" in t for t in texts(rep2[3])))
tb = payload(rep2[4])
check("simulate (testbench): pass, measurements in SI", tb["status"] == "pass"
      and abs(tb["measurements"].get("ugf", 0) - 16.17e6) < 0.02e6, tb)
ev = payload(rep2[5])
check("evaluate_output: vdb(out)[0] is A0", abs((ev.get("value") or 0) - 57.61) < 0.05, ev)
bad = payload(rep2[6])
check("evaluate_output: a bad formula gives errors, no value", bad.get("value") is None and bad.get("errors"), bad)
lr = payload(rep2[7])
check("list_results: the nominal run and Simulate", any(r["kind"] == "nominal" for r in lr["runs"])
      and lr["flows"].get("sim", {}).get("status") == "pass", lr)
gr = payload(rep2[8])
check("get_result: the same numbers", abs(gr["rows"][0]["a0"] - row.get("a0", 0)) < 1e-6)
check("get_result: no images when not asked", not any(c["type"] == "image" for c in rep2[8]["result"]["content"]))
check("get_result: a run that is not there, in words", rep2[9]["result"]["isError"]
      and "run it first" in texts(rep2[9])[-1])
check("simulate: an unknown setup, in words", rep2[10]["result"]["isError"] and "nosuch" in texts(rep2[10])[-1])

# --- step 3: jobs ----------------------------------------------------------------------
OP = dict(lib="opamp_tut", cell="opamp")
rep3, _, _ = session(W, [
    init(),
    call(2, "run_corners", wait=120, **TB),
    call(3, "run_montecarlo", runs=20, wait=0, **TB),
    call(4, "run_corners", **TB),
    call(5, "simulate", **TB),
    call(6, "job_status", wait=120),
    call(7, "run_drc", wait=120, **OP),
    call(8, "run_lvs", wait=120, **OP),
    call(9, "run_pex", wait=120, **OP),
    call(10, "run_project", name="opamp_char", wait=120),
    call(11, "run_montecarlo", runs=1000, wait=1, with_charts=False, **TB),
    call(12, "job_cancel"),
    call(13, "job_status", wait=0),
    call(14, "job_status", job="nosuch"),
    call(15, "run_montecarlo", variation="nosuch", **TB),
    call(16, "run_sweep", **TB),
    call(17, "run_project", name="nosuch"),
])


def job_json(reply):
    """The job status line and the result object of a job tool's answer."""
    objs = []
    for t in texts(reply):
        try:
            objs.append(json.loads(t))
        except ValueError:
            pass
    st = next((o for o in objs if "job" in o), {})
    res = next((o for o in objs if "job" not in o), st.get("result"))
    return st, res


st, co = job_json(rep3[2])
rows = {r["run"]: r for r in (co or {}).get("rows", [])}
check("run_corners: done within the wait", st.get("state") == "done", st)
check("run_corners: 15 corners", len(rows) == 15 and "tt_27C" in rows, list(rows))
check("run_corners: tt_27C is the nominal (A0 57.6 dB)", abs(rows.get("tt_27C", {}).get("a0", 0) - 57.61) < 0.05)
check("run_corners: yield against the specs", 0 <= co.get("yield", -1) <= 1)
check("run_corners: bar charts as images", sum(c["type"] == "image" for c in rep3[2]["result"]["content"]) >= 1)
st3, _ = job_json(rep3[3])
check("run_montecarlo wait=0: a running job id", st3.get("state") == "running" and st3.get("job", "").startswith("montecarlo"))
check("one job at a time: corners refused", rep3[4]["result"]["isError"] and "busy" in texts(rep3[4])[-1])
check("one job at a time: simulate refused", rep3[5]["result"]["isError"] and "busy" in texts(rep3[5])[-1])
st6, mc = job_json(rep3[6])
check("job_status: the Monte Carlo finished", st6.get("state") == "done" and st6.get("progress") == "20/20", st6)
check("Monte Carlo: statistics of 20 samples", (mc or {}).get("statistics", {}).get("vos", {}).get("n") == 20,
      (mc or {}).get("statistics"))
check("Monte Carlo: histograms as images", sum(c["type"] == "image" for c in rep3[6]["result"]["content"]) >= 1)
for i, flow, word in ((7, "drc", "DRC clean"), (8, "lvs", "LVS clean"), (9, "pex", "")):
    s, r = job_json(rep3[i])
    res = r or s.get("result", {})
    check(f"run_{flow}: pass", s.get("state") == "done" and res.get("status") == "pass" and word in res.get("summary", ""),
          res.get("summary"))
s, pr = job_json(rep3[10])
pr = pr or s.get("result", {})
check("run_project: opamp_char's four steps", len(pr.get("steps_run", []) + pr.get("steps_reused", [])) == 4, pr.keys())
check("run_project: the offset within spec", any(r["step"] == "offset" and r["output"] == "vos" and r["pass"]
                                                 for r in pr.get("table", [])))
s12, _ = job_json(rep3[12])
done_, total = (s12.get("progress", "0/0").split("/") + ["0"])[:2]
check("job_cancel: cancelled", s12.get("state") == "cancelled", s12)
check("job_cancel: stopped early", int(done_) < 1000, s12.get("progress"))
check("job_status after a cancel", job_json(rep3[13])[0].get("state") == "cancelled")
check("job_status: an unknown job, in words", rep3[14]["result"]["isError"] and "nosuch" in texts(rep3[14])[-1])
check("run_montecarlo: an unknown variation, in words", rep3[15]["result"]["isError"] and "variation" in texts(rep3[15])[-1])
check("run_sweep: nothing to sweep, in words", rep3[16]["result"]["isError"] and "sweep" in texts(rep3[16])[-1])
check("run_project: an unknown project lists them", rep3[17]["result"]["isError"] and "opamp_char" in texts(rep3[17])[-1])
left = []
for pid in os.listdir("/proc"):
    if pid.isdigit():
        try:
            if os.readlink(f"/proc/{pid}/cwd").startswith(str(W)):
                left.append(pid)
        except OSError:
            pass
check("no simulator left running in the workspace", not left, left)
check("job folders with their logs", any((W / ".fossedalab" / "jobs").glob("corners-*/job.log")))

# --- step 4: changes with --allow-edit, and undo -----------------------------------------
LIBD = W / "libs" / "opamp_tut"
SETUPF = LIBD / "tb_opamp_ac" / "tb_opamp_ac.simenv.json"
lib_before, setup_before, libfile_before = fingerprint(LIBD), SETUPF.read_bytes(), (W / "fossedalab.lib").read_text()
EDIT = ("--allow-edit",)
rep4, _, _ = session(W, [
    init(),
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    call(3, "update_setup", variables={"x_mcp": "1"}, outputs=[{"name": "ugf", "min": 16}], **TB),
    call(4, "simulate", with_charts=False, **TB),
    call(5, "update_setup", outputs=[{"name": "ugf", "min": 17}], **TB),
    call(6, "simulate", with_charts=False, **TB),
    call(7, "update_setup", corners=[{"name": "tt_27C", "mos": "nosuch"}], **TB),
    call(8, "update_setup", lib="sg13g2_stdcell", cell="sg13g2_inv_1", variables={"a": "1"}),
    call(9, "undo_last"),
    call(10, "undo_last"),
    call(11, "new_cell", lib="opamp_tut", cell="inv_mcp", views=["schematic", "notes"]),
    call(12, "update_symbol", lib="opamp_tut", cell="inv_mcp"),
    call(13, "new_testbench", lib="opamp_tut", cell="opamp", name="tb_mcp"),
    call(14, "new_library", name="mylib"),
    call(15, "workspace_info"),
    call(16, "undo_last"), call(17, "undo_last"), call(18, "undo_last"),
    call(19, "undo_last"),
], flags=EDIT)
names4 = {x["name"] for x in rep4[2]["result"]["tools"]}
check("--allow-edit: the change tools and undo", {"update_setup", "new_cell", "new_library", "new_view", "update_symbol",
                                                  "new_testbench", "install_example", "undo_last"} <= names4, names4)
check("--allow-edit alone: no delete or rename", not names4 & {"delete_cell", "rename_cell"})
check("--allow-edit: the rule says so", "You may change setups" in rep4[1]["result"]["instructions"])
check("update_setup: saved", not rep4[3]["result"]["isError"] and any("simenv.json" in f for f in payload(rep4[3])["changed"]),
      texts(rep4[3]))
r4 = payload(rep4[4])["rows"][0]
check("the new spec is used: ugf >= 16 passes", r4.get("meets_specs") is True, r4)
r6 = payload(rep4[6])["rows"][0]
check("the new spec is used: ugf >= 17 fails", r6.get("meets_specs") is False and "ugf" in r6.get("fails", []), r6)
check("update_setup: a model section the PDK lacks, in words", rep4[7]["result"]["isError"]
      and "not a model section" in texts(rep4[7])[-1])
check("update_setup: a PDK library cannot change", rep4[8]["result"]["isError"]
      and "own libraries" in texts(rep4[8])[-1])
check("undo_last twice: the setup file as it was, byte for byte",
      not rep4[9]["result"]["isError"] and not rep4[10]["result"]["isError"])
check("new_cell with views", not rep4[11]["result"]["isError"]
      and {"libs/opamp_tut/inv_mcp"} <= set(payload(rep4[11])["changed"]), texts(rep4[11]))
check("update_symbol: no pins, refused in words", rep4[12]["result"]["isError"] and "pins" in texts(rep4[12])[-1])
check("new_testbench", not rep4[13]["result"]["isError"], texts(rep4[13]))
check("new_library", not rep4[14]["result"]["isError"]
      and any(l["name"] == "mylib" for l in payload(rep4[15])["libraries"]))
check("workspace_info: can edit", payload(rep4[15])["server"]["can_edit"] is True)
check("undo: the library, the testbench and the cell undone", all(not rep4[i]["result"]["isError"] for i in (16, 17, 18)),
      [texts(rep4[i])[-1][:120] for i in (16, 17, 18)])
check("a refused change left nothing to undo (update_symbol)", rep4[19]["result"]["isError"]
      and "nothing to undo" in texts(rep4[19])[-1], texts(rep4[19]))
check("after undo: the setup file byte for byte", SETUPF.read_bytes() == setup_before)
check("after undo: the library folder as it was", fingerprint(LIBD) == lib_before)
check("after undo: fossedalab.lib as it was, no libs/mylib",
      (W / "fossedalab.lib").read_text() == libfile_before and not (W / "libs" / "mylib").exists())
rep4b, _, _ = session(W, [init(), call(2, "undo_last")], flags=EDIT)
check("undo with nothing left, in words", rep4b[2]["result"]["isError"] and "nothing to undo" in texts(rep4b[2])[-1])

# destructive: rename the op-amp (its testbenches follow), delete a cell, undo both
DEST = ("--allow-edit", "--allow-destructive")
rep5, _, _ = session(W, [
    init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    call(3, "rename_cell", lib="opamp_tut", cell="opamp", new_name="opamp_r"),
    call(4, "get_hierarchy", **TB),
    call(5, "delete_cell", lib="opamp_tut", cell="tb_opamp_tran"),
    call(6, "list_cells", lib="opamp_tut"),
    call(7, "undo_last"), call(8, "undo_last"),
], flags=DEST)
names5 = {x["name"] for x in rep5[2]["result"]["tools"]}
check("--allow-destructive: delete and rename", {"delete_cell", "rename_cell"} <= names5)
d5 = [x for x in rep5[2]["result"]["tools"] if x["name"] == "delete_cell"][0]
check("delete_cell is marked destructive", d5["annotations"]["destructiveHint"] is True)
check("rename_cell: the testbench uses the new name", not rep5[3]["result"]["isError"]
      and "opamp_r" in payload(rep5[4])["tree"], texts(rep5[3]))
cells5 = {c["cell"] for c in payload(rep5[6])["cells"]}
check("delete_cell: gone", "tb_opamp_tran" not in cells5 and "opamp_r" in cells5, cells5)
check("undo rename and delete: the library as it was", not rep5[7]["result"]["isError"]
      and not rep5[8]["result"]["isError"] and fingerprint(LIBD) == lib_before)
rep6, _, _ = session(W, [init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}], flags=("--allow-destructive",))
check("--allow-destructive needs --allow-edit", not {x["name"] for x in rep6[2]["result"]["tools"]} & {"delete_cell", "update_setup"})

# someone changes the file after the assistant: undo refuses and changes nothing
rep7, _, _ = session(W, [init(), call(2, "update_setup", variables={"x_mcp": "2"}, **TB)], flags=EDIT)
SETUPF.write_text(SETUPF.read_text().replace('"x_mcp": "2"', '"x_mcp": "3"'))
by_hand = SETUPF.read_bytes()
rep7b, _, _ = session(W, [init(), call(2, "undo_last")], flags=EDIT)
check("undo after a change by hand: refused in words", rep7b[2]["result"]["isError"]
      and "changed since" in texts(rep7b[2])[-1], texts(rep7b[2]))
check("undo after a change by hand: the file kept", SETUPF.read_bytes() == by_hand)
SETUPF.write_bytes(setup_before)                        # back as it was, for what follows

# --- other workspaces: copy_library, move_library, list_workspaces ------------------------
W2 = T / "home" / "ws2"                                  # the person's other workspace (same PDK)
check("second workspace", fl("-w", str(W2), "init").returncode == 0)
W3 = T / "home" / "ws_sky"                               # another PDK
r3 = fl("-w", str(W3), "init", "--pdk", "sky130A")
W4 = T / "elsewhere"                                     # outside the home folder
fl("-w", str(W4), "init")
w2_before = fingerprint(W2)
WORKD = W / "libs" / "work" / "uses_opamp"
rep8, _, _ = session(W, [
    init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    call(3, "list_workspaces"),
    call(4, "copy_library", libs=["opamp_tut"], to_workspace=str(W2)),
    call(5, "copy_library", libs=["opamp_tut"], to_workspace=str(W2)),
    call(6, "copy_library", libs=["opamp_tut"], to_workspace=str(W2), rename={"opamp_tut": "opamp_b"}),
    call(7, "copy_library", libs=["opamp_tut"], to_workspace=str(W3)),
    call(8, "copy_library", libs=["opamp_tut"], to_workspace=str(W4)),
    call(9, "copy_library", libs=["opamp_tut"], to_workspace=str(W)),
    call(10, "copy_library", libs=["sg13g2_stdcell"], to_workspace=str(W2)),
], flags=EDIT)
names8 = {x["name"] for x in rep8[2]["result"]["tools"]}
check("copy_library with --allow-edit; move_library not without --allow-destructive",
      "copy_library" in names8 and "move_library" not in names8)
lw = payload(rep8[3])
check("list_workspaces: this one, with its PDK", any(x["this one"] and x["pdk"] == "ihp-sg13g2"
                                                     for x in lw["workspaces"]), lw)
check("copy_library: copied", not rep8[4]["result"]["isError"]
      and payload(rep8[4])["libraries there"] == ["opamp_tut"], texts(rep8[4]))
check("copy_library: a name taken there, in words", rep8[5]["result"]["isError"]
      and "already exists" in texts(rep8[5])[-1], texts(rep8[5]))
check("copy_library: renamed", not rep8[6]["result"]["isError"] and (W2 / "libs" / "opamp_b" / "opamp").is_dir())
tb_b = (W2 / "libs" / "opamp_b" / "tb_opamp_ac" / "tb_opamp_ac.sch").read_text() \
    if (W2 / "libs" / "opamp_b").is_dir() else ""
check("copy_library: references follow the rename", "C {opamp_b/opamp/opamp.sym}" in tb_b
      and "opamp_tut/" not in tb_b)
check("copy_library: another PDK refused, in words", (r3.returncode != 0) or (
    rep8[7]["result"]["isError"] and "same PDK" in texts(rep8[7])[-1]), texts(rep8[7]))
check("copy_library: outside the home refused", rep8[8]["result"]["isError"]
      and "outside the home" in texts(rep8[8])[-1], texts(rep8[8]))
check("copy_library: not into this workspace", rep8[9]["result"]["isError"] and "this workspace" in texts(rep8[9])[-1])
check("copy_library: a PDK library refused", rep8[10]["result"]["isError"] and "own libraries" in texts(rep8[10])[-1])
log2 = W2 / ".fossedalab" / "assistant" / "log.jsonl"
ev2 = [json.loads(x) for x in log2.read_text().splitlines()] if log2.is_file() else []
check("the other workspace's record says it", any(e["event"] == "change" and "copy opamp_tut" in e["what"]
                                                  for e in ev2)
      and any(e.get("from_workspace") == str(W.resolve()) for e in ev2), ev2[:2])
rep8u, _, _ = session(W, [init(), call(11, "undo_last"), call(12, "undo_last")], flags=EDIT)
check("undo_last twice: the other workspace's libraries as they were",
      not rep8u[11]["result"]["isError"] and not rep8u[12]["result"]["isError"]
      and not (W2 / "libs" / "opamp_tut").exists() and not (W2 / "libs" / "opamp_b").exists()
      and "opamp_tut" not in (W2 / "fossedalab.lib").read_text())

# move: refused while another library uses it; a new library moves and comes back with undo
WORKD.mkdir(parents=True, exist_ok=True)
(WORKD / "uses_opamp.sch").write_text("v {xschem version=3.4.5 file_version=1.2}\n"
                                      "C {opamp_tut/opamp/opamp.sym} 0 0 0 0 {name=x1}\n")
lib_w = (W / "fossedalab.lib").read_text()
rep9, _, _ = session(W, [
    init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    call(3, "move_library", libs=["opamp_tut"], to_workspace=str(W2)),
    call(4, "new_library", name="mv_lib"),
    call(5, "new_cell", lib="mv_lib", cell="c1", views=["schematic"]),
    call(6, "move_library", libs=["mv_lib"], to_workspace=str(W2)),
    call(7, "list_cells", lib="mv_lib"),
], flags=DEST)
check("move_library with --allow-destructive, marked destructive",
      [x for x in rep9[2]["result"]["tools"] if x["name"] == "move_library"][0]["annotations"]["destructiveHint"])
check("move_library: refused while another library uses it", rep9[3]["result"]["isError"]
      and "work here uses opamp_tut" in texts(rep9[3])[-1], texts(rep9[3]))
check("move_library: moved", not rep9[6]["result"]["isError"] and not (W / "libs" / "mv_lib").exists()
      and (W2 / "libs" / "mv_lib" / "c1" / "c1.sch").is_file(), texts(rep9[6]))
check("move_library: gone from here", rep9[7]["result"]["isError"])
rep9b, _, _ = session(W, [init(), call(2, "undo_last"), call(3, "list_cells", lib="mv_lib")], flags=DEST)
check("undo the move: back here, gone there", not rep9b[2]["result"]["isError"]
      and (W / "libs" / "mv_lib" / "c1" / "c1.sch").is_file() and not (W2 / "libs" / "mv_lib").exists()
      and "mv_lib" not in (W2 / "fossedalab.lib").read_text(), texts(rep9b[2]))
rep9c, _, _ = session(W, [init(), call(2, "undo_last"), call(3, "undo_last")], flags=DEST)
check("undo the new cell and library: this workspace as it was", (W / "fossedalab.lib").read_text() == lib_w
      and not (W / "libs" / "mv_lib").exists())
import shutil as _sh
_sh.rmtree(WORKD)

# --- PDKs: detect_pdk (read), add_pdk (--allow-pdk, not students), test_pdk (a job) -------
FAKE = T / "home" / "pdks" / "fakepdk"
(FAKE / "libs.tech" / "ngspice").mkdir(parents=True, exist_ok=True)
(FAKE / "libs.ref").mkdir(exist_ok=True)
USERPDK = T / "home" / ".config" / "fossedalab" / "pdks" / "fakepdk.toml"
rep10, _, _ = session(W, [
    init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    call(3, "detect_pdk", folder=str(FAKE)),
    call(4, "detect_pdk", folder=str(T / "home")),
    call(5, "detect_pdk", folder=str(FAKE), name="ihp-sg13g2"),
])
names10 = {x["name"] for x in rep10[2]["result"]["tools"]}
check("read+run: detect_pdk and test_pdk, no add_pdk", {"detect_pdk", "test_pdk"} <= names10
      and "add_pdk" not in names10)
d10 = payload(rep10[3])
check("detect_pdk: what to check, the description, the caution",
      d10["name"] == "fakepdk" and any("no corners" in n for n in d10["check"])
      and 'name = "fakepdk"' in d10["description_toml"] and "Tools > Add a PDK" in d10["caution"], d10)
check("detect_pdk: not a PDK folder, in words", rep10[4]["result"]["isError"] and "libs.tech" in texts(rep10[4])[-1])
check("detect_pdk: a known name refused", rep10[5]["result"]["isError"] and "already knows" in texts(rep10[5])[-1])
check("detect_pdk wrote nothing", not USERPDK.exists())
PDKF = ("--allow-edit", "--allow-pdk")
rep11, _, _ = session(W, [
    init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    call(3, "add_pdk", folder=str(FAKE), title="A fake PDK"),
    call(4, "add_pdk", folder=str(FAKE)),
    call(5, "workspace_info"),
], flags=PDKF)
check("--allow-pdk: add_pdk offered", "add_pdk" in {x["name"] for x in rep11[2]["result"]["tools"]})
check("add_pdk: saved for this user only", not rep11[3]["result"]["isError"] and USERPDK.is_file()
      and "sudo cp" in payload(rep11[3])["for everybody"], texts(rep11[3]))
check("add_pdk: never replaces a known one", rep11[4]["result"]["isError"] and "already" in texts(rep11[4])[-1],
      texts(rep11[4]))
check("add_pdk: this workspace keeps its PDK", payload(rep11[5])["pdk"] == "ihp-sg13g2")
rep11u, _, _ = session(W, [init(), call(6, "undo_last")], flags=PDKF)
check("undo_last: the description removed", not rep11u[6]["result"]["isError"] and not USERPDK.exists())
rep12, _, _ = session(W, [init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}], flags=("--allow-pdk",))
check("--allow-pdk needs --allow-edit", "add_pdk" not in {x["name"] for x in rep12[2]["result"]["tools"]})
rep13, _, _ = session(W, [init(), call(2, "add_pdk", folder=str(FAKE))], {"FOSSEDALAB_COURSES": "lab2"}, flags=PDKF)
check("add_pdk: refused for students", rep13[2]["result"]["isError"] and "students" in texts(rep13[2])[-1]
      and not USERPDK.exists())
rep14, _, _ = session(W, [init(), call(2, "test_pdk", name="ihp-sg13g2", wait=120)])
t14 = next((json.loads(t) for t in texts(rep14[2]) if t.startswith("{") and '"passed"' in t), None)
check("test_pdk: the IHP self-test passes, as a job", t14 is not None and t14.get("passed") is True,
      texts(rep14[2]))

# --- install_example: the supervisor's example (teachers only), undone with its projects -----
proj_before = fingerprint(W / "projects")
lib_w2 = (W / "fossedalab.lib").read_text()
rep15, _, _ = session(W, [init(), call(2, "install_example", lib="sup_tut", with_layout=False, supervisor=True)],
                      {"FOSSEDALAB_COURSES": "lab2"}, flags=EDIT)
check("install_example supervisor: refused for students", rep15[2]["result"]["isError"]
      and "for teachers" in texts(rep15[2])[-1] and not (W / "libs" / "sup_tut").exists())
rep16, _, _ = session(W, [init(), call(2, "install_example", lib="sup_tut", with_layout=False, supervisor=True)],
                      flags=EDIT)
check("install_example supervisor: the walkthroughs' setups and project",
      not rep16[2]["result"]["isError"] and (W / "libs" / "sup_tut" / "tb_opamp_ac" / "tb_opamp_ac.sweep.simenv.json").is_file()
      and (W / "projects" / "my_datasheet.project.json").is_file(), texts(rep16[2])[-1][:300])
rep16u, _, _ = session(W, [init(), call(2, "undo_last")], flags=EDIT)
check("undo install_example: library, fossedalab.lib and projects as they were",
      not rep16u[2]["result"]["isError"] and not (W / "libs" / "sup_tut").exists()
      and (W / "fossedalab.lib").read_text() == lib_w2 and fingerprint(W / "projects") == proj_before,
      texts(rep16u[2])[-1][:300])

# --- the record ------------------------------------------------------------------------
log = W / ".fossedalab" / "assistant" / "log.jsonl"
ev_all = [json.loads(l) for l in log.read_text().splitlines()]
ev = [e for e in ev_all if e["session"] == ev_all[0]["session"]]
res2 = [e for e in ev_all if e["event"] == "result"]
check("record: job results with their job id", any(e["tool"] == "run_corners" and e.get("job", "").startswith("corners")
                                                   and e.get("failing_runs") is not None for e in res2)
      and any(e["tool"] == "run_drc" and e.get("status") == "pass" for e in res2))
check("record: changes with their undo number", any(e["event"] == "change" and e["tool"] == "update_setup"
                                                    and e.get("undo") for e in ev_all)
      and any(e["event"] == "undo" for e in ev_all))
check("record: the run's numbers", any(e["tool"] == "simulate" and abs(e.get("values", {}).get("ugf", 0) - 16.17) < 0.02
                                       for e in res2), res2[:1])
check("record: a session line with the client", ev[0]["event"] == "session" and ev[0]["client"]["name"] == "test-client")
tools_logged = [e["tool"] for e in ev if e["event"] == "tool"]
check("record: every tool call", tools_logged.count("workspace_info") == 2 and "get_setup" in tools_logged
      and len(tools_logged) == 10, tools_logged)
check("record: the note", any(e["event"] == "note" and "testbench" in e["text"] for e in ev))
check("record: errors marked", any(e["event"] == "tool" and not e["ok"] and e["tool"] == "list_cells" for e in ev))
rep, _, _ = session(W, [init(), call(2, "workspace_info")])
ev2 = [json.loads(l) for l in log.read_text().splitlines()]
check("record: a new session is appended, the earlier ones kept", ev2[:len(ev_all)] == ev_all
      and len(ev2) == len(ev_all) + 2 and ev2[-2]["event"] == "session" and ev2[-2]["session"] != ev[0]["session"])

# --- students and the course flag ------------------------------------------------------
C = T / "courses"
C.mkdir(exist_ok=True)
(C / "index").write_text("# id state access pdk=<pdk> assistant=<on|off> title\n"
                         "exam1 active rX pdk=ihp-sg13g2 assistant=off Analog design exam\n"
                         "lab2 active rX pdk=ihp-sg13g2 assistant=on Analog lab\n"
                         "old active rX pdk=sky130A Old index line\n")
os.environ["FOSSEDALAB_COURSES_DIR"] = str(C)
idx = {e["id"]: e for e in course.public_index()}
check("index: assistant read", idx["exam1"]["assistant"] == "off" and idx["lab2"]["assistant"] == "on")
check("index: title kept", idx["exam1"]["title"] == "Analog design exam" and idx["old"]["title"] == "Old index line")
check("index: an older line means on", idx["old"]["assistant"] == "on" and idx["old"]["pdk"] == "sky130A")

rep, _, _ = session(W, [init(), call(2, "workspace_info")],
                    {"FOSSEDALAB_COURSES": "lab2", "FOSSEDALAB_COURSES_DIR": str(C)})
check("student: the notice names the teacher", "Your teacher can read it" in texts(rep[2])[0])
check("student: the rule asks to say it", "their teacher can read that record" in rep[1]["result"]["instructions"])

n_before = len(log.read_text().splitlines())
rep, _, _ = session(W, [init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, call(3, "workspace_info")],
                    {"FOSSEDALAB_COURSES": "lab2;exam1", "FOSSEDALAB_COURSES_DIR": str(C)})
check("exam: initialize still answers", "result" in rep[1] and "turned off" in rep[1]["result"].get("instructions", ""))
check("exam: only the explaining tool", [t["name"] for t in rep[2]["result"]["tools"]] == ["workspace_info"])
check("exam: the call says why", rep[3]["result"]["isError"] and
      any("turned off for course exam1 (Analog design exam)" in t for t in texts(rep[3])))
last = json.loads(log.read_text().splitlines()[-1])
check("exam: the attempt is recorded", len(log.read_text().splitlines()) == n_before + 1
      and "turned off" in last.get("blocked", ""))

# --- a course file with the keyword ----------------------------------------------------
c = course.Course(id="exam1", teachers=["teacher1"], assistant="off")
c2 = course.Course.parse(c.text())
check("course file: assistant off written and read", "assistant off" in c.text() and c2.assistant == "off")
check("course file: on is not written", "assistant" not in course.Course(id="x", teachers=["t"]).text())
check("course file: bad value refused", any("assistant" in p for p in
                                            course.Course(id="x", teachers=["t"], assistant="maybe").problems()))
check("course changes: in words", "AI assistant: on -> off" in course.changes(
    course.Course(id="x", teachers=["t"]), course.Course(id="x", teachers=["t"], assistant="off")))

# --- not a workspace ---------------------------------------------------------------------
rep, _, _ = session(T / "nothing", [init(), call(2, "workspace_info")])
check("no workspace: says so, creates nothing", rep[2]["result"]["isError"] and not (T / "nothing").exists())

# GUI tools without a Library Manager: refused, in words (tests/test_gui_tools.py has one running)
rep17, _, _ = session(W, [init(), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                          call(3, "reveal_cell", lib="opamp_tut", cell="opamp")])
check("GUI tools offered by default", {"reveal_cell", "open_view", "open_simenv", "refresh_manager"}
      <= {x["name"] for x in rep17[2]["result"]["tools"]})
check("reveal_cell without a Library Manager: says so", rep17[3]["result"]["isError"]
      and "no Library Manager is running" in texts(rep17[3])[-1], texts(rep17[3]))

# -w after the subcommand, as in the README's "claude mcp add ... fossedalab mcp -w ~/fossedalab"
r = subprocess.run([sys.executable, "-m", "fossedalab", "mcp", "-w", str(W)], env=env, capture_output=True, text=True,
                   input=json.dumps(init()) + "\n", timeout=120)
check("mcp -w WORKSPACE (after the subcommand) works", r.returncode == 0 and '"serverInfo"' in r.stdout, r.stderr[-300:])

# --print-setup: the commands for Claude Code (here and over ssh) and Claude Desktop; starts nothing
e2 = dict(env, FOSSEDALAB_PREFIX="/opt/fl", FOSSEDALAB_SETUP_ENV=" FOSSEDALAB_RUNTIME=podman")
r = subprocess.run([sys.executable, "-m", "fossedalab", "mcp", "-w", str(W), "--allow-edit", "--print-setup"],
                   env=e2, capture_output=True, text=True, timeout=60)
check("--print-setup: claude mcp add with the runner, the workspace and the flags",
      r.returncode == 0 and f"-e FOSSEDALAB_RUNTIME=podman -- /opt/fl/bin/fossedalab-run fossedalab mcp -w {W} --allow-edit"
      in r.stdout, r.stdout[-400:] + r.stderr[-300:])
check("--print-setup: the ssh form and Claude Desktop's JSON",
      "ssh -T -o BatchMode=yes" in r.stdout and '"mcpServers"' in r.stdout and '"serverInfo"' not in r.stdout)

print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
