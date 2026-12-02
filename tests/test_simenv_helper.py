"""The Simulation Environment's analyses forms and parametric sweep, in the GUI.

    python3 tests/test_simenv_helper.py WORKSPACE SHOTS_DIR

WORKSPACE has the op-amp example (fossedalab example opamp). Opens tb_opamp_ac,
sets up analyses from the forms (dialogs filled by the test), adds a swept
variable, runs the sweep and checks its results; screenshots (PNG) in SHOTS_DIR.
"""

import struct
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path

from fossedalab import analyses as an, simenv
from fossedalab.gui import simenv_window as sw
from fossedalab.workspace import Workspace

ws = Workspace(Path(sys.argv[1]))
shots = Path(sys.argv[2])
shots.mkdir(parents=True, exist_ok=True)
failures = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    if not cond:
        failures.append(name)


def pump(root, seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def shot(name):
    try:
        from PIL import Image
    except ImportError:
        return
    raw = subprocess.run("xwd -root -silent", shell=True, capture_output=True).stdout
    h = struct.unpack(">25I", raw[:100])
    hsize, w, ht, bpl, ncol = h[0], h[4], h[5], h[12], h[19]
    off = hsize + ncol * 12
    Image.frombuffer("RGB", (w, ht), raw[off:off + bpl * ht], "raw", "BGRX", bpl, 1).save(shots / f"{name}.png")


def in_dialog(cls, fill, name):
    """Run ``fill(dialog)`` and a screenshot once a dialog of ``cls`` is up, then press OK."""

    orig = cls.wait_window

    def patched(self, *a):
        self.update()
        fill(self)
        pump(self, 0.4)
        shot(name)
        self._ok()
        cls.wait_window = orig
    cls.wait_window = patched


# a setup of its own, from the default one without analyses or sweep
lib, tb = "opamp_tut", "tb_opamp_ac"
base = simenv.Setup.load(ws, lib, tb)
base.analyses, base.sweep = [], an.Sweep()
base.save(ws, lib, tb, "helper_test")
# an error box would wait for a click forever: record it instead
sw.messagebox.showerror = lambda title, msg, **kw: check(f"no error box ({msg})", False)
sw.messagebox.askyesno = lambda *a, **kw: True

root = tk.Tk()
root.withdraw()
win = sw.SimEnvWindow(root, ws, lib, tb, "helper_test")
win.geometry("1200x860+0+0")
pump(root, 1)
tabs = [win.nb.tab(t, "text") for t in win.nb.tabs()]
check("tabs Analyses and Parametric sweep", tabs[0] == "Analyses" and "Parametric sweep" in tabs)
check("no analyses: testbench's own block", "own .control block runs (op1, ac1)" in win.ana_state.cget("text"))
shot("01_analyses_empty")

# an AC analysis from the form
def fill_ac(d):
    d.vars["points"].set("20")
    d.vars["fstop"].set("1G")
in_dialog(sw.AnalysisDialog, fill_ac, "02_ac_form")
win.ana_add("ac")
check("ac added from the form", [a.command() for a in win.setup.analyses] == ["ac dec 20 1 1G"])

# a wrong value is refused, with its reason shown
def fill_bad(d):
    d.vars["fstart"].set("0")
    errs = d._current().errors()
    check("form refuses fstart=0 for dec", errs and "above 0" in errs[0])
    d.vars["fstart"].set("1")
in_dialog(sw.AnalysisDialog, fill_bad, "03_ac_form_error")
win.ana_edit() if win.ana_tree.selection() else None

# op first: add, then move up
in_dialog(sw.AnalysisDialog, lambda d: None, "04_op_form")
win.ana_add("op")
win.ana_tree.selection_set("1")
win._move(win.setup.analyses, win.ana_tree, -1, win._fill_analyses)
check("order op, ac", [a.kind for a in win.setup.analyses] == ["op", "ac"])
check("plots op1, ac1", win.setup.plots() == ["op1", "ac1"])

# outputs as expressions (the testbench's meas no longer runs)
from fossedalab import calculator as calc
M = calc.MEASURES
win.setup.outputs = [simenv.Output(n, expr=";".join(M[k].code(n, v, win.setup.plots())), scale=sc, unit=u,
                                   min=lo)
                     for n, k, v, sc, u, lo in (("a0", "gain_at", {"sig": "v(out)", "f": "10"}, 1, "dB", 55),
                                                ("ugf", "ugf", {"sig": "v(out)"}, 1e-6, "MHz", 10))]
win._fill_outputs()
pump(root)
shot("05_analyses_list")

# a swept variable from the form
def fill_sweep(d):
    d.name.set("ibias")
    d.mode.set(an.MODES["dec"])
    d.start.set("1u")
    d.stop.set("10u")
    d.n.set("4")
    pump(d, 0.2)
    check("sweep preview shows the values", "1.77828u" in d.preview.cget("text") and "10u" in d.preview.cget("text"))
in_dialog(sw.SweepDialog, fill_sweep, "06_sweep_form")
win.sw_add()
in_dialog(sw.SweepDialog, lambda d: (d.name.set("temp"), d.mode.set(an.MODES["list"]),
                                      d.values.set("-40 27 125")), "07_sweep_temp")
win.sw_add()
win.nb.select(tabs.index("Parametric sweep"))
pump(root)
check("sweep count 5 x 3", win.sw_count.cget("text") == "15 runs")
shot("08_sweep_tab")

win.run("sweep")
t0 = time.time()
while win.busy and time.time() - t0 < 600:
    pump(root, 0.5)
rs = win.last
check("sweep ran 15 points", rs is not None and rs.kind == "sweep" and len(rs.results) == 15
      and all(r.ok for r in rs.results))
nominal = rs and next((r for r in rs.results if rs.points[r.name] == {"ibias": "10u", "temp": "27"}), None)
check("ibias=10u, 27 C gives the nominal 57.61 dB / 16.17 MHz",
      nominal is not None and abs(nominal.values["a0"] - 57.61) < 0.01 and abs(nominal.values["ugf"] - 16.17e6) < 0.02e6)
win.res_tree.selection_set("ugf")
pump(root, 1)
check("sweep chart shown", rs and (Path(rs.run_dir) / "sweep_ugf.png").is_file())
shot("09_sweep_results")

# saved and loaded again
win.save()
s2 = simenv.Setup.load(ws, lib, tb, "helper_test")
check("analyses and sweep saved", [a.kind for a in s2.analyses] == ["op", "ac"]
      and [v.name for v in s2.sweep.vars] == ["ibias", "temp"])
win.ana_show()
pump(root)
shot("10_ngspice_commands")
root.destroy()
simenv.Setup.path(ws, lib, tb, "helper_test").unlink()
print("ALL PASS" if not failures else f"{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
