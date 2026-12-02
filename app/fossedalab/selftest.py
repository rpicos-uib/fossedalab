"""``fossedalab selftest [--pdk NAME]``: every tool and flow, on real PDK data.

Builds a throw-away workspace for the PDK (default IHP SG13G2) with an
inverter whose schematic is generated from the PDK's transistors and whose
layout is the PDK's own standard-cell inverter (the description's
[selftest] section: same sizes, so LVS can match), then runs: symbol
generation, hierarchy, testbench, simulation, corners, Monte Carlo, DRC,
LVS, PEX and a post-layout simulation of the extracted inverter. This is
what the install script runs to say "the machine is ready".
"""

from __future__ import annotations

import datetime
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import config, flows, pdks, hierarchy, templates, xschemfile
from .workspace import Workspace

CELL = "inv"


def _check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{': ' + detail if detail else ''}", flush=True)
    return ok


def _tool_versions() -> list[bool]:
    results = []
    for argv, needle in ((["xschem", "--version"], "XSCHEM"),
                         (["klayout", "-v"], "KLayout"),
                         (["ngspice", "--version"], "ngspice"),
                         (["magic", "--version"], "."),
                         (["openvaf", "--version"], "OpenVAF"),
                         (["netgen", "-batch", "quit"], "Netgen"),
                         (["iverilog", "-V"], "Icarus"),
                         (["yosys", "-V"], "Yosys")):
        try:
            out = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                                 stdin=subprocess.DEVNULL)
            text = (out.stdout + out.stderr).strip()
            line = next((ln for ln in text.splitlines() if needle.lower() in ln.lower()), "")
            results.append(_check(argv[0], bool(line), line.strip()[:70]))
        except (OSError, subprocess.TimeoutExpired) as e:
            results.append(_check(argv[0], False, str(e)))
    return results


def _pins(ws: Workspace) -> dict[str, str]:
    """The standard cell's pin names (IHP: A Y VDD VSS; the bulks are the supplies)."""
    p = {"in": "A", "out": "Y", "vdd": "VDD", "vss": "VSS", **ws.pdk.selftest.get("pins", {})}
    p.setdefault("vdd_bulk", p["vdd"])
    p.setdefault("vss_bulk", p["vss"])
    return p


def _device(spec: dict, name: str) -> tuple[str, dict]:
    props = {k: str(v) for k, v in spec.items() if k != "symbol"}
    return spec["symbol"], {"name": name, **props}


def build_inverter(ws: Workspace, lib: str = "work") -> None:
    """Schematic generated from the PDK's transistors; layout copied from its
    standard-cell inverter."""

    st = ws.pdk.selftest
    ws.new_cell(lib, CELL)
    paths = hierarchy.search_path(ws)
    b = xschemfile.SchematicBuilder(lambda ref: hierarchy.resolve_symbol(ref, paths))
    n = _pins(ws)
    sym, props = _device(st["pmos"], "M2")
    b.device(sym, 300, -400, props, {"D": n["out"], "G": n["in"], "S": n["vdd"], "B": n["vdd_bulk"]})
    sym, props = _device(st["nmos"], "M1")
    b.device(sym, 300, -200, props, {"D": n["out"], "G": n["in"], "S": n["vss"], "B": n["vss_bulk"]})
    b.pin("ipin", 100, -300, n["in"])
    b.pin("opin", 500, -300, n["out"])
    b.pin("iopin", 100, -500, n["vdd"])
    b.pin("iopin", 100, -100, n["vss"])
    if n["vdd_bulk"] != n["vdd"]:
        b.pin("iopin", 100, -560, n["vdd_bulk"])
    if n["vss_bulk"] != n["vss"]:
        b.pin("iopin", 100, -40, n["vss_bulk"])
    ws.view_path(lib, CELL, "schematic").write_text(b.text())
    templates.update_symbol(ws, lib, CELL)
    templates.extract_gds_cell(ws.pdk.path(st["layout"]), st["layout_cell"],
                               ws.view_path(lib, CELL, "layout"), CELL)


