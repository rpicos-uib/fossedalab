"""The calculator's measurements against the values the tutorial's testbenches
compute themselves (their own meas statements).

    python3 tests/test_calculator.py WS       WS: a workspace with `fossedalab example opamp`
"""

import sys
from pathlib import Path

from fossedalab import calculator as calc
from fossedalab import simenv
from fossedalab.workspace import Workspace

ok = bad = 0


def check(what, cond, detail=""):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    print("PASS" if cond else "FAIL", what, "" if cond else detail)


def close(a, b, rel=0.01, abs_=1e-15):
    return a is not None and b is not None and abs(a - b) <= max(abs_, rel * abs(b))


ws = Workspace(Path(sys.argv[1]))
LIB = "opamp_tut"


def run(cell, key, values, setup_name=""):
    sch = ws.view_path(LIB, cell, "schematic")
    plots, _, _ = calc.testbench_info(sch)
    m = calc.MEASURES[key]
    o = simenv.Output("x", expr="; ".join(m.code("x", values, plots)))
    setup = simenv.Setup.load(ws, LIB, cell, setup_name)
    vals, errors = calc.try_output(ws, LIB, cell, setup, o)
    return vals.get("x"), vals, errors


# signals and analyses read from the schematics
plots, volts, amps = calc.testbench_info(ws.view_path(LIB, "tb_opamp_ac", "schematic"))
check("analyses of tb_opamp_ac", plots == ["op1", "ac1"], str(plots))
check("its signals", "v(out)" in volts and "v(inp)" in volts and "i(vvdd)" in amps, f"{volts} {amps}")
check("noise makes two plots", calc.analyses(ws.view_path(LIB, "tb_opamp_noise", "schematic").read_text())
      == ["op1", "noise1", "noise2"])
check("only the measurements of the testbench's analyses",
      {m.analysis for m in calc.measures_for(["tran1"])} == {"tran"})

ref = {}
for cell, setup in (("tb_opamp_ac", ""), ("tb_opamp_tran", ""), ("tb_opamp_offset", "full"),
                    ("tb_opamp_noise", ""), ("tb_opamp_swing", ""), ("tb_opamp_ol", "full")):
    s = simenv.Setup.load(ws, LIB, cell, setup)
    d = ws.sim_dir(LIB, cell) / "calc_ref"
    rs = simenv.execute(simenv.prepare(ws, LIB, cell, s, "nominal", d, lambda x: None), d, lambda x: None)
    ref[cell] = rs.results[0].values

ac = ref["tb_opamp_ac"]
for key, vals, want, what in (
        ("gain_at", {"sig": "v(out)", "f": "10"}, ac["a0"], "DC gain = the testbench's a0"),
        ("ugf", {"sig": "v(out)"}, ac["ugf"], "unity-gain frequency = ugf"),
        ("pm", {"sig": "v(out)"}, ac["pm"], "phase margin = pm"),
        ("phase_at", {"sig": "v(out)", "f": "10"}, None, "phase at 10 Hz is near 0"),
        ("bw3db", {"sig": "v(out)"}, None, "-3 dB bandwidth below the UGF"),
        ("peak", {"sig": "v(out)"}, None, "peak gain at least the DC gain")):
    got, allv, errs = run("tb_opamp_ac", key, vals)
    if key == "phase_at":
        check(what, got is not None and abs(got) < 1, f"{got} {errs}")
    elif key == "bw3db":
        check(what, got is not None and 0 < got < ac["ugf"] / 100, f"{got} {errs}")
    elif key == "peak":
        check(what, got is not None and got >= ac["a0"] - 0.01, f"{got} {errs}")
    else:
        check(what, close(got, want, 0.002), f"{got} vs {want} {errs}")

got, _, errs = run("tb_opamp_ol", "gm", {"sig": "v(out)"}, "full")
check("gain margin = -gm180 of tb_opamp_ol", close(got, -ref["tb_opamp_ol"]["gm180"], 0.002), f"{got} {errs}")

tr = ref["tb_opamp_tran"]
got, _, errs = run("tb_opamp_tran", "slew", {"sig": "v(out)", "edge": "rise", "pct": "20-80",
                                             "t1": "0.5u", "t2": "1.95u"})
check("slew rate (20-80 %, levels found alone) = srp", close(got, tr["srp"], 0.03), f"{got} vs {tr['srp']} {errs}")
got, _, errs = run("tb_opamp_tran", "slew", {"sig": "v(out)", "edge": "fall", "pct": "20-80",
                                             "t1": "1.5u", "t2": "2.95u"})
check("falling slew rate = srn", close(got, tr["srn"], 0.03), f"{got} vs {tr['srn']} {errs}")
got, _, errs = run("tb_opamp_tran", "settling", {"sig": "v(out)", "t1": "1u", "t2": "1.95u", "band": "1m"})
check("settling time = tsettle", close(got, tr["tsettle"], 0.001), f"{got} vs {tr['tsettle']} {errs}")
got, _, errs = run("tb_opamp_tran", "edge_time", {"sig": "v(out)", "edge": "rise", "pct": "10-90",
                                                  "t1": "0.5u", "t2": "1.95u"})
