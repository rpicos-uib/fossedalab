"""Tests of projects (app/fossedalab/project.py).

    python3 tests/test_project.py                 the logic, no simulator needed
    python3 tests/test_project.py --run WS        WS has the op-amp example: run project
                                                  opamp_char and check the chaining
    python3 tests/test_project.py --gui WS        the Project window on WS (needs a display)
"""

import sys
from pathlib import Path

from fossedalab import project as pj
from fossedalab import simenv

ok = bad = 0


def check(what: str, cond: bool, detail: str = "") -> None:
    global ok, bad
    if cond:
        ok += 1
        print("PASS", what)
    else:
        bad += 1
        print("FAIL", what, detail)


def raises(f, text: str = "") -> bool:
    try:
        f()
    except pj.ProjectError as e:
        return text in str(e)
    return False


def job(name, ok=True, **values):
    return simenv.JobResult(name, values, ok)


def unit() -> None:
    # --- order ---------------------------------------------------------------------------
    p = pj.Project("p", steps=[pj.Step("gain", "l", "tb2", inputs={"vos": "offset.vos"}),
                               pj.Step("offset", "l", "tb1"),
                               pj.Step("other", "l", "tb3")])
    check("a step runs after the ones it uses", [s.name for s in p.order()] == ["offset", "gain", "other"])
    check("only: a step and what it needs", [s.name for s in p.order(["gain"])] == ["offset", "gain"])
    p.steps[1].inputs = {"x": "gain.a0"}
    check("a cycle is refused", raises(p.order, "depend on each other"))
    p.steps[1].inputs = {"x": "nosuch.a0"}
    check("an unknown step is refused", raises(p.order, "does not exist"))

    # --- expressions ---------------------------------------------------------------------
    check("refs", pj._refs("-offset.vos*2 + mean(b.x)") == [("offset", "vos"), ("b", "x")])
    check("a corner by name", pj._refs('a.vos["tt_-40C"]') == [("a", "vos")])
    check("no names without a step", raises(lambda: pj._refs("vos + 1"), "step.output"))
    check("no function calls of other kinds", raises(lambda: pj._refs("__import__('os')")))
    check("no attribute chains", raises(lambda: pj._refs("a.b.c")))

    nom = pj.Source("nominal", {"nominal": job("nominal", vos=1e-3)})
    cor = pj.Source("corners", {"tt": job("tt", vos=1.0), "ss": job("ss", vos=2.0), "ff": job("ff", False)})
    mc = pj.Source("montecarlo", {f"run{i:04d}": job(f"run{i:04d}", vos=float(i)) for i in range(1, 5)})
    src = {"n": nom, "c": cor, "m": mc}
    ev = pj.evaluate
    check("nominal goes to every job", ev("n.vos", "ss", "corners", src) == 1e-3
          and ev("n.vos", "run0003", "montecarlo", src) == 1e-3)
    check("corners: corner by corner", ev("c.vos", "ss", "corners", src) == 2.0)
    check("corners: one corner by name", ev("c.vos[tt] * 10", "run0001", "montecarlo", src) == 10.0)
    check("corners to Monte Carlo needs a corner or a statistic",
          raises(lambda: ev("c.vos", "run0001", "montecarlo", src), "say which"))
    check("corners: statistic", ev("max(c.vos)", "nominal", "nominal", src) == 2.0)
    check("Monte Carlo: run by run", ev("-m.vos", "run0003", "montecarlo", src) == -3.0)
    check("Monte Carlo: mean", ev("mean(m.vos)", "tt", "corners", src) == 2.5)
    check("Monte Carlo to corners needs a statistic",
          raises(lambda: ev("m.vos", "tt", "corners", src), "use mean"))
    check("a failed job of the earlier step skips only this job",
          raises(lambda: ev("c.vos", "ff", "corners", src)) and
          isinstance(_exc(lambda: ev("c.vos", "ff", "corners", src)), pj.MissingValue))
    check("a corner the earlier step does not have", isinstance(
        _exc(lambda: ev("c.vos", "fs", "corners", src)), pj.MissingValue))
    check("functions", abs(ev("sqrt(abs(-4)) + log10(100) + min(1, n.vos)", "x", "nominal", src) - 4.001) < 1e-12)
    check("run by run detection", pj._ref_is_plain("m.vos + 1", "m") and not pj._ref_is_plain("mean(m.vos)", "m"))

    # --- the same chips ------------------------------------------------------------------
    dut = ".subckt opamp a b\nXM1 a b c c sg13_lv_nmos w=1u l=1u\nXM2 a b c c sg13_lv_pmos w=1u\n" \
          "XC1 a b cap_cmim w=1u\n.ends\n"
    tb1 = dut + "x1 i o opamp\nV1 i 0 1\nC1 o 0 1p\n.control\nop\n.endc\n"
    tb2 = dut + "V2 i 0 dc 0 ac 1\nx1 i o opamp\n.control\nac dec 10 1 1G\n.endc\n"
    tb3 = dut + "XR1 i 0 rsil w=1u l=1u\nx1 i o opamp\n"
    check("same circuit under test: same draws", pj.random_signature(tb1) == pj.random_signature(tb2)
          == ["sg13_lv_nmos", "sg13_lv_pmos", "cap_cmim"])
    check("another random device before it: different draws",
          pj.random_signature(tb3) != pj.random_signature(tb1))
    import html
    import re
    from fossedalab.examples import opamp_char
    ch = (Path(__file__).resolve().parent.parent / "wordpress/fossedalab-tutorial/content/13c-cmrr.html").read_text()
    m = re.search(r"<pre><code>(\.param vdd.*?)</code></pre>", ch, re.S)
    check("chapter 13.3 shows the NGSPICE block the guide's test uses",
          m is not None and html.unescape(m.group(1)).strip() == opamp_char.GUIDE_CMRR_CONTROL.strip())
    check("random .param counts", pj.random_signature(".param a='agauss(0,1,1)'\n" + tb1)[0] == "param:a")