def build_testbench(ws: Workspace, lib: str = "work") -> Path:
    sch = templates.create_testbench(ws, lib, CELL)
    tb = f"tb_{CELL}"
    vdd = float(ws.pdk.selftest.get("vdd", ws.pdk.vdd or 1.2))
    n = _pins(ws)
    sources = {n["vdd"]: vdd, n["vss"]: 0.0, n["vdd_bulk"]: vdd, n["vss_bulk"]: 0.0}
    supplies = "".join(f"V{net} {net} 0 {v:g}\n" for net, v in sources.items())
    a, y = n["in"], n["out"]
    text = sch.read_text().replace(
        "\n.param temp=27\n.control",
        f"\n{supplies}V{a} {a} 0 PULSE(0 {vdd:g} 0.2n 50p 50p 1n 2n)\n"
        ".param temp=27\n.control")
    text = text.replace("save all\nop\n", "save all\ntran 5p 4n\n")
    text = text.replace(f"write {tb}.raw", f"write {tb}.raw\nmeas tran tpd_hl TRIG v({a}) VAL={vdd / 2:g} RISE=1 "
                                            f"TARG v({y}) VAL={vdd / 2:g} FALL=1\necho FOSSEDALAB_TPD $&tpd_hl")
    sch.write_text(text)
    return sch


def _tpd(res: flows.FlowResult) -> float | None:
    if not Path(res.log).is_file():
        return None
    for line in Path(res.log).read_text(errors="replace").splitlines():
        if line.startswith("FOSSEDALAB_TPD"):
            try:
                return float(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def _corners(ws: Workspace) -> tuple[bool, bool | None]:
    """Every corner of the PDK, then each kind of Monte Carlo variation.
    Returns (corners ok, Monte Carlo ok or None if the PDK has none)."""

    from . import simenv
    tb = f"tb_{CELL}"
    setup = simenv.Setup.default(ws, "work", tb)
    setup.outputs = [simenv.Output("tpd_hl", "Delay, falling", scale=1e12, unit="ps")]
    rs = simenv.run_corners(ws, "work", tb, setup, echo=lambda _l: None)
    vals = {r.name: r.values.get("tpd_hl") for r in rs.results}
    fam = ws.pdk.families[0]
    by = {fam.short(c.section(fam)): vals.get(c.name) for c in setup.corners}
    shown = ", ".join(f"{k} {v * 1e12:.1f}" if v else f"{k} -" for k, v in by.items())
    typ = "typical" if "typical" in by else "tt"        # gf180 calls it typical
    order = all(by.values())
    if order and {"ss", typ, "ff"} <= set(by):
        order = by["ss"] > by[typ] > by["ff"]          # slow is slower than typical, fast faster
    corners_ok = _check(f"corners ({len(setup.corners)})", all(r.ok for r in rs.results) and order,
                        f"tpd/ps: {shown}")
    kinds = simenv.variations(ws.pdk)
    if not kinds:
        print("  [ -- ] Monte Carlo: not set up for this PDK")
        return corners_ok, None
    mc_ok = True
    for variation in kinds:
        setup.montecarlo = simenv.MonteCarlo(runs=8, variation=variation, seed=1)
        rs = simenv.run_montecarlo(ws, "work", tb, setup, echo=lambda _l: None)
        st = rs.stats("tpd_hl")
        mc_ok &= _check(f"Monte Carlo, {variation} (8 runs)",
                        st.get("n") == 8 and st.get("std", 0) > 0,
                        f"tpd = {st['mean'] * 1e12:.2f} ± {st['std'] * 1e12:.2f} ps" if st.get("n")
                        else (next((r.error for r in rs.results if r.error), "no values")))
    return corners_ok, mc_ok


def _results_file(pdk: str) -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "fossedalab" / "selftest" / f"{pdk}.json"


def last_result(pdk: str) -> dict | None:
    """The last self-test of ``pdk`` on this account: {"time", "ok", "parts": {sim, corners, mc,
    drc, lvs, pex, post: True | False | None}}."""
    try:
        return json.loads(_results_file(pdk).read_text())
    except (OSError, ValueError):
        return None


def _save_result(pdk: str, ok: bool, parts: dict) -> None:
    try:
        f = _results_file(pdk)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"),
                                 "ok": ok, "parts": parts}, indent=1) + "\n")
    except OSError:
        pass


