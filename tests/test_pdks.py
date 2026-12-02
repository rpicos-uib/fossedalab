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
    check(f"{name}: Monte Carlo variations {p.variations()}", len(p.variations()) >= 1)
    check(f"{name}: model line names the first family",
          bool(re.search(p.families[0].lib, p.models, re.I)))

# The IHP description gives exactly what was hardcoded before.
ihp = pdks.get("ihp-sg13g2")
check("IHP sections", [f.sections for f in ihp.families] == [
    ["mos_tt", "mos_ss", "mos_ff", "mos_sf", "mos_fs"],
    ["cap_typ", "cap_bcs", "cap_wcs"], ["res_typ", "res_bcs", "res_wcs"]])
tb = ".lib cornerMOSlv.lib mos_tt\n.lib cornerRES.lib res_typ\n.control\nop\n.endc\n.end\n"
c = simenv.Corner("x", mos="mos_ss", res="res_wcs")
check("IHP corner sections", ".lib cornerMOSlv.lib mos_ss\n.lib cornerRES.lib res_wcs\n"
      in simenv.job_netlist(tb, c, {}))
net = simenv.job_netlist(tb, c, {}, variation="process")
check("IHP process variation", "mos_ss_stat" in net and "res_stat" in net and "res_wcs" not in net)
net = simenv.job_netlist(tb, c, {}, variation="mismatch")
check("IHP mismatch variation", "mos_ss_mismatch" in net and "res_wcs_mismatch" in net)
tb_cap = ".lib cornerMOShv.lib mos_tt\n.control\nop\n.endc\n.end\n"
check("hv models follow the corner", "cornerMOShv.lib mos_ss" in simenv.job_netlist(tb_cap, c, {}))
check("Monte Carlo choices", simenv.variations() == ["mismatch", "process"])

print(f"{'FAILED' if fails else 'ALL PASS'}: {len(fails)} failures")
sys.exit(1 if fails else 0)
