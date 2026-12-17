"""Build the tutorial's op-amp example from scratch, run every flow, and take
the tutorial's screenshots from the real programs.

Not run directly: use ``fossedalab shots`` or, in the Library Manager,
Tools > Retake tutorial screenshots (see examples/capture.py), which start it
on a display of its own:

    python3 -m fossedalab.examples.shots WORKDIR IMGDIR [PDK]

WORKDIR gets a fresh workspace and results.json (every number the tutorial
quotes); IMGDIR the screenshots. PDK: the workspace's (default IHP SG13G2);
for a PDK whose op-amp has no layout generator yet, the layout parts (DRC,
LVS, extraction, post-layout, KLayout) are left out.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path

from PIL import Image

from fossedalab import simenv, flows, tools
from fossedalab import project as pj
from fossedalab.examples import opamp, opamp_char, tour
from fossedalab.gui import style
from fossedalab.gui.simenv_window import SimEnvWindow
from fossedalab.gui.app import MainWindow
from fossedalab.gui.flow_window import FlowWindow
from fossedalab.gui.hierarchy_window import HierarchyWindow
from fossedalab.workspace import Workspace

work = Path(sys.argv[1])
img = Path(sys.argv[2])
MARK = ".fossedalab-shots"
# Start from scratch, but only ever delete a folder this script made.
if work.exists():
    if not (work / MARK).exists() and any(work.iterdir()):
        sys.exit(f"{work} exists and was not made by 'fossedalab shots': choose another folder")
    shutil.rmtree(work)
work.mkdir(parents=True)
(work / MARK).write_text("made by fossedalab shots: deleted at every run\n")
img.mkdir(parents=True, exist_ok=True)
for old_png in img.glob("*.png"):
    old_png.unlink()
ws = Workspace(work / "fossedalab")
PDK = sys.argv[3] if len(sys.argv) > 3 else "ihp-sg13g2"
ws.init(PDK)
LIB = "opamp_tut"
quiet = lambda s: None  # noqa: E731
numbers: dict = {}


# --- screenshots ---------------------------------------------------------------------

def screen() -> Image.Image:
    raw = subprocess.run("xwd -root -silent", shell=True, capture_output=True).stdout
    import struct
    h = struct.unpack(">25I", raw[:100])
    hsize, w, ht, bpl, ncol = h[0], h[4], h[5], h[12], h[19]
    off = hsize + ncol * 12
    return Image.frombuffer("RGB", (w, ht), raw[off:off + bpl * ht], "raw", "BGRX", bpl, 1)


def save(im: Image.Image, name: str, max_w: int = 1200) -> None:
    if im.width > max_w:
        im = im.resize((max_w, int(im.height * max_w / im.width)), Image.LANCZOS)
    im.save(img / f"{name}.png", optimize=True)
    print("  shot", name, im.size, flush=True)


def pump(root, seconds=0.6):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def mask_paths(w) -> None:
    """This machine's folders out of a window's texts: the workspace becomes
    ~/fossedalab, also where it is shown shortened ("...shots/work/fossedalab")."""

    real = [str(ws.root.resolve()), str(ws.root)]
    tail = re.compile(r"(?:…|\.\.\.)?/?[^\s]*" + re.escape(str(ws.root)[-24:]))

    def clean(t: str) -> str:
        for r in real:
            t = t.replace(r, "~/fossedalab")
        return tail.sub("~/fossedalab", t)

    for c in w.winfo_children():
        mask_paths(c)
    try:
        if isinstance(w, tk.Text):
            txt = w.get("1.0", "end-1c")
            new = clean(txt)
            if new != txt:
                state = w.cget("state")
                w.configure(state="normal")
                w.delete("1.0", "end")
                w.insert("1.0", new)
                w.configure(state=state)
        elif "text" in w.keys():
            t = str(w.cget("text"))
            if clean(t) != t:
                w.configure(text=clean(t))
    except tk.TclError:
        pass


def grab_tk(win, name: str, root) -> None:
    win.lift()
    pump(root, 0.8)
    mask_paths(win)
    win.update()
    x, y, w, h = win.winfo_rootx(), win.winfo_rooty(), win.winfo_width(), win.winfo_height()
    save(screen().crop((x, y, x + w, y + h)), name)


def x_window(title_re: str, timeout: float = 30):
    """Geometry (x, y, w, h) of the biggest top window whose title matches."""
    end = time.time() + timeout
    while time.time() < end:
        out = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True).stdout
        best = None
        for line in out.splitlines():
            m = re.search(r'"([^"]*)".*?(\d+)x(\d+)\+(-?\d+)\+(-?\d+)\s+\+(-?\d+)\+(-?\d+)', line)
            if m and re.search(title_re, m.group(1)):
                w, h, ax, ay = int(m.group(2)), int(m.group(3)), int(m.group(6)), int(m.group(7))
                if w > 300 and h > 200 and (best is None or w * h > best[2] * best[3]):
                    best = (ax, ay, w, h)
        if best:
            return best
        time.sleep(0.5)
    raise RuntimeError(f"no window {title_re}")


def grab_app(proc, title_re: str, name: str, wait: float = 4) -> None:
    time.sleep(wait)
    x, y, w, h = x_window(title_re)
    time.sleep(1.5)
    save(screen().crop((x, y, x + w, y + h)), name)
    proc.kill()
    proc.wait()


def xschem(path: Path, name: str, wait: float = 5) -> None:
    rc, env = tools.xschem_setup(ws)
    size = "wm geometry [xschem get top_path] 1400x880+0+0; after 800 {xschem zoom_full}"
    p = subprocess.Popen(["xschem", "--rcfile", str(rc), "--command", size, str(path)],
                         cwd=path.parent, env={**__import__("os").environ, **env},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    grab_app(p, r"xschem", name, wait)


# --- build and run ---------------------------------------------------------------------

print("building the example", flush=True)
for line in opamp.build(ws, LIB):
    print(" ", line)
lib = ws.library(LIB)
K = opamp.KIT                    # the PDK's op-amp kit, chosen by build()

print("flows", flush=True)
for tb in ("tb_opamp_ac", "tb_opamp_tran"):
    r = flows.simulate(ws, LIB, tb, echo=quiet)
    numbers[tb] = simenv.parse_results(Path(r.log).read_text())
if K.layout:
    for f in ("drc", "lvs", "pex"):
        r = flows.FLOWS[f](ws, LIB, "opamp", echo=quiet)
        numbers[f] = r.summary
        print(" ", f, r.summary, flush=True)
    post = {}
    for tb in ("tb_opamp_ac", "tb_opamp_tran"):
        r = flows.simulate(ws, LIB, tb, use_extracted=["opamp"], echo=quiet)
        post[tb] = simenv.parse_results(Path(r.log).read_text())
    numbers["postlayout"] = post
    for tb in ("tb_opamp_ac", "tb_opamp_tran"):       # back to the schematic results for the graphs
        flows.simulate(ws, LIB, tb, echo=quiet)

rs_c = simenv.run_corners(ws, LIB, "tb_opamp_ac", echo=quiet)
numbers["corners"] = {r.name: r.values for r in rs_c.results}
rs_mc = simenv.run_montecarlo(ws, LIB, "tb_opamp_ac", echo=quiet)
numbers["mc"] = {o.name: rs_mc.stats(o.name) for o in rs_mc.outputs}
numbers["mc_yield"] = rs_mc.yield_()
for f in ("hist_vos", "hist_pm", "hist_ugf", "waves"):
    shutil.copy(Path(rs_mc.run_dir) / f"{f}.png", img / f"mc_{f}.png")
for f in ("bars_pm", "bars_ugf", "bars_vos", "waves"):
    shutil.copy(Path(rs_c.run_dir) / f"{f}.png", img / f"corners_{f}.png")
rs_t = simenv.run_corners(ws, LIB, "tb_opamp_tran", echo=quiet)
numbers["corners_tran"] = {r.name: r.values for r in rs_t.results}
shutil.copy(Path(rs_t.run_dir) / "waves.png", img / "corners_tran_waves.png")

print("verilog-a", flush=True)
# the op-amp's Verilog-A view, simulated by the setup "model" of the same testbench
numbers["va_compile"] = flows.compile_va(ws, LIB, "opamp", echo=quiet).summary
va = simenv.Setup.load(ws, LIB, "tb_opamp_ac", "model")
numbers["va_nominal"] = simenv.run_nominal(ws, LIB, "tb_opamp_ac", va, echo=quiet).results[0].values
mc = numbers["mc"]
va.variables.update({
    "A0dB_mean": f"{mc['a0']['mean']:.4g}", "A0dB_sd": f"{mc['a0']['std']:.3g}",
    "GBW_mean": f"{mc['ugf']['mean']:.4g}", "GBW_sd": f"{mc['ugf']['std']:.3g}",
    "VOS_mean": f"{mc['vos']['mean'] + (K.vcm - K.vdd / 2) / 10 ** (mc['a0']['mean'] / 20):.3g}",
    "VOS_sd": f"{mc['vos']['std']:.3g}"})
va.save(ws, LIB, "tb_opamp_ac")
numbers["va_vars"] = va.variables
rs_va = simenv.run_montecarlo(ws, LIB, "tb_opamp_ac", va, echo=quiet)
numbers["va_mc"] = {o.name: rs_va.stats(o.name) for o in rs_va.outputs}
for f in ("hist_vos", "hist_pm"):
    shutil.copy(Path(rs_va.run_dir) / f"{f}.png", img / f"va_mc_{f}.png")

print("project", flush=True)
# the open-loop testbench alone (vos = 0): most chips end up at a rail
rs_ol = simenv.run_montecarlo(ws, LIB, "tb_opamp_ol", echo=quiet)
numbers["ol_alone"] = {o.name: rs_ol.stats(o.name) for o in rs_ol.outputs}
numbers["ol_alone_yield"] = rs_ol.yield_()
shutil.copy(Path(rs_ol.run_dir) / "hist_vout.png", img / "ol_alone_hist_vout.png")
prj = pj.Project.load(ws, opamp.PROJECT)
prj_res = pj.run(ws, prj, echo=quiet)
numbers["project"] = {name: {"stats": {o.name: r.rs.stats(o.name) for o in r.outputs},
                             "yield": r.rs.yield_(),
                             "tt_27C": next((x.values for x in r.rs.results if x.name == "tt_27C"), None)}
                      for name, r in prj_res.items()}
# the extended example: the whole datasheet
full_res = pj.run(ws, pj.Project.load(ws, opamp_char.PROJECT), echo=quiet)
numbers["full"] = {name: {"stats": {o.name: o.shown_stats(r.rs.stats(o.name)) for o in r.outputs},
                          "tt_27C": next((x.values for x in r.rs.results if x.name == "tt_27C"), None),
                          "pass": {o.name: sum(1 for v in r.rs.column(o.name) if o.passes(v)) for o in r.outputs},
                          "runs": len(r.rs.results)}
                   for name, r in full_res.items()}
for step, f, name in (("noise", "waves", "full_noise_waves"), ("range", "waves", "full_range_waves"),
                      ("cmrr_mc", "hist_cmrr", "full_cmrr_mc_hist"), ("gain", "bars_ugf", "full_gain_bars_ugf")):
    shutil.copy(Path(full_res[step].rs.run_dir) / f"{f}.png", img / f"{name}.png")
# the step-by-step guide of chapter 13 (parts 13.1 to 13.4), done as a student would
guide = opamp_char.build_guide(ws, LIB)
guide_res = pj.run(ws, guide, echo=quiet)
numbers["guide_same_as_full"] = all(
    guide_res[st].rs.column(o) == full_res[st].rs.column(o)
    for st, o in (("offset", "pdiss"), ("gain", "a0"), ("cmrr", "cmrr"), ("cmrr_mc", "cmrr")))
(work / "results.json").write_text(json.dumps(numbers, indent=1, default=str))

# --- program windows ---------------------------------------------------------------------

print("screenshots", flush=True)
cd = lib.path
xschem(cd / "opamp" / "opamp.sch", "xschem_opamp")
xschem(cd / "opamp" / "opamp.sym", "xschem_opamp_symbol")
xschem(cd / "tb_opamp_ac" / "tb_opamp_ac.sch", "xschem_tb_ac", wait=7)
xschem(cd / "tb_opamp_tran" / "tb_opamp_tran.sch", "xschem_tb_tran", wait=7)
xschem(cd / "tb_opamp_ol" / "tb_opamp_ol.sch", "xschem_tb_ol", wait=7)
xschem(cd / "tb_opamp_cmrr" / "tb_opamp_cmrr.sch", "xschem_tb_cmrr", wait=7)
xschem(cd / "tb_opamp_icmr" / "tb_opamp_icmr.sch", "xschem_tb_icmr", wait=7)
# a bigger KLayout window for the pictures, showing all hierarchy levels
big = work / "klayout_big.py"
tech = ws.pdk.klayout_tech or "sg13g2"
big.write_text("import pya\nmw = pya.Application.instance().main_window()\nmw.resize(1400, 880)\n"
               "v = pya.LayoutView.current()\nv.max_hier()\nv.zoom_fit()\n")


def klayout(gds, name, extra=()):
    p = subprocess.Popen(["klayout", "-e", "-n", tech, str(gds), *extra, "-rr", str(big)],
                         cwd=gds.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    grab_app(p, r"KLayout", name, wait=12)


if K.layout:
    klayout(cd / "opamp" / "opamp.gds", "klayout_opamp")
    drc_db = next(Path(ws.run_dir(LIB, "opamp", "drc")).glob("*.lyrdb"))
    lvs_db = next(Path(ws.run_dir(LIB, "opamp", "lvs")).glob("*.lvsdb"))
    klayout(cd / "opamp" / "opamp.gds", "klayout_lvs", ("-mn", str(lvs_db)))
    klayout(cd / "opamp" / "opamp.gds", "klayout_drc", ("-m", str(drc_db)))

root = tk.Tk()
style.apply(root)
root.geometry("+0+0")
win = MainWindow(root, ws)
root.geometry("1180x640+0+0")
win.reveal(LIB, "opamp")
# Getting started: the window with numbered markers, as a student sees it
ws_text = win.ws_label.cget("text")
shown_ws = f"~/fossedalab   ·   PDK {ws.pdk_name}"     # not this machine's folder
win.ws_label.configure(text=shown_ws)
root.lift()
pump(root, 0.8)
save(tour.grab(win, screen), "lm_tour")
grab_tk(root, "lm_opamp", root)
win.reveal(LIB, "tb_opamp_ac")
win.ws_label.configure(text=shown_ws)        # not this machine's folder
grab_tk(root, "lm_tb_ac", root)
win.ws_label.configure(text=ws_text)

h = HierarchyWindow(root, ws, cd / "tb_opamp_ac" / "tb_opamp_ac.sch")
h.geometry("980x520+0+0")
pump(root, 0.5)
mask_paths(h)
grab_tk(h, "hierarchy", root)
h.destroy()

for flow in (("drc", "lvs") if K.layout else ()):
    fw = FlowWindow(root, ws, flow, LIB, "opamp")
    fw.geometry("900x520+0+0")
    t0 = time.time()
    while fw.result is None and time.time() - t0 < 300:
        pump(root, 0.3)
    pump(root, 0.5)
    mask_paths(fw)
    grab_tk(fw, f"flow_{flow}", root)
    fw.destroy()

a = SimEnvWindow(root, ws, LIB, "tb_opamp_ac")
a.geometry("1180x880+0+0")
for tab, name in (("Design variables", "ade_variables"), ("Views", "ade_views"), ("Outputs", "ade_outputs"),
                  ("Corners", "ade_corners"), ("Monte Carlo", "ade_montecarlo")):
    a.select_tab(tab)
    grab_tk(a, name, root)
a.show_results(rs_c)
a.res_tree.selection_set("pm")
grab_tk(a, "ade_corners_results", root)
a.show_results(rs_mc)
a.res_tree.selection_set("vos")
grab_tk(a, "ade_mc_results", root)
a.destroy()

# chapter 8.1: the calculator (outputs added in memory only, never saved)
calc_numbers = {}
for cell, key, vals, shot in (("tb_opamp_ac", "pm", {}, "calc_pm"),
                              ("tb_opamp_tran", "slew", {"t1": "0.5u", "t2": "1.95u"}, "calc_slew"),
                              ("tb_opamp_tran", "settling", {"t1": "1u", "t2": "1.95u", "band": "1m"}, "")):
    se = SimEnvWindow(root, ws, LIB, cell)
    se.geometry("1180x880+0+0")
    se.select_tab("Outputs")
    c = se.open_calculator()
    c.geometry("1180x800+0+0")
    pump(root, 0.5)
    c.tree.selection_set(key)
    pump(root, 0.5)
    for k, v in vals.items():
        c.vars[k].set(v)
    c.try_it()
    t0 = time.time()
    while c.busy and time.time() - t0 < 300:
        pump(root, 0.3)
    pump(root, 0.5)
    calc_numbers[key] = c.result.cget("text")
    if shot:
        grab_tk(c, shot, root)
    if key == "pm":
        c.add()
        c.destroy()
        pump(root, 0.5)
        se.out_tree.selection_set(str(len(se.setup.outputs) - 1))
        grab_tk(se, "calc_outputs", root)
    c.destroy() if c.winfo_exists() else None
    se.destroy()
# a formula of earlier results: unity-gain frequency per watt (ugf in ac1, pdiss in op1)
se = SimEnvWindow(root, ws, LIB, "tb_opamp_ac")
se.geometry("1180x880+0+0")
se.select_tab("Outputs")
c = se.open_calculator()
c.geometry("1180x800+0+0")
pump(root, 0.5)
c.tree.selection_set("combine")
pump(root, 0.5)
c.vars["expr"].set("ugf / pdiss")
c.o["name"].set("fom")
c.o["label"].set("UGF per supply power")
c.o["unit"].set("MHz/mW")
c.o["scale"].set("1e-9")
c.try_it()
t0 = time.time()
while c.busy and time.time() - t0 < 300:
    pump(root, 0.3)
pump(root, 0.5)
calc_numbers["combine"] = c.result.cget("text")
grab_tk(c, "calc_combine", root)
c.destroy()
se.destroy()
numbers["calculator"] = calc_numbers

# chapter 8.2: the testbench's analyses changed and one added, and a parametric
# sweep (setup "forms", saved: the reader makes the same one)
from fossedalab import analyses as an, calculator as calc  # noqa: E402
from fossedalab.gui import simenv_window as sw  # noqa: E402


def in_dialog(cls, name, fill=lambda d: None):
    """The next dialog of ``cls``: fill it, take its picture, press OK."""

    orig = cls.wait_window

    def patched(self, *a):
        cls.wait_window = orig
        self.geometry("+0+0")
        self.update()
        fill(self)
        grab_tk(self, name, root)
        self._ok()
    cls.wait_window = patched


def nominal(win) -> dict:
    """Run nominal in the window; the values."""

    win.run("nominal")
    t0 = time.time()
    while win.busy and time.time() - t0 < 900:
        pump(root, 0.5)
    return dict(win.last.results[0].values)


forms = simenv.Setup.load(ws, LIB, "tb_opamp_ac")
forms.analyses, forms.sweep = [], an.Sweep()
forms.save(ws, LIB, "tb_opamp_ac", "forms")
se = SimEnvWindow(root, ws, LIB, "tb_opamp_ac", "forms")
se.geometry("1180x880+0+0")
se.select_tab("Analyses")
se.ana_tree.selection_set("1")
grab_tk(se, "ana_list", root)
sweep_numbers = {"forms_before": nominal(se)}
# the testbench's AC analysis, with fewer points
in_dialog(sw.AnalysisDialog, "ana_ac_form", lambda d: (d.vars["points"].set("20"), pump(root, 0.3)))
se.select_tab("Analyses")
se.ana_tree.selection_set("1")
se.ana_edit()
sweep_numbers["forms_20_points"] = nominal(se)
# a noise analysis added, measured with the calculator's code
in_dialog(sw.AnalysisDialog, "ana_noise_form")
se.select_tab("Analyses")
se.ana_add("noise")
grab_tk(se, "ana_changed", root)
noise_in = calc.MEASURES["noise_in"]
se.setup.outputs.append(simenv.Output(
    "vn1k", "Input noise, 1 kHz", None, None, noise_in.scale, noise_in.unit,
    ";".join(noise_in.code("vn1k", {"f": "1k"}, se.setup.plots(se._schematic_text())))))
se._fill_outputs()
sweep_numbers["forms_with_noise"] = nominal(se)
se.res_tree.selection_set("vn1k")
grab_tk(se, "ana_results", root)
sweep_numbers["commands"] = an.apply(an.control_text(se._schematic_text()), se.setup.analyses, "tb_opamp_ac.raw")
se.destroy()

# the sweep runs with the default setup's outputs (the testbench's own meas)
sweep_setup = simenv.Setup.load(ws, LIB, "tb_opamp_ac")
sweep_setup.sweep = an.Sweep()
sweep_setup.save(ws, LIB, "tb_opamp_ac", "sweep")
se = SimEnvWindow(root, ws, LIB, "tb_opamp_ac", "sweep")
se.geometry("1180x880+0+0")
se.select_tab("Parametric sweep")


def _ibias(d):
    d.name.set("ibias")
    d.mode.set(an.MODES["step"])
    d.start.set("4u")
    d.stop.set("12u")
    d.n.set("2u")
    pump(root, 0.3)


in_dialog(sw.SweepDialog, "sweep_form", _ibias)
se.sw_add()
in_dialog(sw.SweepDialog, "sweep_form_temp",
          lambda d: (d.name.set("temp"), d.mode.set(an.MODES["list"]), d.values.set("-40 27 125")))
se.sw_add()
grab_tk(se, "sweep_tab", root)
se.run("sweep")
t0 = time.time()
while se.busy and time.time() - t0 < 900:
    pump(root, 0.5)
rs_sw = se.last
se.res_tree.selection_set("ugf")
pump(root, 0.8)
grab_tk(se, "sweep_results", root)
sweep_numbers["points"] = {r.name: r.values for r in rs_sw.results}
se.destroy()
numbers["sweep"] = sweep_numbers
(work / "results.json").write_text(json.dumps(numbers, indent=1, default=str))

a = SimEnvWindow(root, ws, LIB, "tb_opamp_ac", "model")
a.geometry("1180x880+0+0")
a.select_tab("Design variables")
grab_tk(a, "ade_va_variables", root)
a.select_tab("Views")
a.view_tree.selection_set(f"{LIB}/opamp")
grab_tk(a, "ade_va_views", root)


def grab_dialog():
    from fossedalab.gui.simenv_window import ViewDialog
    d = next(w for w in a.winfo_children() if isinstance(w, ViewDialog))
    d.geometry("+0+0")
    grab_tk(d, "ade_va_view_dialog", root)
    d.destroy()


root.after(1200, grab_dialog)
a.view_edit()          # modal: grab_dialog takes its picture and closes it
a.show_results(rs_va)
a.res_tree.selection_set("pm")
grab_tk(a, "ade_va_mc_results", root)
a.destroy()

# Projects
from fossedalab.gui.project_window import InputDialog, ProjectWindow, StepDialog  # noqa: E402

pw = ProjectWindow(root, ws, opamp.PROJECT)
pw.geometry("1400x1060+0+0")
pw.steps.selection_set("gain_mc")
pump(root, 0.5)
pw.res.selection_set("gain_mc/a0")
grab_tk(pw, "proj_results", root)
pw.nb.select(1)
grab_tk(pw, "proj_inputs", root)
pw.nb.select(0)


def _child(cls):
    return next(x for top in [pw] + [c for c in pw.winfo_children() if isinstance(c, tk.Toplevel)]
                for x in top.winfo_children() if isinstance(x, cls))


def grab_step():
    d = _child(StepDialog)
    d.geometry("+0+0")
    grab_tk(d, "proj_step_dialog", root)
    d.tree.selection_set("vos")

    def grab_input():
        i = _child(InputDialog)
        i.geometry("+0+0")
        grab_tk(i, "proj_input_dialog", root)
        i.destroy()
        d.destroy()

    root.after(1200, grab_input)
    d._edit_input()


root.after(1200, grab_step)
pw.edit_step()          # modal: grab_step takes the pictures and closes the dialogs
pw.dirty = False

# --- chapter 13, parts 13.1 to 13.4: the guide, one state at a time ----------------------
from fossedalab.gui.simenv_window import RowDialog, SimEnvWindow as _SE  # noqa: E402

lm = win.project_menu
win._fill_project_menu()
win.ws_label.configure(text=shown_ws)       # not this machine's folder
root.lift()
pump(root, 0.5)
lm.post(root.winfo_rootx() + 60, root.winfo_rooty())
pump(root, 0.8)
x0, y0 = root.winfo_rootx(), root.winfo_rooty() - tour.menubar_height(root)
x1 = max(root.winfo_rootx() + 520, lm.winfo_rootx() + lm.winfo_width() + 20)
y1 = lm.winfo_rooty() + lm.winfo_height() + 20
save(screen().crop((max(0, x0), max(0, y0), x1, y1)), "lm_projects_menu")
lm.unpost()
win.ws_label.configure(text=ws_text)

se = _SE(root, ws, "work", "tb_offset", "full")
se.geometry("1180x700+0+0")
se.select_tab("Outputs")
grab_tk(se, "ade_full_outputs", root)
se.out_tree.selection_set(str(next(i for i, o in enumerate(se.setup.outputs) if o.name == "pdiss")))


def grab_row():
    d = next(w for w in se.winfo_children() if isinstance(w, RowDialog))
    d.geometry("+0+0")
    grab_tk(d, "ade_output_dialog", root)
    d.destroy()


root.after(1200, grab_row)
se.out_edit()
se.destroy()

pw.load(opamp_char.GUIDE)
all_steps = list(pw.project.steps)
all_results = dict(pw.results)


def show(n: int, select: str = "", tab: int = 0) -> None:
    """The guide's project as it is after its first n steps."""
    pw.project.steps = all_steps[:n]
    pw.results = {k: v for k, v in all_results.items() if k in [x.name for x in all_steps[:n]]}
    pw._fill_steps()
    pw._fill_results()
    pump(root, 0.6)
    if select:
        pw.steps.selection_set(select.split("/")[0])
        pump(root, 0.3)
        pw.res.selection_set(select)
        pw.res.see(select)
    pw.nb.select(tab)
    pump(root, 0.3)


