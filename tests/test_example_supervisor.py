"""fossedalab example opamp-supervisor: the op-amp as the tutorial's own workspace has it.

    python3 tests/test_example_supervisor.py TMPDIR      (inside the container, IHP SG13G2)

Builds it in a new workspace, then runs what it adds and compares with the numbers
the tutorial quotes (chapters 8b, 10 and 13), and checks that the plain example
'opamp' (what students get) has none of it.
"""

import json
import subprocess
import sys
from pathlib import Path

T = Path(sys.argv[1]).resolve()
T.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from fossedalab import project as pj, simenv  # noqa: E402
from fossedalab.workspace import Workspace  # noqa: E402

VALUES = json.loads((Path(__file__).resolve().parent.parent / "wordpress" / "fossedalab-tutorial" / "content"
                     / "values" / "ihp-sg13g2.json").read_text())
fails = []
LIB, TB = "opamp_tut", "tb_opamp_ac"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"   ({detail})" if detail and not cond else ""), flush=True)
    if not cond:
        fails.append(name)


def fl(ws, *args):
    return subprocess.run([sys.executable, "-m", "fossedalab", "-w", str(ws), *args], capture_output=True, text=True)


def near(a, b, tol):
    return a is not None and abs(float(a) - float(b)) <= tol


def quiet(*_):
    pass


# --- the plain example stays as it was ---------------------------------------------------
P = T / "plain"
fl(P, "init")
r = fl(P, "example", "opamp", "--no-layout")
check("example opamp: builds", r.returncode == 0, r.stderr[-300:])
pw = Workspace(P)
check("example opamp: none of the walkthroughs", simenv.Setup.names(pw, LIB, TB) == ["", "model"]
      and not (P / "projects" / "my_datasheet.project.json").exists() and not pw.cell_dir(LIB, "tb_cmrr").exists(),
      simenv.Setup.names(pw, LIB, TB))
m = simenv.Setup.load(pw, LIB, TB, "model")
check("example opamp: the model's spread at 0", m.variables.get("A0dB_sd") == "0")

# --- opamp-supervisor ------------------------------------------------------------------------
W = T / "sup"
fl(W, "init")
r = fl(W, "example", "opamp-supervisor")
check("example opamp-supervisor: builds", r.returncode == 0, r.stderr[-500:])
print(r.stdout)
ws = Workspace(W)
check("setups default, forms, model, sweep",
      set(simenv.Setup.names(ws, LIB, TB)) == {"", "forms", "model", "sweep"}, simenv.Setup.names(ws, LIB, TB))
check("projects opamp_char, opamp_full, my_datasheet",
      {p.name.split(".")[0] for p in (W / "projects").glob("*.project.json")} >= {"opamp_char", "opamp_full", "my_datasheet"})
check("chapter 13's testbenches in the library, not in work",
      all(ws.cell_dir(LIB, c).is_dir() for c in ("tb_offset", "tb_ol", "tb_cmrr"))
      and not any(ws.cell_dir("work", c).exists() for c in ("tb_offset", "tb_ol", "tb_cmrr")))
check("no exercise solution", not (ws.cell_dir(LIB, "opamp") / "opamp_2pole.va").exists())

# 8b: forms (AC 20 points, noise, vn1k): 57.61 dB, 16.18 MHz, 60.37 deg, 345.5 nV/sqrt(Hz)
s = simenv.Setup.load(ws, LIB, TB, "forms")
v = simenv.run_nominal(ws, LIB, TB, s, echo=quiet).results[0].values
v = {k: x * {"ugf": 1e-6, "vn1k": 1e9}.get(k, 1) for k, x in v.items() if isinstance(x, float)}   # as shown
check("8b forms: A0 57.61 dB", near(v.get("a0"), 57.61, 0.01), v)
check("8b forms: UGF 16.18 MHz with 20 points", near(v.get("ugf"), 16.18, 0.01), v)
check("8b forms: PM 60.37 deg", near(v.get("pm"), 60.37, 0.01), v)
check("8b forms: vn1k 345.5 nV/sqrt(Hz)", near(v.get("vn1k"), 345.5, 0.6), v)

# 8b: sweep (ibias 4u..12u x temp): UGF 8.52 / 16.17 / 18.26 MHz at 27 C; 19.72 and 12.48 at 10u; 14.09 at 12u, 125 C
s = simenv.Setup.load(ws, LIB, TB, "sweep")
rs = simenv.run_sweep(ws, LIB, TB, s, echo=quiet)
ugf = {r.name: r.values["ugf"] / 1e6 for r in rs.results if r.values.get("ugf") is not None}
check("8b sweep: 15 points", len(ugf) == 15, list(ugf))


def at(ib, t):
    return next((u for n, u in ugf.items() if f"ibias={ib}" in n and n.endswith(f"temp={t}")), None)


for ib, t, want in (("4u", "27", 8.52), ("10u", "27", 16.17), ("12u", "27", 18.26),
                    ("10u", "-40", 19.72), ("10u", "125", 12.48), ("12u", "125", 14.09)):
    check(f"8b sweep: UGF {want} MHz at {ib}, {t} C", near(at(ib, t), want, 0.01), at(ib, t))

# 10: the model with the transistor-level statistics: offset 1.58 +- 2.04 mV over 200 runs
s = simenv.Setup.load(ws, LIB, TB, "model")
check("10: the statistics in the model's variables",
      s.variables.get("A0dB_sd") == "0.031" and s.variables.get("GBW_sd") == "2.28e5", s.variables)
rs = simenv.run_montecarlo(ws, LIB, TB, s, echo=quiet)
st = {k: x * 1e3 for k, x in rs.stats("vos").items() if k in ("mean", "std")}      # mV
check(f"10: model Monte Carlo offset {VALUES['va_mc_vos_mean']} +- {VALUES['va_mc_vos_std']} mV",
      near(st["mean"], VALUES["va_mc_vos_mean"], 0.01) and near(st["std"], VALUES["va_mc_vos_std"], 0.01), st)

# 13: my_datasheet gives the numbers of opamp_full (CMRR 64.0 dB at tt, 64.2 mean over mismatch)
res = pj.run(ws, pj.Project.load(ws, "my_datasheet"), echo=quiet)
cm = next((r.values.get("cmrr") for r in res["cmrr"].rs.results if r.name == "tt_27C"), None)
check(f"13: CMRR {VALUES['full_cmrr']} dB at tt_27C", near(cm, VALUES["full_cmrr"], 0.05), cm)
mc = res["cmrr_mc"].rs.stats("cmrr")
check(f"13: CMRR over mismatch, mean {VALUES['full_mc_cmrr_mean']} dB", near(mc["mean"], VALUES["full_mc_cmrr_mean"], 0.05),
      mc)

print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)}")
sys.exit(1 if fails else 0)
