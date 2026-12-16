"""The memristor track's screenshots and numbers, from the real programs.

    python3 -m fossedalab.examples.shots_memristor WORKDIR IMGDIR PDKFOLDER

Run on a display of its own (Xvfb), with a HOME that has no description of
the PDK yet: the first pictures are the Add a PDK wizard describing PDKFOLDER
(an openMemristorPDK export) and running its self-test. Then a workspace for
it, the crossbar example (examples/crossbar.py), every flow and every window
the chapters show. WORKDIR gets the workspace, results.json (everything
measured) and values.json (what the chapters quote as {{v:name}}); IMGDIR the
pictures.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import tkinter as tk
from tkinter import ttk
from pathlib import Path

from PIL import Image

from fossedalab import flows, pdks, simenv, tools
from fossedalab.examples import crossbar
from fossedalab.gui import style
from fossedalab.gui.addpdk_window import AddPdkWindow
from fossedalab.gui.app import MainWindow
from fossedalab.gui.flow_window import FlowWindow
from fossedalab.gui.simenv_window import SimEnvWindow
from fossedalab.workspace import Workspace

work, img, pdk_dir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]).resolve()
PDK = pdk_dir.name
MARK = ".fossedalab-shots"
if work.exists():
    if not (work / MARK).exists() and any(work.iterdir()):
        sys.exit(f"{work} exists and was not made by this script: choose another folder")
    shutil.rmtree(work)
work.mkdir(parents=True)
(work / MARK).write_text("made by shots_memristor: deleted at every run\n")
img.mkdir(parents=True, exist_ok=True)
for old in img.glob("*.png"):
    old.unlink()
LIB = "xbar_tut"
quiet = lambda s: None  # noqa: E731
numbers: dict = {}
ws: Workspace | None = None


# --- pictures (as shots.py) ----------------------------------------------------------------

def screen() -> Image.Image:
    import struct
    raw = subprocess.run("xwd -root -silent", shell=True, capture_output=True).stdout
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


def _clean(t: str) -> str:
    """This machine's folders out of a text: the PDK folder becomes ~/openMemristorPDK/...,
    the workspace ~/fossedalab, the home ~."""
    for real, shown in ((str(pdk_dir.parent), "~/pdks"), (str(work / "fossedalab"), "~/fossedalab"),
                        (str(Path.home()), "~"), (str(work), "~/work")):
        t = t.replace(real, shown)
    return re.sub(r"/tmp/fossedalab-selftest-\w+", "/tmp/fossedalab-selftest", t)


def mask_paths(w) -> None:
    for c in w.winfo_children():
        mask_paths(c)
    try:
        if isinstance(w, tk.Text):
            txt = w.get("1.0", "end-1c")
            new = _clean(txt)
            if new != txt:
                state = w.cget("state")
                w.configure(state="normal")
                w.delete("1.0", "end")
                w.insert("1.0", new)
                w.configure(state=state)
        elif isinstance(w, ttk.Treeview):
            for item in w.get_children():
                vals = [_clean(str(v)) for v in w.item(item, "values")]
                w.item(item, values=vals)
        elif "text" in w.keys():
            t = str(w.cget("text"))
            if _clean(t) != t:
                w.configure(text=_clean(t))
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


def values_of(rs: simenv.RunSet) -> dict:
    return {r.name: dict(r.values) for r in rs.results}


root = tk.Tk()
style.apply(root)
root.geometry("200x100+1500+900")

# --- chapter 1: Add a PDK, then its self-test ---------------------------------------------------

print("add a PDK", flush=True)
wiz = AddPdkWindow(root)
wiz.geometry("980x700+0+0")
pump(root, 0.5)
wiz.folder.set(str(pdk_dir))
wiz.title_var.set("openMemristorPDK")
grab_tk(wiz, "mem_addpdk_folder", root)
wiz.next()
pump(root, 0.5)
grab_tk(wiz, "mem_addpdk_found", root)
numbers["detect_notes"] = list(wiz.found.notes)
wiz.next()
pump(root, 0.5)
wiz.text.see("end")                  # the [pex] and [selftest] sections
grab_tk(wiz, "mem_addpdk_description", root)
wiz.next()
wiz.run_test()
t0 = time.time()
while wiz.proc is not None and time.time() - t0 < 900:
    pump(root, 0.5)
pump(root, 0.5)
mask_paths(wiz)                       # first: it rewrites the log, which scrolls it back to the top
wiz.log.see("end")
grab_tk(wiz, "mem_addpdk_selftest", root)
log = wiz.log.get("1.0", "end")
numbers["selftest_log"] = _clean(log)
numbers["selftest_ok"] = "ALL PASSED" in log
wiz.destroy()
pdks.get.cache_clear()

# --- the workspace and the example ---------------------------------------------------------------

print("workspace and example", flush=True)
ws = Workspace(work / "fossedalab")
ws.init(PDK)
pdks.use(ws)                          # the tools started from here (KLayout) get this PDK
for line in crossbar.build(ws, LIB):
    print(" ", line)
lib = ws.library(LIB)
cd = lib.path

print("flows", flush=True)
for tb in ("tb_memristor", "tb_crossbar4x4_wr"):
    # the measurements are the setup's outputs (the testbench has none): Run nominal
    numbers[tb] = simenv.run_nominal(ws, LIB, tb, echo=quiet).results[0].values
    rs = simenv.run_corners(ws, LIB, tb, echo=quiet)
    numbers[f"{tb}_corners"] = values_of(rs)
    shutil.copy(Path(rs.run_dir) / "waves.png", img / f"mem_{tb}_corners_waves.png")
    if tb == "tb_crossbar4x4_wr":
        rs_wr = rs
for c in ("crossbar2x2", "crossbar4x4"):
    for f in ("drc", "lvs"):
        numbers[f"{c}_{f}"] = flows.FLOWS[f](ws, LIB, c, echo=quiet).summary
numbers["pex"] = flows.pex(ws, LIB, "crossbar4x4", echo=quiet).summary
extracted = next(Path(ws.run_dir(LIB, "crossbar4x4", "pex")).glob("*_pex.spice"))
numbers["extracted_netlist"] = extracted.read_text()
lay = simenv.Setup.load(ws, LIB, "tb_crossbar4x4_wr", "layout")
rs_lay = simenv.run_corners(ws, LIB, "tb_crossbar4x4_wr", lay, echo=quiet)
numbers["tb_crossbar4x4_wr_layout"] = values_of(rs_lay)
# the chapters' "Try it": a larger sine, a larger write voltage
for tb, var, val in (("tb_memristor", "amp", "1.5"), ("tb_crossbar4x4_wr", "vw", "1.4")):
    s_try = simenv.Setup.load(ws, LIB, tb)
    s_try.variables[var] = val
    numbers[f"{tb}_{var}_{val}"] = simenv.run_nominal(ws, LIB, tb, s_try, echo=quiet).results[0].values
for tb in ("tb_memristor", "tb_crossbar4x4_wr"):        # the schematic results for the graphs
    flows.simulate(ws, LIB, tb, echo=quiet)
(work / "results.json").write_text(json.dumps(numbers, indent=1, default=str))

# --- program windows -------------------------------------------------------------------------------

print("screenshots", flush=True)
xschem(cd / "tb_memristor" / "tb_memristor.sch", "mem_xschem_tb_memristor", wait=7)
xschem(cd / "crossbar4x4" / "crossbar4x4.sch", "mem_xschem_crossbar4x4")
xschem(cd / "crossbar4x4" / "crossbar4x4.sym", "mem_xschem_crossbar4x4_symbol")
xschem(cd / "tb_crossbar4x4_wr" / "tb_crossbar4x4_wr.sch", "mem_xschem_tb_wr", wait=7)

big = work / "klayout_big.py"
big.write_text("import pya\nmw = pya.Application.instance().main_window()\nmw.resize(1400, 880)\n"
               "v = pya.LayoutView.current()\nv.max_hier()\nv.zoom_fit()\n")
tech = ws.pdk.klayout_tech


def klayout(gds, name, extra=()):
    p = subprocess.Popen(["klayout", "-e", "-n", tech, str(gds), *extra, "-rr", str(big)],
                         cwd=gds.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    grab_app(p, r"KLayout", name, wait=16)
    im = Image.open(img / f"{name}.png")                  # no window manager: the right strip is unpainted
    im.crop((0, 0, min(im.width, 900), im.height)).save(img / f"{name}.png")


klayout(cd / "crossbar2x2" / "crossbar2x2.gds", "mem_klayout_crossbar2x2")
klayout(cd / "crossbar4x4" / "crossbar4x4.gds", "mem_klayout_crossbar4x4")

root.geometry("1180x640+0+0")
win = MainWindow(root, ws)
root.geometry("1180x640+0+0")
pump(root, 1.5)
win.reveal(LIB, "crossbar4x4")
win.ws_label.configure(text=f"~/fossedalab   ·   PDK {ws.pdk_name}")
grab_tk(root, "mem_lm", root)

for flow in ("drc", "lvs", "pex"):
    fw = FlowWindow(root, ws, flow, LIB, "crossbar4x4")
    fw.geometry("900x520+0+0")
    t0 = time.time()
    while fw.result is None and time.time() - t0 < 300:
        pump(root, 0.3)
    pump(root, 0.5)
    grab_tk(fw, f"mem_flow_{flow}", root)
    fw.destroy()

for tb, setup, res, shots in (
        ("tb_crossbar4x4_wr", "", rs_wr, (("Analyses", "mem_ade_analyses"), ("Design variables", "mem_ade_variables"),
                                          ("Outputs", "mem_ade_outputs"),
                                          ("Corners", "mem_ade_corners"))),
        ("tb_crossbar4x4_wr", "layout", rs_lay, (("Views", "mem_ade_views_layout"),))):
    a = SimEnvWindow(root, ws, LIB, tb, setup)
    a.geometry("1180x880+0+0")
    for tab, name in shots:
        a.select_tab(tab)
        grab_tk(a, name, root)
    a.show_results(res)
    a.res_tree.selection_set("i11")
    grab_tk(a, "mem_ade_results" + (f"_{setup}" if setup else ""), root)
    a.destroy()

# --- what the chapters quote -------------------------------------------------------------------------


def ua(x) -> str:
    return f"{float(x) * 1e6:.3g}"


m, wr = numbers["tb_memristor"], numbers["tb_crossbar4x4_wr"]
mc, wc, wl = numbers["tb_memristor_corners"], numbers["tb_crossbar4x4_wr_corners"], numbers["tb_crossbar4x4_wr_layout"]
values = {
    "m_ipk": ua(m["ipk"]), "m_iup": ua(m["i_up"]), "m_idown": ua(m["i_down"]),
    "m_ipk_ff": ua(mc["FF_27"]["ipk"]), "m_ipk_ss": ua(mc["SS_27"]["ipk"]),
    "wr_i11": ua(wr["i11"]), "wr_i12": ua(wr["i12"]), "wr_i21": ua(wr["i21"]), "wr_i22": ua(wr["i22"]),
    "wr_margin": f"{float(wr['margin']):.4g}",
    "wr_i11_ff": ua(wc["FF_27"]["i11"]), "wr_i11_ss": ua(wc["SS_27"]["i11"]),
    "wr_i22_ff": ua(wc["FF_27"]["i22"]), "wr_i22_ss": ua(wc["SS_27"]["i22"]),
    "wr_margin_ff": f"{float(wc['FF_27']['margin']):.4g}", "wr_margin_ss": f"{float(wc['SS_27']['margin']):.4g}",
    "lay_i11": ua(wl["TT_27"]["i11"]), "lay_i12": ua(wl["TT_27"]["i12"]),
    "lay_margin": f"{float(wl['TT_27']['margin']):.4g}",
    "x_drc": numbers["crossbar4x4_drc"], "x_lvs": numbers["crossbar4x4_lvs"], "x_pex": numbers["pex"],
}
t15, v14 = numbers["tb_memristor_amp_1.5"], numbers["tb_crossbar4x4_wr_vw_1.4"]
values.update({"m_ipk_amp15": ua(t15["ipk"]), "m_ipk_amp15_lin": ua(1.5 * float(m["ipk"])),
               "wr_i12_vw14": ua(v14["i12"]), "wr_margin_vw14": f"{float(v14['margin']):.4g}"})
st = re.search(r"ipk = ([\d.]+) uA", numbers["selftest_log"])
values["st_ipk"] = st.group(1) if st else "?"
(work / "values.json").write_text(json.dumps(values, indent=1) + "\n")
(work / "results.json").write_text(json.dumps(numbers, indent=1, default=str))
print("done:", "self-test passed" if numbers["selftest_ok"] else "SELF-TEST FAILED", flush=True)