# 13.1: the new step dialog, on an empty project
show(0)


def grab_new_step():
    d = _child(StepDialog)
    d.cell.set("tb_offset")
    d._cell_changed()
    d.setup.set("full")
    d.analysis.set("corners")
    d.geometry("+0+0")
    grab_tk(d, "proj_new_step", root)
    d.destroy()


root.after(1200, grab_new_step)
StepDialog(pw, ws, pw.project, pj.Step(pw.project.new_step_name(), "work", ""), new=True)
show(1, "offset/pdiss")
grab_tk(pw, "proj_my_first", root)

# 13.2: the input of step gain, and what it received
show(2)
pw.steps.selection_set("gain")


def grab_gain():
    d = _child(StepDialog)
    d.tree.selection_set("vos")

    def grab_in():
        i = _child(InputDialog)
        i.geometry("+0+0")
        grab_tk(i, "proj_my_gain_input", root)
        i.destroy()
        d.destroy()

    root.after(1200, grab_in)
    d._edit_input()


root.after(1200, grab_gain)
pw.edit_step()
show(2, "gain/a0", tab=1)
pw._fill_inputs(pw.project.step("gain"))
grab_tk(pw, "proj_my_gain_results", root)

# 13.3: step cmrr with its two inputs, and the results
show(3)
pw.steps.selection_set("cmrr")


def grab_cmrr():
    d = _child(StepDialog)
    d.geometry("+0+0")
    grab_tk(d, "proj_my_cmrr_step", root)
    d.destroy()


root.after(1200, grab_cmrr)
pw.edit_step()
show(3, "cmrr/cmrr")
grab_tk(pw, "proj_my_cmrr_results", root)

# 13.4: all six steps
show(6, "gain_mc/a0")
grab_tk(pw, "proj_my_results", root)
pw.project.steps = all_steps
pw.dirty = False

pw.load(opamp_char.PROJECT)
pw.steps.selection_set("cmrr_mc")
pump(root, 0.5)
pw.res.selection_set("cmrr_mc/cmrr")
pump(root, 0.5)
pw.res.yview_moveto(1.0)
grab_tk(pw, "proj_full_results", root)
pw.dirty = False
pw.destroy()

# chapter 15: an assistant through the MCP server, its record, and the supervisor's view of it
from fossedalab.examples import assistant_shots
numbers["assistant"] = assistant_shots.take(ws, work, img, root, grab_tk, pump)
(work / "results.json").write_text(json.dumps(numbers, indent=1, default=str))
root.destroy()
print("done", flush=True)
