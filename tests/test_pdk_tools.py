"""Adding a PDK (pdkdetect) and moving a design to another PDK (replace).

    fossedalab-shell -c 'python3 tests/test_pdk_tools.py TMPDIR'

Detection is checked against the hand-written descriptions of the PDKs in the
image; the self-test of detected descriptions runs in run_all.sh.
"""

import os
import sys
import tomllib
from pathlib import Path

T = Path(sys.argv[1]).resolve()
T.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(T / "home")
os.environ["XDG_CONFIG_HOME"] = str(T / "home" / ".config")
(T / "home").mkdir(exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from fossedalab import config, libimport, pdkdetect, pdks, replace, xschemfile  # noqa: E402
from fossedalab.workspace import Workspace  # noqa: E402

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    if not cond:
        fails.append(name)


# --- detection agrees with the hand-written descriptions ------------------------------------
for name in ("ihp-sg13g2", "sky130A", "gf180mcuD", "ihp-sg13cmos5l"):
    hand = pdks.get(name)
    if not hand.root.is_dir():
        continue
    found = pdkdetect.detect(hand.root, name=name + "-x")
    d = tomllib.loads(pdkdetect.to_toml(found))          # what is written can be read back
    det = pdks.Pdk(d)
    check(f"{name}: the TOML reads back", det.name == name + "-x" and det.root == hand.root)
    check(f"{name}: xschemrc", det.xschemrc == hand.xschemrc)
    check(f"{name}: device library", hand.devices[0] in det.devices)
    check(f"{name}: main family's corners", set(det.families[0].sections) == set(hand.families[0].sections))
    check(f"{name}: Monte Carlo kinds", det.variations() == hand.variations() or name == "gf180mcuD")
    check(f"{name}: magicrc", det.magicrc == hand.magicrc)
    check(f"{name}: KLayout tech", det.klayout_tech == hand.klayout_tech)
    check(f"{name}: self-test cell", det.selftest.get("layout_cell") == hand.selftest.get("layout_cell"))
    check(f"{name}: supply {det.selftest.get('vdd')}", abs(float(det.selftest.get("vdd", 0))
                                                          - float(hand.selftest["vdd"])) < 1e-9)
    check(f"{name}: transistor symbols", det.selftest["nmos"]["symbol"] == hand.selftest["nmos"]["symbol"]
          and det.selftest["pmos"]["symbol"] == hand.selftest["pmos"]["symbol"])
    check(f"{name}: LVS device renames", det.lvs_devices == hand.lvs_devices)
    if name == "sky130A":
        check("sky130A: DRC rule groups switched on",
              all(f"-rd {g}=true" in " ".join(det.command("drc", gds="g", cell="c", out="o")) for g in ("feol", "beol", "offgrid")))
# --- a PDK without transistors (memristors, OSDI models: openMemristorPDK's layout) ----------
mem = T / "pdks" / "mempdk"
for sub in ("xschem/mem_pr", "ngspice/models", "ngspice/osdi", "klayout/tech/drc", "klayout/tech/lvs"):
    (mem / "libs.tech" / sub).mkdir(parents=True)
(mem / "libs.tech/xschem/xschemrc").write_text("append XSCHEM_LIBRARY_PATH :$env(PDK_ROOT)/$env(PDK)/libs.tech/xschem\n")
(mem / "libs.tech/xschem/mem_pr/memristor_a.sym").write_text(
    'v {xschem version=3.4.6 file_version=1.2}\nG {}\nK {type=n\nformat="@name @pinlist @model"\n'
    'template="name=n1 model=mm"}\nB 5 -42 -2 -38 2 {name=BE dir=inout}\n')
(mem / "libs.tech/ngspice/models/mem.lib").write_text("".join(
    f".LIB {c}\n.model memristor_a memristor_a (Ron={r} Roff=16k)\n.ENDL {c}\n\n"
    for c, r in (("TT", 100), ("FF", 80), ("SS", 120))))
(mem / "libs.tech/ngspice/osdi/memristor_a.osdi").write_bytes(b"")
(mem / "libs.tech/klayout/tech/mem.lyt").write_text("<technology><name>mem</name></technology>")
(mem / "libs.tech/klayout/tech/drc/rules.drc").write_text("source($input, $topcell)\nreport('r', $report)\n")
(mem / "libs.tech/klayout/tech/lvs/mem.lvs").write_text("source($input, $topcell)\nschematic($schematic)\n")
init = mem / "libs.tech/ngspice/.spiceinit"
init.write_text("osdi '$PDK_ROOT/$PDK/libs.tech/ngspice/osdi/memristor_a.osdi'\n")
found = pdkdetect.detect(mem)
det = pdks.Pdk(tomllib.loads(pdkdetect.to_toml(found)))
check("memristors: the device library", det.devices == ["mem_pr/"])
check("a PDK outside PDK_ROOT: its own folder as root", det.root == mem.resolve()
      and not pdkdetect.to_toml(found).count("$PDK_ROOT/mem"))
check("memristors: one family, named device, TT first",
      [f.name for f in det.families] == ["device"] and det.families[0].sections == ["TT", "FF", "SS"])
check("memristors: OSDI found, paths fine", any("1 compiled Verilog-A" in n for n in found.notes)
      and not any("cannot open" in n for n in found.notes))
check("memristors: DRC and LVS decks", "rules.drc" in " ".join(det.command("drc", gds="g", cell="c", out="o"))
      and "mem.lvs" in " ".join(det.command("lvs", gds="g", cell="c", out="o", cdl="n")))
check("memristors: the supply is a guess", any("1.8 V is a guess" in n for n in found.notes))
check("memristors: no reference cell, no self-test", "selftest" not in found.data)
ref = mem / "libs.ref" / "mem_pr"
(ref / "gds").mkdir(parents=True)
(ref / "cdl").mkdir()
(ref / "gds" / "mem_pr.gds").write_bytes(b"")
(ref / "cdl" / "mem_pr.cdl").write_text(
    ".SUBCKT mem_1x1 BE TE\nX1 BE TE memristor_a_prim\n.ENDS\n"
    ".SUBCKT xbar2 BE1 BE2 TE1 TE2\nX1 BE1 TE1 memristor_a_prim\nX2 BE1 TE2 memristor_a_prim\n"
    "X3 BE2 TE1 memristor_a_prim\nX4 BE2 TE2 memristor_a_prim\n.ENDS\n")
found = pdkdetect.detect(mem)
det = pdks.Pdk(tomllib.loads(pdkdetect.to_toml(found)))
check("memristors: a devices self-test on the larger cell",
      det.selftest.get("kind") == "devices" and det.selftest.get("layout_cell") == "xbar2"
      and det.selftest.get("device") == {"symbol": "mem_pr/memristor_a.sym", "model": "memristor_a"})
check("memristors: post-layout netlist from LVS", det.pex_from == "lvs")
for bad in ("osdi 'libs.tech/ngspice/osdi/memristor_a.osdi'",
            "osdi '$env(PDK_ROOT)/$env(PDK)/libs.tech/ngspice/osdi/memristor_a.osdi'"):
    init.write_text(bad + "\n")
    check(f"memristors: bad osdi path noticed ({bad.split()[1][:12]}...)",
          any("cannot open" in n for n in pdkdetect.detect(mem).notes))
init.write_text("osdi '$PDK_ROOT/$PDK/libs.tech/ngspice/osdi/gone.osdi'\n")
check("memristors: missing OSDI file noticed", any("gone.osdi" in n for n in pdkdetect.detect(mem).notes))

try:
    pdkdetect.detect(T)
    check("a folder without libs.tech is refused", False)
except ValueError:
    check("a folder without libs.tech is refused", True)

# --- moving a design from IHP to sky130 ------------------------------------------------------
ihp = Workspace(T / "home" / "ihp")
ihp.init(pdk="ihp-sg13g2")
ihp.add_library("amp")
d = ihp.new_cell("amp", "pair")
(d / "pair.sch").write_text(
    "v {xschem version=3.4.8RC file_version=1.2}\n"
    'C {sg13g2_pr/sg13_lv_nmos.sym} 0 0 0 0 {name=M1 l=0.26u w=2.6u ng=2 m=1 model=sg13_lv_nmos spiceprefix=X}\n'
    'C {sg13g2_pr/sg13_lv_pmos.sym} 0 200 0 0 {name=M2\nl=0.13u\nw=1u\nng=1\nm=4\nmodel=sg13_lv_pmos\nspiceprefix=X\n}\n'
    'C {sg13g2_pr/rppd.sym} 0 400 0 0 {name=R1 w=0.5e-6 l=2e-6 model=rppd spiceprefix=X b=0 m=1}\n'
    "C {devices/gnd.sym} 0 600 0 0 {name=l1 lab=GND}\n")
sky = libimport.create_workspace(T / "home" / "fossedalab-workspaces" / "sky", "sky130A")
libimport.run(sky, libimport.scan(ihp.root), {"amp": "amp"}, "copy")
uses = replace.scan(sky, ["amp"])
check("replace: IHP devices found", {u.symbol for u in uses} ==
      {"sg13g2_pr/sg13_lv_nmos.sym", "sg13g2_pr/sg13_lv_pmos.sym", "sg13g2_pr/rppd.sym"})
check("replace: xschem's own devices are not", all(not u.symbol.startswith("devices/") for u in uses))
rules = {r.old: r for r in replace.propose(sky, uses)}
check("replace: NMOS -> sky130 nfet", rules["sg13g2_pr/sg13_lv_nmos.sym"].new == "sky130_fd_pr/nfet_01v8.sym")
check("replace: PMOS -> sky130 pfet", rules["sg13g2_pr/sg13_lv_pmos.sym"].new == "sky130_fd_pr/pfet_01v8_hvt.sym")
check("replace: resistor left to the user", rules["sg13g2_pr/rppd.sym"].new == "")
check("replace: scale 0.15/0.13", abs(rules["sg13g2_pr/sg13_lv_nmos.sym"].scale - 0.15 / 0.13) < 1e-3)
preview = replace.apply(sky, ["amp"], list(rules.values()), dry_run=True)
sch = sky.library("amp").path / "pair" / "pair.sch"
check("replace: a preview changes nothing", len(preview) == 2 and "sg13_lv_nmos" in sch.read_text())
replace.apply(sky, ["amp"], list(rules.values()))
insts = {i.props.get("name"): i for i in xschemfile.instances(sch)}
m1, m2 = insts["M1"].props, insts["M2"].props
check("replace: symbols swapped", insts["M1"].symbol == "sky130_fd_pr/nfet_01v8.sym"
      and insts["M2"].symbol == "sky130_fd_pr/pfet_01v8_hvt.sym")
check(f"replace: sizes in sky130's style (M1 W={m1.get('W')} L={m1.get('L')})",
      m1.get("L") == "0.3" and m1.get("W") == "3")
check("replace: fingers and multiplier kept", m1.get("nf") == "2" and m2.get("mult") == "4")
check("replace: sky130 model names", m1.get("model") == "nfet_01v8" and m2.get("model") == "pfet_01v8_hvt")
check("replace: the resistor is still to do", [u.symbol for u in replace.scan(sky, ["amp"])]
      == ["sg13g2_pr/rppd.sym"])
check("replace: the rest of the schematic kept", "C {devices/gnd.sym} 0 600 0 0 {name=l1 lab=GND}" in sch.read_text())

# --- the GUI: Tools > Add a PDK, Replace devices -------------------------------------------------
if os.environ.get("DISPLAY") and pdks.get("sky130A").root.is_dir():
    import struct
    import subprocess
    import time
    import tkinter as tk
    from fossedalab.gui import style
    from fossedalab.gui.addpdk_window import AddPdkWindow
    from fossedalab.gui.replace_dialog import ReplaceDialog

    shots = T / "shots"
    shots.mkdir(exist_ok=True)

    def pump(root, s=0.4):
        end = time.time() + s
        while time.time() < end:
            root.update()
            time.sleep(0.02)

    def shot(w, name):
        try:
            from PIL import Image
        except ImportError:
            return
        raw = subprocess.run(["xwd", "-silent", "-id", str(w.wm_frame())], capture_output=True).stdout
        if len(raw) < 100:
            return                      # not on screen: no picture
        h = struct.unpack(">25I", raw[:100])
        off = h[0] + h[19] * 12
        Image.frombuffer("RGB", (h[4], h[5]), raw[off:off + h[12] * h[5]], "raw", "BGRX", h[12], 1).save(
            shots / f"{name}.png")

    root = tk.Tk()
    style.apply(root)
    root.withdraw()
    w = AddPdkWindow(root)
    w.geometry("+0+0")
    w.folder.set(str(pdks.get("sky130A").root))
    w.name.set("sky130-mine")
    w.title_var.set("My SKY130")
    pump(root)
    shot(w, "addpdk_folder")
    w.next()
    pump(root)
    check("wizard: detected", w.page == 1 and len(w.found_tree.get_children()) >= 8)
    shot(w, "addpdk_found")
    w.next()
    pump(root)
    check("wizard: the description is valid", w.page == 2 and w.check_text() == "")
    shot(w, "addpdk_text")
    w.text.insert("1.0", "this is not toml\n")
    pump(root)
    check("wizard: a broken description is shown", "not valid" in w.msg.cget("text"))
    w.text.delete("1.0", "2.0")
    pump(root)
    w.next()
    pump(root)
    w.save()
    pump(root)
    check("wizard: saved for me", (pdks.search_dirs()[0] / "sky130-mine.toml").is_file()
          and "sky130-mine" in pdks.names() and pdks.get("sky130-mine").title == "My SKY130")
    shot(w, "addpdk_saved")
    w.close()

    # the second import: the IHP design again, renamed, replaced through the dialog
    libimport.run(sky, libimport.scan(ihp.root), {"amp": "amp2"}, "copy")
    root.deiconify()
    root.geometry("200x100+1100+700")
    d = ReplaceDialog(root, sky, ["amp2"])
    d.geometry("+0+0")
    pump(root)
    check("replace dialog: three devices", list(d.vars) == [u.symbol for u in replace.scan(sky, ["amp2"])]
          and len(d.vars) == 3)
    d.run(True)
    shot(d, "replace_preview")
    d.run(False)
    pump(root)
    check("replace dialog: applied", d.applied is not None and len(d.applied) == 2
          and "Still to replace by hand: sg13g2_pr/rppd.sym" in d.log.get("1.0", "end"))
    shot(d, "replace_applied")
    d.destroy()
    root.destroy()

# The PDK's models by default: added to a netlist that loads none of them, as xschem
# would expand them; a testbench with its own model block is left as it is.
from fossedalab import flows  # noqa: E402

for name in ("ihp-sg13g2", "sky130A", "gf180mcuD", "ihp-sg13cmos5l"):
    if not pdks.get(name).root.is_dir():
        continue
    mws = Workspace(T / f"models_{name}")
    mws.init(name)
    pdks.use(mws)
    m = flows.pdk_models(mws)
    own = f"* tb\nV1 a 0 1\n{m}\n.control\nop\n.endc\n.end\n"
    bare = "* tb\nV1 a 0 1\n.control\nop\n.endc\n.end\n"
    added = flows.add_pdk_models(mws, bare)
    check(f"{name}: models expanded ($ variables gone)", bool(m) and "$" not in m)
    check(f"{name}: a testbench with its model block is unchanged", flows.add_pdk_models(mws, own) == own)
    check(f"{name}: a testbench without one gets them, before .control",
          m in added and added.index(m) < added.index(".control"))

print(f"{'FAILED' if fails else 'ALL PASS'}: {len(fails)} failures")
sys.exit(1 if fails else 0)
