"""The PDK descriptions (share/pdks/*.toml) load, and every file they name
exists in the image.

    fossedalab-shell -c 'python3 tests/test_pdks.py'
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from fossedalab import pdks, simenv  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


shipped = sorted(p.stem for p in (ROOT / "share" / "pdks").glob("*.toml"))
check("ihp-sg13g2 is shipped", "ihp-sg13g2" in shipped)
for name in shipped:
    p = pdks.get(name)
    check(f"{name}: folder {p.root}", p.root.is_dir())
    for what, f in (("xschemrc", p.xschemrc), ("magicrc", p.magicrc), ("ngspice init", p.spice_init_dir)):
        check(f"{name}: {what}", f is not None and f.exists())
    check(f"{name}: KLayout tech", bool(p.klayout_tech))
    libs = p.libraries()
    check(f"{name}: device libraries {[l.name for l in libs]}", len(libs) >= 1)
    for lib in libs:
        if lib.layout:
            check(f"{name}: {lib.name} layout", lib.layout.is_file())
    for d in p.symbol_dirs():
        check(f"{name}: symbol dir {d.name}", d.is_dir())
    for key in ("drc", "lvs"):
        argv = p.command(key, gds="x.gds", cell="x", cdl="x.cdl", out="/tmp")
        scripts = [a for a in argv if a.startswith(str(p.root))]
        check(f"{name}: {key} script exists", all(Path(s).exists() for s in scripts) and scripts)
    check(f"{name}: families", len(p.families) >= 1)
    check(f"{name}: Monte Carlo variations {p.variations() or '(none)'}",
          len(p.variations()) >= 1 or name == "gf180mcuD")      # gf180: no spread in ngspice yet
    check(f"{name}: self-test section", {"nmos", "pmos", "layout", "layout_cell"} <= set(p.selftest)
          and p.path(p.selftest["layout"]).is_file())
    check(f"{name}: model line names the first family",
          bool(re.search(p.families[0].lib, p.models, re.I)))

# The IHP description gives exactly what was hardcoded before.
ihp = pdks.get("ihp-sg13g2")
check("IHP sections", [f.sections for f in ihp.families] == [
    ["mos_tt", "mos_ss", "mos_ff", "mos_sf", "mos_fs"],
    ["cap_typ", "cap_bcs", "cap_wcs"], ["res_typ", "res_bcs", "res_wcs"]])
tb = ".lib cornerMOSlv.lib mos_tt\n.lib cornerRES.lib res_typ\n.control\nop\n.endc\n.end\n"
c = simenv.Corner("x", sections={"mos": "mos_ss", "res": "res_wcs"})
check("IHP corner sections", ".lib cornerMOSlv.lib mos_ss\n.lib cornerRES.lib res_wcs\n"
      in simenv.job_netlist(tb, c, {}))
net = simenv.job_netlist(tb, c, {}, variation="process")
check("IHP process variation", "mos_ss_stat" in net and "res_stat" in net and "res_wcs" not in net)
net = simenv.job_netlist(tb, c, {}, variation="mismatch")
check("IHP mismatch variation", "mos_ss_mismatch" in net and "res_wcs_mismatch" in net)
tb_cap = ".lib cornerMOShv.lib mos_tt\n.control\nop\n.endc\n.end\n"
check("hv models follow the corner", "cornerMOShv.lib mos_ss" in simenv.job_netlist(tb_cap, c, {}))
check("Monte Carlo choices", simenv.variations() == ["mismatch", "process"])

# Corners saved as before (flat JSON), whatever the PDK's families.
old_json = {"name": "ss_-40C", "enabled": True, "mos": "mos_ss", "cap": "cap_wcs", "res": "res_typ",
            "temp": -40, "vars": {"vdd": "1.1"}}
c = simenv.Corner.from_json(old_json)
check("corner JSON: read", c.sections == {"mos": "mos_ss", "cap": "cap_wcs", "res": "res_typ"}
      and c.temp == -40 and c.vars == {"vdd": "1.1"})
check("corner JSON: written the same", c.to_json() == {**old_json, "temp": -40.0})
check("a family not given is typical", simenv.Corner("x").section(ihp.families[1]) == "cap_typ")

# gf180: every family in one file; a corner changes only its own lines, adds none.
gf = pdks.get("gf180mcuD")
pdks.activate(gf)
tb = (".include /m/design.ngspice\n.lib /m/sm141064.ngspice typical\n.lib /m/sm141064.ngspice res_typical\n"
      ".control\nop\n.endc\n.end\n")
net = simenv.job_netlist(tb, simenv.Corner("ss", sections={"mos": "ss", "res": "res_ss", "cap": "mimcap_ss"}), {})
check("gf180: MOS and RES lines follow the corner", ".lib /m/sm141064.ngspice ss\n" in net
      and ".lib /m/sm141064.ngspice res_ss\n" in net)
check("gf180: no line added for MIM", "mimcap" not in net)
check("gf180: no Monte Carlo", simenv.variations() == [])
pdks.activate(ihp)

# LVS: devices the KLayout rules know by another name (sky130's MIM capacitors).
from fossedalab import flows  # noqa: E402
sky = pdks.get("sky130A")
cdl = ("* c\n.subckt opamp a b\nXM1 a b a a sky130_fd_pr__nfet_01v8 L=1 W=8 nf=4 m=1\n"
       "XC1 out1 OUT sky130_fd_pr__cap_mim_m3_1 W=20.0 L=20.0 m=1\nXC2 a b sky130_fd_pr__cap_mim_m3_1 W=2 L=3 m=2\n.ends\n")
out = flows.lvs_rewrite(cdl, sky.lvs_devices)
check("lvs_devices: the MIM capacitor as KLayout's SKY130 rules want it",
      "C1 out1 OUT sky130_fd_pr__model__cap_mim A=400 P=80\n" in out)
check("lvs_devices: m multiplies area and perimeter", "C2 a b sky130_fd_pr__model__cap_mim A=12 P=20\n" in out)
check("lvs_devices: other lines unchanged", "XM1 a b a a sky130_fd_pr__nfet_01v8 L=1 W=8 nf=4 m=1\n" in out
      and out.startswith("* c\n.subckt opamp a b\n") and out.endswith(".ends\n"))
check("lvs_devices: none for IHP", ihp.lvs_devices == {} and flows.lvs_rewrite(cdl, {}) == cdl)
try:
    flows.lvs_rewrite("XC1 a b capx W=1\n", {"capx": {"element": "C", "params": "A={W*L}"}})
    check("lvs_devices: a missing parameter is an error", False)
except flows.FlowError as e:
    check("lvs_devices: a missing parameter is an error", "L" in str(e))

print(f"{'FAILED' if fails else 'ALL PASS'}: {len(fails)} failures")
sys.exit(1 if fails else 0)