def _exc(f):
    try:
        f()
    except Exception as e:      # noqa: BLE001
        return e
    return None


def run(ws_path: Path) -> None:
    from fossedalab.workspace import Workspace
    ws = Workspace(ws_path)
    p = pj.Project.load(ws, "opamp_char")
    check("example project has no problems", p.problems(ws) == [], str(p.problems(ws)))
    quiet = lambda s: None  # noqa: E731
    res = pj.run(ws, p, echo=quiet)
    check("all steps ran", set(res) == {"offset", "gain", "offset_mc", "gain_mc"} and
          all(not r.cached for r in res.values()))
    mc = res["gain_mc"].rs
    vos = {r.name: r.values["vos"] for r in res["offset_mc"].rs.results if r.ok}
    given = {j: float(v["vos"]) for j, v in res["gain_mc"].inputs.items()}
    check("each Monte Carlo run got its own chip's offset", given == {k: float(pj.fmt_value(v))
                                                                      for k, v in vos.items()})
    vout = mc.stats("vout")
    check("so every chip's output stays in the linear range",
          all(0.7 < x < 0.9 for x in mc.column("vout")), str(vout))
    check("and its gain spread is tiny (same chip)", mc.stats("a0")["std"] < 0.2, str(mc.stats("a0")))
    again = pj.run(ws, p, echo=quiet)
    check("second run: nothing changed, nothing run", all(r.cached for r in again.values()))
    p.step("gain").inputs = {"vos": "offset.vos * 1.0 + 0"}
    third = pj.run(ws, p, only=["gain"], echo=quiet)
    check("only the step whose inputs changed runs again (and what it needs, from cache)",
          third["offset"].cached and third["gain"].cached and set(third) == {"offset", "gain"})
    p.step("gain").inputs = {"vos": "offset.vos * 0"}
    fourth = pj.run(ws, p, only=["gain"], echo=quiet)
    check("changed input: the step runs again", not fourth["gain"].cached)
    p.step("gain").inputs = {"vos": "offset.vos"}
    p.step("offset_mc").enabled = False
    fifth = pj.run(ws, p, only=["gain_mc"], echo=quiet)
    check("a disabled Monte Carlo step lends its last runs, same chips",
          set(fifth) == {"gain_mc"} and fifth["gain_mc"].cached)
    p.step("offset_mc").enabled = True
    # a Monte Carlo step that cannot be the same chips
    p2 = pj.Project("bad", steps=[pj.Step("o", "opamp_tut", "tb_opamp_offset", "", "montecarlo"),
                                  pj.Step("g", "opamp_tut", "tb_opamp_ac", "model", "montecarlo",
                                          {"vos": "o.vos"})])
    check("Monte Carlo steps with different random devices are refused",
          raises(lambda: pj.run(ws, p2, echo=quiet), "not the same chip"))
    check("the project's results table", (pj.run_root(ws, "opamp_char") / "results.csv").is_file())

    # the extended example: the whole datasheet
    full = pj.Project.load(ws, "opamp_full")
    check("opamp_full has no problems", full.problems(ws) == [], str(full.problems(ws)))
    fr = pj.run(ws, full, echo=quiet)
    missing = [f"{s}.{o.name}" for s, r in fr.items() for o in r.outputs if not r.rs.column(o.name)]
    check("opamp_full: every output of every step has values", not missing, str(missing))
    tt = {s: next(x.values for x in r.rs.results if x.name == "tt_27C") for s, r in fr.items()
          if r.rs.kind == "corners"}
    check("cmrr got the offset and the gain of its own corner",
          fr["cmrr"].inputs["ss_125C"] == {"vos": pj.fmt_value(fr["offset"].rs.results[5].values["vos"]),
                                          "a0": pj.fmt_value(fr["gain"].rs.results[5].values["a0"])})
    check("CMRR = A0 - common-mode gain", abs(tt["cmrr"]["cmrr"] - (tt["gain"]["a0"] - tt["cmrr"]["acm"])) < 0.01)
    check("input range: low below VCM, high above it", tt["range"]["vin_lo"] < 0.8 < tt["range"]["vin_hi"])
    check("swing: low below high", tt["swing"]["vout_lo"] < 0.5 < tt["swing"]["vout_hi"])
    check("noise: 1/f noise at 1 kHz above the floor at 1 MHz", tt["noise"]["vn1k"] > 3 * tt["noise"]["vn1m"])
    # the step-by-step guide of chapter 13 gives the same numbers
    from fossedalab.examples import opamp_char
    g = opamp_char.build_guide(ws)
    check("the guide's project has no problems", g.problems(ws) == [], str(g.problems(ws)))
    gr = pj.run(ws, g, echo=quiet)
    same = all(gr[s].rs.column(o) == fr[s].rs.column(o)
               for s, o in (("offset", "pdiss"), ("gain", "gm180"), ("cmrr", "cmrr"), ("cmrr_mc", "cmrr")))
    check("the guide's my_datasheet gives the numbers of opamp_full", same)
    check("a copied testbench writes its own .raw",
          "tb_ol.raw" in ws.view_path("work", "tb_ol", "schematic").read_text()
          and "tb_opamp_ol.raw" not in ws.view_path("work", "tb_ol", "schematic").read_text())
    check("cmrr_mc took a0 of gain_mc run by run",
          {j: v["a0"] for j, v in fr["cmrr_mc"].inputs.items()} ==
          {r.name: pj.fmt_value(r.values["a0"]) for r in fr["gain_mc"].rs.results})


def gui(ws_path: Path) -> None:
    import tkinter as tk
    from fossedalab.gui import style
    from fossedalab.gui.project_window import ProjectWindow
    from fossedalab.workspace import Workspace
    ws = Workspace(ws_path)
    root = tk.Tk()
    style.apply(root)
    root.withdraw()
    w = ProjectWindow(root, ws, "opamp_char")
    root.update()
    check("window lists the steps in order", w.steps.get_children() == ("offset", "gain", "offset_mc", "gain_mc"))
    check("results of every step", any(i.startswith("gain_mc/") for i in w.res.get_children()))
    w.steps.selection_set("gain_mc")
    root.update()
    w._fill_inputs(w._sel_step())
    check("inputs given, run by run", len(w.inp.get_children()) == 100)
    w.res_sorter.click("pass")
    root.update()
    check("results sortable", w.res.heading("pass", "text").endswith("▲"))
    w.dirty = False
    w.destroy()
    root.destroy()


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--run":
        run(Path(sys.argv[2]))
    elif len(sys.argv) > 2 and sys.argv[1] == "--gui":
        gui(Path(sys.argv[2]))
    else:
        unit()
    print(f"{ok} passed, {bad} failed")
    sys.exit(1 if bad else 0)
