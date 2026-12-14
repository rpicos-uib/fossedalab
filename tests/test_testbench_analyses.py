"""The testbench's own analyses in the Simulation Environment: changing one
keeps everything the testbench measures.

    python3 tests/test_testbench_analyses.py [WORKSPACE]

Without a workspace only the text handling is checked; with the op-amp example's
workspace tb_opamp_tran and tb_opamp_ac run in ngspice too.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from fossedalab import analyses as an, simenv

bad = 0


def check(what, ok, info=""):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + what + (f"  {info}" if info and not ok else ""))


def live(text):
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("*")]


NET = """* tb
V1 in 0 1
.param tend=4u
.control
save all
op
let vos = v(out) - v(in)
print vos
write tb.raw
set appendwrite
tran 1n 4u ; the step
meas tran t20r when v(out)=0.76 rise=1
let srp = 0.18/t20r
print srp
write tb.raw
.endc
.end
"""
items = an.from_testbench(NET)
check("both analyses found", [a.command() for a in items] == ["op", "tran 1n 4u"])
check("what they measure", [s.measures for s in an.sites(NET)] == [["vos"], ["t20r", "srp"]])
check("unchanged: the netlist is not touched", an.apply(NET, items, "tb.raw") == NET and not an.changed(items))
check("an empty list is the testbench as it is", an.apply(NET, [], "tb.raw") == NET)

items[1].params["tstop"] = "10u"
got = an.apply(NET, items, "tb.raw")
check("changed: only that command differs",
      live(got) == [ln.replace("tran 1n 4u ; the step", "tran 1n 10u") for ln in live(NET)], got)
back = [an.Analysis.from_json(a.to_json()) for a in items]
check("saved and loaded the same", an.apply(NET, back, "tb.raw") == got)

items[0].enabled = False
got = live(an.apply(NET, items, "tb.raw"))
check("disabled: gone with its own measurements only",
      "op" not in got and "print vos" not in got and "print srp" in got and "set appendwrite" in got, str(got))

items = an.from_testbench(NET) + [an.parse_command("ac dec 10 1 1G")]
got = live(an.apply(NET, items, "tb.raw"))
check("added: after the testbench's", got[got.index("print srp"):] ==
      ["print srp", "write tb.raw", an.KEEP_PLOT, "ac dec 10 1 1G", "set appendwrite", "write tb.raw", an.BACK_PLOT,
       ".endc", ".end"], str(got))
check("plots in order", an.plots(items) == ["op1", "tran1", "ac1"])

# the schematic is edited later
NET2 = NET.replace("tran 1n 4u", "tran 1n 6u")
check("an unchanged analysis follows the testbench", an.sync(an.from_testbench(NET), NET2)[1].get("tstop") == "6u")
mine = an.from_testbench(NET)
mine[1].params["tstop"] = "10u"
check("a changed one keeps the user's numbers", an.sync(mine, NET2)[1].command() == "tran 1n 10u")

# setups of the older version, where the list replaced the block
old = an.sync([an.parse_command("tran 1n 10u")], NET)
check("old setup: its numbers, in the testbench's command",
      [(a.command(), a.enabled) for a in old] == [("op", False), ("tran 1n 10u", True)])
off = an.parse_command("tran 1n 10u")
off.enabled = False
check("old setup with all disabled: the testbench runs again",
      [(a.command(), a.enabled) for a in an.sync([off], NET)]
      == [("op", True), ("tran 1n 4u", True), ("tran 1n 10u", False)])

# what the forms cannot hold
P = NET.replace("tran 1n 4u", "tran 1n {tend}").replace("\nop\n", "\npz in 0 out 0 vol pz\n")
items = an.from_testbench(P)
check("kept as text", [a.kind for a in items] == ["other", "other"] and an.apply(P, items, "tb.raw") == P)
check("and its plots are known", an.plots(items) == ["pz1", "tran1"])
LOOP = """t
.control
let i = 0
while i < 3
  alter v1 = i
  dc v1 0 1 0.1
  let i = i + 1
  print v(out)