def run_selftest(where: Path | None = None, pdk: str | None = None) -> int:
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="fossedalab-selftest-", dir=where))
    ws = Workspace(tmp / "ws")
    ws.init(pdk=pdk or pdks.DEFAULT)
    p = pdks.use(ws)
    st = p.selftest
    if not st:
        print(f"{p.name}: its description has no [selftest] section")
        return 1
    quiet = lambda _line: None  # noqa: E731
    print(f"FOSSEDAlab self-test of {p.title} in {tmp}\n\nTools:")
    ok = all(_tool_versions())
    parts: dict[str, bool | None] = {k: None for k in ("sim", "corners", "mc", "drc", "lvs", "pex", "post")}

    print("\nDesign database:")
    try:
        build_inverter(ws)
        ok &= _check("schematic generated", ws.view_path("work", CELL, "schematic").is_file())
        pins = [x.name for x in xschemfile.schematic_pins(ws.view_path("work", CELL, "schematic"))]
        ok &= _check("symbol from pins", ws.view_path("work", CELL, "symbol").is_file(), ", ".join(pins))
        ok &= _check(f"layout from {st['layout_cell']}",
                     templates.gds_top_cells(ws.view_path("work", CELL, "layout")) == [CELL])
        tb = build_testbench(ws)
        tree = hierarchy.build(ws, tb)
        found = [c for c in tree.children if c.cell == CELL]
        ok &= _check("testbench + hierarchy", bool(found) and len(found[0].children) == 2,
                     hierarchy.to_text(tree).replace("\n", " | ")[:90])
    except Exception as e:  # noqa: BLE001 - report anything as a failed check
        ok &= _check("design database", False, repr(e))
        _save_result(p.name, False, parts)
        return 1

    print("\nFlows:")
    res = flows.simulate(ws, "work", f"tb_{CELL}", echo=quiet)
    tpd = _tpd(res)
    parts["sim"] = _check("ngspice simulation", res.ok and tpd is not None,
                          f"{res.summary}; tpd = {tpd * 1e12:.1f} ps" if tpd else res.summary)
    if p.families:
        try:
            parts["corners"], parts["mc"] = _corners(ws)
        except Exception as e:  # noqa: BLE001
            parts["corners"] = _check("corners and Monte Carlo", False, repr(e))
    res = flows.drc(ws, "work", CELL, echo=quiet)
    waive = set(st.get("drc_waive", []))
    found_rules = set((res.outputs or {}).get("violations", {}))
    if res.status == "fail" and found_rules and found_rules <= waive:
        parts["drc"] = _check(f"DRC ({p.name} deck)", True,
                              f"clean but for {', '.join(sorted(found_rules))} (waived for a lone cell)")
    else:
        parts["drc"] = _check(f"DRC ({p.name} deck)", res.ok, res.summary)
    res = flows.lvs(ws, "work", CELL, echo=quiet, extra=shlex.split(st.get("lvs_extra", "")))
    parts["lvs"] = _check(f"LVS ({p.name} deck)", res.ok, res.summary)
    res = flows.pex(ws, "work", CELL, echo=quiet)
    parts["pex"] = _check("PEX (Magic)", res.ok, res.summary)
    res = flows.simulate(ws, "work", f"tb_{CELL}", use_extracted=[CELL], echo=quiet)
    tpd2 = _tpd(res)
    parts["post"] = _check("post-layout simulation", res.ok and tpd2 is not None,
                           f"tpd = {tpd2 * 1e12:.1f} ps (schematic: {tpd * 1e12:.1f} ps)"
                           if tpd and tpd2 else res.summary)
    ok &= all(v is not False for v in parts.values())
    _save_result(p.name, ok, parts)

    print(f"\n{'ALL PASSED' if ok else 'SOME CHECKS FAILED'} in {time.time() - t0:.0f} s")
    if ok:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        print(f"kept for inspection: {tmp}")
    return 0 if ok else 1