check("rise time is positive and short", got is not None and 0 < got < 100e-9, f"{got} {errs}")
got, _, errs = run("tb_opamp_tran", "overshoot", {"sig": "v(out)", "t1": "1u", "t2": "1.9u"})
check("overshoot in %", got is not None and 0 <= got < 50, f"{got} {errs}")
got, _, errs = run("tb_opamp_tran", "delay", {"sig": "v(inp)", "l1": "0.85", "sig2": "v(out)", "l2": "0.85"})
check("delay input -> output", got is not None and 0 < got < 100e-9, f"{got} {errs}")
got, _, errs = run("tb_opamp_tran", "stat", {"sig": "v(out)", "what": "max", "t1": "", "t2": ""})
check("maximum of the output", got is not None and 0.99 < got < 1.1, f"{got} {errs}")

got, _, errs = run("tb_opamp_offset", "op_power", {"node": "v(vdd)", "src": "i(vvdd)"}, "full")
check("supply power = pdiss", close(got, ref["tb_opamp_offset"]["pdiss"], 1e-6), f"{got} {errs}")
got, _, errs = run("tb_opamp_offset", "op_value", {"sig": "v(out)-v(inp)"}, "full")
check("operating point expression = vos", close(got, ref["tb_opamp_offset"]["vos"], 1e-4), f"{got} {errs}")

got, _, errs = run("tb_opamp_noise", "noise_in", {"f": "1e3"})
check("input noise at 1 kHz = vn1k", close(got, ref["tb_opamp_noise"]["vn1k"], 1e-6), f"{got} {errs}")
got, _, errs = run("tb_opamp_noise", "noise_in", {"f": "1e6"})
check("input noise at 1 MHz = vn1m", close(got, ref["tb_opamp_noise"]["vn1m"], 1e-6), f"{got} {errs}")

got, _, errs = run("tb_opamp_swing", "dc_slope", {"sig": "v(out)"})
check("DC: largest slope = gmax", close(got, ref["tb_opamp_swing"]["gmax"], 1e-6), f"{got} {errs}")
got, _, errs = run("tb_opamp_swing", "dc_cross", {"sig": "v(out)", "level": "0.6"})
check("DC: crossing inside the sweep", got is not None and 0.79 < got < 0.81, f"{got} {errs}")

got, _, errs = run("tb_opamp_ac", "ugf", {"sig": "v(nosuchnet)"})
check("a wrong signal: no value, and the error says why", got is None and errs, f"{got} {errs}")

# --- formulas of earlier results ("Combine results") ---
sch_text = ws.view_path(LIB, "tb_opamp_ac", "schematic").read_text()
res = calc.earlier_results(sch_text, [], ["op1", "ac1"])
where = {r.name: r.plot for r in res}
check("earlier results: the testbench's measurements and their plots",
      where.get("vos") == "op1" and where.get("a0") == "ac1" and where.get("pm") == "ac1", str(where))
check("combine is offered only with earlier results",
      "combine" in {m.key for m in calc.measures_for(["ac1"], True)}
      and "combine" not in {m.key for m in calc.measures_for(["ac1"])})
check("a result of another plot gets its name", calc.qualify("vos * 1e3 + a0", res, "ac1") == "op1.vos * 1e3 + a0",
      calc.qualify("vos * 1e3 + a0", res, "ac1"))
check("names already qualified, functions and numbers stay",
      calc.qualify("abs(op1.vos) + 1e6", res, "ac1") == "abs(op1.vos) + 1e6")


def combine(cell, formula, outputs=(), setup_name=""):
    setup = simenv.Setup.load(ws, LIB, cell, setup_name)
    setup.outputs = list(outputs)
    sch = ws.view_path(LIB, cell, "schematic")
    plots = setup.plots(sch.read_text()) if setup.analyses else calc.analyses(sch.read_text())
    r = calc.earlier_results(sch.read_text(), setup.outputs, plots)
    m = calc.MEASURES["combine"]
    o = simenv.Output("y", expr="; ".join(m.code("y", {"expr": calc.qualify(formula, r, plots[-1])}, plots)))
    vals, errors = calc.try_output(ws, LIB, cell, setup, o)
    return vals.get("y"), errors


got, errs = combine("tb_opamp_ac", "ugf / 1e6")
check("combine: the testbench's ugf / 1e6", close(got, ac["ugf"] / 1e6, 1e-6), f"{got} {errs}")
got, errs = combine("tb_opamp_ac", "vos * 1e3")
check("combine: a result of the op plot from the ac one (op1.vos)", close(got, ac["vos"] * 1e3, 1e-6),
      f"{got} {errs}")
mx = simenv.Output("vmax", expr="; ".join(calc.MEASURES["stat"].code(
    "vmax", {"sig": "v(out)", "what": "max", "t1": "", "t2": ""}, ["tran1"])))
mn = simenv.Output("vmin", expr="; ".join(calc.MEASURES["stat"].code(
    "vmin", {"sig": "v(out)", "what": "min", "t1": "", "t2": ""}, ["tran1"])))
other = simenv.Output("broken", expr="meas tran broken find v(nosuchnet) at=1u")
got, errs = combine("tb_opamp_tran", "vmax - vmin", [mx, mn, other])
_, allv, _ = run("tb_opamp_tran", "stat", {"sig": "v(out)", "what": "max", "t1": "", "t2": ""})
check("combine: two earlier outputs (Try runs them first, not the others)",
      got is not None and 0 < got < allv["x"] and not errs, f"{got} {errs}")

print(f"{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