end
.endc
"""
items = an.from_testbench(LOOP)
items[0].enabled = False
got = live(an.apply(LOOP, items, "x.raw"))
check("a loop still ends", "let i = i + 1" in got and "end" in got and "dc v1 0 1 0.1" not in got, str(got))
CARD = "t\n.tran 1n\n+ 4u\n.control\nrun\nprint v(out)\n.endc\n.end\n"
items = an.from_testbench(CARD)
items[0].params["tstop"] = "8u"
check(".tran card, with a continuation line",
      live(an.apply(CARD, items, "x.raw")) == ["t", ".tran 1n 8u", ".control", "run", "print v(out)", ".endc", ".end"])
SCH = 'v {xschem}\nC {code.sym} 0 0 0 0 {name=A only_toplevel=true value=".control\ntran 1n \\{tend\\}\nprint x\n.endc"}\n'
check("schematic and netlist text match", an.from_testbench(SCH)[0].tb == "tran 1n {tend}")

if len(sys.argv) > 1:
    from fossedalab.workspace import Workspace
    ws = Workspace(Path(sys.argv[1]).resolve())
    LIB, quiet = "opamp_tut", lambda *a: None

    def run(cell, setup):
        r = simenv.run_nominal(ws, LIB, cell, setup, echo=quiet).results[0]
        return r, r.values

    def fresh(cell):
        s = simenv.Setup.load(ws, LIB, cell)
        s.analyses = an.sync([], s.schematic_text(ws, LIB, cell))
        s.name = "tbana"
        return s
    s = fresh("tb_opamp_tran")
    r0, ref = run("tb_opamp_tran", s)
    names = {o.name for o in s.outputs}
    check("tb_opamp_tran as it is", r0.ok and names <= set(ref), str((r0.error, ref)))
    for label, p in (("stop 10u", {"tstop": "10u"}), ("step 2n", {"tstep": "2n"}), ("largest step 1n", {"tmax": "1n"})):
        s = fresh("tb_opamp_tran")
        s.analyses[0].params.update(p)
        r, v = run("tb_opamp_tran", s)
        close = all(n in v and abs(v[n] - ref[n]) <= 0.02 * abs(ref[n]) for n in names)
        check(f"tb_opamp_tran, {label}: every measurement, within 2 %", r.ok and close, f"{r.error} {ref} {v}")
    s = fresh("tb_opamp_tran")
    s.analyses = [an.parse_command("tran 1n 10u")]
    r, v = run("tb_opamp_tran", s)
    check("tb_opamp_tran, setup of the older version", r.ok and names <= set(v), f"{r.error} {v}")
    s = fresh("tb_opamp_tran")
    s.analyses.append(an.parse_command("op"))
    r, v = run("tb_opamp_tran", s)
    check("tb_opamp_tran with an added op", r.ok and names <= set(v), f"{r.error} {v}")
    s = fresh("tb_opamp_ac")
    r0, ref = run("tb_opamp_ac", s)
    from fossedalab import calculator as calc
    s.analyses.append(an.parse_command("noise v(out) VIN dec 20 1 100meg"))
    s.outputs.insert(0, simenv.Output("vn", expr=";".join(calc.MEASURES["noise_in"].code("vn", {"f": "1k"}, s.plots()))))
    r, v = run("tb_opamp_ac", s)
    check("tb_opamp_ac with an added noise: every output and the waveform stay",
          r.ok and v.pop("vn", 0) > 0 and v == ref and r.wave == r0.wave, f"{r.error} {ref} {v}")
    s = fresh("tb_opamp_ac")
    s.analyses[0].enabled = False
    r, v = run("tb_opamp_ac", s)
    check("tb_opamp_ac without op: the AC measurements stay",
          all(abs(v.get(n, 0) - ref[n]) < 1e-6 * abs(ref[n]) for n in ("a0", "ugf", "pm")) and "vos" not in v, str(v))

print("ALL PASS" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
