"""Batch flows: netlist, simulate, DRC, LVS, PEX, compile Verilog-A.

Each flow runs in its own folder (sim/<lib>/<cell>/ or
verif/<lib>/<cell>/<flow>/), keeps the full log there and writes a
status.json that the Library Manager and the supervisor read:

    {"flow": "lvs", "status": "pass" | "fail" | "error",
     "summary": "...", "time": 1700000000, "log": "...", "inputs": {...}}
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import cancel, config, pdks, tools
from .workspace import Workspace

Echo = Callable[[str], None]


@dataclass
class FlowResult:
    flow: str
    status: str                 # pass | fail | error
    summary: str
    run_dir: str
    log: str = ""
    time: float = field(default_factory=time.time)
    inputs: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def save(self) -> "FlowResult":
        Path(self.run_dir).mkdir(parents=True, exist_ok=True)
        (Path(self.run_dir) / "status.json").write_text(json.dumps(asdict(self), indent=2))
        return self


class FlowError(Exception):
    pass


def _print(line: str) -> None:
    print(line, flush=True)


def run(argv: list[str], cwd: Path, log: Path, echo: Echo | None = None,
        env: dict[str, str] | None = None, timeout: float | None = None) -> int:
    """Run a command, tee its output to ``log`` and to ``echo`` line by line."""

    echo = echo or _print
    cwd.mkdir(parents=True, exist_ok=True)
    full_env = dict(os.environ)
    full_env["FOSSEDALAB_BATCH"] = "1"
    if env:
        full_env.update(env)
    tok = cancel.current()              # a job of the MCP server that may be cancelled
    if tok and tok.cancelled:
        raise FlowError("cancelled")
    with open(log, "a") as f:
        f.write(f"$ cd {cwd}\n$ {' '.join(argv)}\n")
        echo(f"$ {' '.join(argv)}")
        proc = subprocess.Popen(argv, cwd=str(cwd), env=full_env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                errors="replace", start_new_session=bool(tok))
        if tok:
            tok.add(proc)
        try:
            start = time.time()
            assert proc.stdout is not None
            for line in proc.stdout:
                f.write(line)
                echo(line.rstrip("\n"))
                if timeout and time.time() - start > timeout:
                    proc.kill()
                    echo("fossedalab: timeout, process killed")
                    break
            code = proc.wait()
        finally:
            if tok:
                tok.discard(proc)
        if tok and tok.cancelled:
            f.write("fossedalab: cancelled\n")
            raise FlowError("cancelled")
        return code


def _fresh(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    for name in ("status.json",):
        (d / name).unlink(missing_ok=True)
    return d


# --- netlisting ---------------------------------------------------------------

def netlist(ws: Workspace, lib: str, cell: str, out_dir: Path | None = None,
            lvs: bool = False, schematic: Path | None = None,
            echo: Echo | None = None) -> Path:
    """Netlist a schematic with xschem in batch mode. Returns the netlist path."""
    pdks.use(ws)                 # run with the workspace's PDK

    sch = schematic or ws.view_path(lib, cell, "schematic")
    if not sch.is_file():
        raise FlowError(f"{lib}/{cell} has no schematic")
    rc, env = tools.xschem_setup(ws)
    out_dir = out_dir or ws.sim_dir(lib, cell)
    out_dir.mkdir(parents=True, exist_ok=True)
    argv = ["xschem", "--rcfile", str(rc), "-q", "-x"]
    if lvs:
        argv += ["--tcl", "set lvs_netlist 1; set top_subckt 1"]
    argv += ["-n", "-s", "-o", str(out_dir), str(sch)]
    log = out_dir / ("netlist_lvs.log" if lvs else "netlist.log")
    log.unlink(missing_ok=True)
    produced = out_dir / f"{sch.stem}.spice"
    produced.unlink(missing_ok=True)
    # xschem's exit code is not 0 whenever its connectivity check complains
    # (e.g. "undriven node" for a net driven from a code block, normal in a
    # testbench), so success means: a netlist was written.
    run(argv, out_dir, log, echo, env=env, timeout=300)
    if not produced.is_file():
        raise FlowError(f"xschem could not netlist {sch.name} (see {log})")
    return produced


# --- the PDK's models by default ------------------------------------------------------

_MODELS_CACHE: dict[tuple[str, str], str] = {}
_MODEL_LINE_RE = re.compile(r"^\s*\.(?:lib|include|inc)\s+['\"]?(\S+?)['\"]?(?:\s|$)", re.I | re.M)


def pdk_models(ws: Workspace) -> str:
    """The PDK's model lines (its description's ngspice.models), as a testbench's
    model block gives them: xschem expands their Tcl variables ($::SKYWATER_MODELS,
    $env(PDK_ROOT)...) with the PDK's xschemrc. Empty if they cannot be expanded."""

    text = ws.pdk.models.strip()
    if not text or "$" not in text:
        return text
    key = (ws.pdk.name, text)
    if key not in _MODELS_CACHE:
        rc, env = tools.xschem_setup(ws)
        script = f'puts "FOSSEDALAB_MODELS<<[subst {{{text}}}]>>"; exit'
        full_env = {**os.environ, "FOSSEDALAB_BATCH": "1", **env}
        try:
            out = subprocess.run(["xschem", "--rcfile", str(rc), "-q", "-x", "--command", script],
                                 cwd=str(ws.root), env=full_env, capture_output=True, text=True,
                                 errors="replace", timeout=60).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        m = re.search(r"FOSSEDALAB_MODELS<<(.*?)>>", out, re.S)
        _MODELS_CACHE[key] = m.group(1).strip() if m and "$" not in m.group(1) else ""
    return _MODELS_CACHE[key]


def has_pdk_models(ws: Workspace, text: str) -> bool:
    """Does the netlist load any of the PDK's model files (any family's .lib)?"""

    files = _MODEL_LINE_RE.findall(text)
    return any(re.search(f.lib, path, re.I) for f in ws.pdk.families for path in files if f.lib)


def add_pdk_models(ws: Workspace, text: str) -> str:
    """The netlist with the PDK's models when it loads none of them: a testbench
    simulates with its PDK by default, with no model block drawn by hand."""

    if not ws.pdk.families or has_pdk_models(ws, text):
        return text
    models = pdk_models(ws)
    if not models:
        return text
    block = f"* --- the PDK's models, added by FOSSEDAlab (the testbench has none) ---\n{models}\n"
    m = re.search(r"^\s*\.control\b", text, re.M | re.I) or re.search(r"^\s*\.end\s*$", text, re.M | re.I)
    pos = m.start() if m else len(text)
    return text[:pos] + block + text[pos:]


_EXPR_RE = re.compile(r"\{([^{}]*)\}")


def lvs_rewrite(text: str, devices: dict[str, dict]) -> str:
    """Rewrite the lines of an LVS netlist whose model the PDK's LVS rules know
    by another name (``[klayout.lvs_devices]`` of its description). For each
    schematic model: ``element`` (the SPICE letter the rules want, e.g. C),
    ``model`` (their name) and ``params``, written with {expressions} of the
    line's parameters, e.g. ``A={W*L*m} P={2*(W+L)*m}`` (m is 1 if absent).

      XC1 a b sky130_fd_pr__cap_mim_m3_1 W=20 L=20 m=1
      -> C1 a b sky130_fd_pr__model__cap_mim A=400 P=80
    """

    from .analyses import number

    wanted = {k.lower(): v for k, v in devices.items()}
    if not wanted:
        return text
    out = []
    for line in text.splitlines():
        tok = line.split()
        hit = next((i for i, t in enumerate(tok) if i > 0 and t.lower() in wanted), None)
        if hit is None or line.startswith(("*", ".")):
            out.append(line)
            continue
        spec = wanted[tok[hit].lower()]
        values = {"m": 1.0}
        for t in tok[hit + 1:]:
            k, _, v = t.partition("=")
            try:
                values[k] = number(v)
            except ValueError:
                pass

        def calc(m: re.Match) -> str:
            expr = m.group(1)
            if not re.fullmatch(r"[A-Za-z0-9_.+\-*/() ]*", expr):
                raise FlowError(f"lvs_devices: '{expr}' is not an arithmetic expression")
            try:
                return f"{eval(expr, {'__builtins__': {}}, dict(values)):.6g}"
            except Exception as e:                       # a parameter the line does not have
                raise FlowError(f"lvs_devices: cannot compute {expr} for '{line.strip()}': {e}") from e

        name = tok[0]
        el = spec.get("element", name[0]).upper()
        if name[0] in "xX" and len(name) > 1:
            name = name[1:]
        if name[0].upper() != el:
            name = el + name
        params = _EXPR_RE.sub(calc, spec.get("params", ""))
        out.append(" ".join([name, *tok[1:hit], spec.get("model", tok[hit]), params]).rstrip())
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def erc_messages(log: Path) -> list[str]:
    """xschem's connectivity warnings from a netlist log."""

    if not log.is_file():
        return []
    return [ln.strip() for ln in log.read_text(errors="replace").splitlines()
            if ln.startswith(("Warning:", "Error:"))]


def _ports(header: str) -> list[str]:
    return [p for p in header.split() if "=" not in p]


def substitute_extracted(netlist_text: str, replacements: dict[str, Path], workdir: Path) -> str:
    """Hierarchy configuration: simulate each cell in ``replacements`` from its
    extracted (PEX) netlist instead of its schematic.

    The extractor orders the subcircuit pins its own way, so the cell is
    replaced by a wrapper with the schematic's pin order that connects the
    extracted subcircuit pin by pin, by name."""

    out = netlist_text
    for cell, pex in replacements.items():
        m = re.compile(r"^\.subckt\s+" + re.escape(cell) + r"\b([^\n]*)\n.*?^\.ends\b[^\n]*\n",
                       re.M | re.S | re.I).search(out)
        if not m:
            raise FlowError(f"{cell} is not a subcircuit of this netlist")
        sch_ports = _ports(m.group(1))
        pex_text = pex.read_text(errors="replace")
        pm = re.search(r"^\.subckt\s+" + re.escape(cell) + r"\b([^\n]*)", pex_text, re.M | re.I)
        if not pm:
            raise FlowError(f"{pex.name} has no subcircuit {cell}")
        pex_ports = _ports(pm.group(1))
        missing = [p for p in sch_ports if p.lower() not in {q.lower() for q in pex_ports}]
        if missing:
            raise FlowError(f"pins {', '.join(missing)} of {cell} have no label in the layout, "
                            "so the extracted netlist cannot be connected")
        renamed = workdir / f"{cell}__pex.spice"
        renamed.write_text(re.sub(r"^(\.subckt\s+)" + re.escape(cell) + r"\b",
                                  lambda mm: mm.group(1) + f"{cell}__pex", pex_text,
                                  flags=re.M | re.I))
        wrapper = (f"* {cell}: extracted view ({pex})\n"
                   f".subckt {cell} {' '.join(sch_ports)}\n"
                   f"Xpex {' '.join(pex_ports)} {cell}__pex\n"
                   f".ends {cell}\n"
                   f".include {renamed}\n")
        out = out[:m.start()] + wrapper + out[m.end():]
    return out


# --- simulation -----------------------------------------------------------------

def _lib_of(ws: Workspace, tb_lib: str, cell: str) -> str:
    """The library of a sub-cell: the testbench's own if it has it, else the first that does."""

    if ws.cell_dir(tb_lib, cell).is_dir():
        return tb_lib
    for lib in ws.libraries():
        if not lib.flat and (lib.path / cell).is_dir():
            return lib.name
    return tb_lib

def simulate(ws: Workspace, lib: str, cell: str, schematic: Path | None = None,
             use_extracted: list[str] | None = None, echo: Echo | None = None,
             setup: str = "") -> FlowResult:
    pdks.use(ws)                 # run with the workspace's PDK
    sch = schematic or ws.view_path(lib, cell, "schematic")
    d = _fresh(ws.sim_dir(lib, cell))
    log = d / "ngspice.log"
    log.unlink(missing_ok=True)
    res = FlowResult("sim", "error", "", str(d), str(log), inputs={"schematic": str(sch)})
    try:
        net = netlist(ws, lib, cell, d, schematic=sch, echo=echo)
    except FlowError as e:
        res.summary = str(e)
        return res.save()
    net.write_text(add_pdk_models(ws, net.read_text(errors="replace")))
    # the testbench's hierarchy configuration (Simulation Environment, tab Views)
    from . import simenv, views
    if setup or simenv.Setup.path(ws, lib, cell).is_file():
        su = simenv.Setup.load(ws, lib, cell, setup)
    else:
        su = simenv.Setup()
    # what the Simulation Environment defines and the testbench does not: its design
    # variables, and its analyses when the testbench has none of its own
    from . import analyses as an
    text = net.read_text(errors="replace")
    new = simenv.add_missing_variables(text, su.variables)
    if su.analyses and not an.sites(new):
        new = an.apply(new, an.sync(su.analyses, new), f"{net.stem}.raw")
    if new != text:
        net.write_text(new)
    bindings = dict(su.bindings())
    for c in use_extracted or []:
        loc = next((k for k in bindings if k.split("/", 1)[1] == c), None) or views.key(_lib_of(ws, lib, c), c)
        bindings[loc] = views.Binding(views.EXTRACTED)
    if any(b.view != views.SCHEMATIC for b in bindings.values()):
        try:
            text = simenv.add_missing_variables(net.read_text(), su.variables)
            net.write_text(views.apply(ws, text, bindings, d, echo))
        except (FlowError, ValueError, OSError) as e:
            res.summary = str(e)
            return res.save()
        res.inputs["views"] = {k: b.view for k, b in bindings.items() if b.view != views.SCHEMATIC}
        res.inputs["extracted"] = {k.split("/", 1)[1]: str(views.pex_netlist(ws, *k.split("/", 1)))
                                   for k, b in bindings.items() if b.view == views.EXTRACTED}
    before = {p: p.stat().st_mtime for p in d.glob("*.raw")}
    # IHP testbenches may .include <cell>.save (created by the IHP menu)
    (d / f"{net.stem}.save").touch(exist_ok=True)
    code = run(["ngspice", "-b", net.name], d, log, echo, timeout=3600)
    text = log.read_text(errors="replace")
    errors = [ln for ln in text.splitlines()
              if re.match(r"^\s*(Error|ERROR)\b", ln) or "simulation interrupted" in ln.lower()]
    raws = [p for p in d.glob("*.raw") if before.get(p) != p.stat().st_mtime]
    res.outputs = {"raw": [str(p) for p in raws], "netlist": str(net),
                   "erc": erc_messages(d / "netlist.log")}
    if code != 0 or errors:
        res.status = "fail"
        res.summary = errors[0].strip() if errors else f"ngspice exit code {code}"
    else:
        res.status = "pass"
        res.summary = "simulation finished" + (f", {len(raws)} .raw file(s)" if raws else "")
    return res.save()


# --- DRC --------------------------------------------------------------------------

def _layout_for(ws: Workspace, lib: str, cell: str) -> Path:
    gds = ws.view_path(lib, cell, "layout")
    if not gds.is_file():
        raise FlowError(f"{lib}/{cell} has no layout ({gds.name})")
    return gds


def lyrdb_counts(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return counts
    for item in root.iter("item"):
        cat = (item.findtext("category") or "?").strip().strip("'")
        counts[cat] = counts.get(cat, 0) + 1
    return counts


def drc(ws: Workspace, lib: str, cell: str, density: bool = False, antenna: bool = False,
        echo: Echo | None = None) -> FlowResult:
    pdks.use(ws)                 # run with the workspace's PDK
    d = ws.run_dir(lib, cell, "drc")
    if d.is_dir():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    log = d / "drc.log"
    res = FlowResult("drc", "error", "", str(d), str(log))
    try:
        gds = _layout_for(ws, lib, cell)
    except FlowError as e:
        res.summary = str(e)
        return res.save()
    res.inputs = {"layout": str(gds)}
    pdk = ws.pdk
    argv = pdk.command("drc", gds=gds, cell=cell, out=d)
    if not density:
        argv += pdk.option("drc_no_density")
    if antenna:
        argv += pdk.option("drc_antenna")
    code = run(argv, d, log, echo, timeout=3600)
    dbs = sorted(d.glob("*.lyrdb"))
    if not dbs:
        res.summary = f"DRC did not produce a report (exit code {code})"
        return res.save()
    counts: dict[str, int] = {}
    for db in dbs:
        for k, v in lyrdb_counts(db).items():
            counts[k] = counts.get(k, 0) + v
    total = sum(counts.values())
    res.outputs = {"reports": [str(p) for p in dbs], "violations": counts}
    if total == 0:
        res.status, res.summary = "pass", "DRC clean: 0 violations"
    else:
        top = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:5])
        res.status, res.summary = "fail", f"{total} DRC violations ({top})"
    return res.save()


# --- LVS --------------------------------------------------------------------------

def lvs(ws: Workspace, lib: str, cell: str, echo: Echo | None = None,
        extra: list[str] | None = None) -> FlowResult:
    pdks.use(ws)                 # run with the workspace's PDK
    d = ws.run_dir(lib, cell, "lvs")
    if d.is_dir():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    log = d / "lvs.log"
    res = FlowResult("lvs", "error", "", str(d), str(log))
    try:
        gds = _layout_for(ws, lib, cell)
        net = netlist(ws, lib, cell, d, lvs=True, echo=echo)
    except FlowError as e:
        res.summary = str(e)
        return res.save()
    cdl = d / f"{cell}.cdl"
    net.rename(cdl)
    if ws.pdk.lvs_devices:
        try:
            cdl.write_text(lvs_rewrite(cdl.read_text(), ws.pdk.lvs_devices))
        except FlowError as e:
            res.summary = str(e)
            return res.save()
    res.inputs = {"layout": str(gds), "schematic_netlist": str(cdl)}
    argv = ws.pdk.command("lvs", gds=gds, cdl=cdl, cell=cell, out=d) + list(extra or [])
    code = run(argv, d, log, echo, timeout=3600)
    text = "\n".join(p.read_text(errors="replace") for p in d.glob("*.log"))
    extracted = d / f"{gds.stem}_extracted.cir"
    if extracted.is_file() and gds.stem != cell:
        extracted.rename(d / f"{cell}_extracted.cir")
    lvsdb = sorted(d.glob("*.lvsdb"))
    res.outputs = {"lvsdb": [str(p) for p in lvsdb],
                   "extracted": str(d / f"{cell}_extracted.cir")}
    if "Netlists match" in text or "PASS (netlists match)" in text:
        res.status, res.summary = "pass", "LVS clean: netlists match"
    elif re.search(r"[Nn]etlists don'?t match|do not match|FAIL", text):
        res.status, res.summary = "fail", "LVS: netlists don't match (open the report in KLayout)"
    else:
        res.summary = f"LVS did not finish (exit code {code}), see the log"
    return res.save()


# --- PEX (Magic) --------------------------------------------------------------------

def pex(ws: Workspace, lib: str, cell: str, cthresh: float = 0.0,
        echo: Echo | None = None) -> FlowResult:
    pdks.use(ws)                 # run with the workspace's PDK
    d = ws.run_dir(lib, cell, "pex")
    if d.is_dir():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    if ws.pdk.pex_from == "lvs":
        return _pex_from_lvs(ws, lib, cell, d, echo)
    log = d / "magic.log"
    res = FlowResult("pex", "error", "", str(d), str(log))
    try:
        gds = _layout_for(ws, lib, cell)
    except FlowError as e:
        res.summary = str(e)
        return res.save()
    out = d / f"{cell}_pex.spice"
    script = d / "pex.tcl"
    script.write_text("\n".join([
        "crashbackups stop",
        "drc off",
        f"gds read {{{gds}}}",
        f"load {cell}",
        "select top cell",
        f"extract path {{{d}}}",
        "extract all",
        "ext2spice lvs",
        f"ext2spice cthresh {cthresh}",
        f"ext2spice -p {{{d}}} -o {{{out}}}",
        "quit -noprompt",
    ]) + "\n")
    code = run(["magic", "-dnull", "-noconsole", "-rcfile", str(ws.pdk.magicrc), str(script)],
               d, log, echo, timeout=3600)
    res.inputs = {"layout": str(gds)}
    if out.is_file():
        text = out.read_text(errors="replace")
        ncap = len(re.findall(r"^C\d+", text, re.M))
        ndev = len(re.findall(r"^[XM]\S*", text, re.M))
        res.status = "pass"
        res.summary = f"extracted {ndev} devices and {ncap} parasitic capacitors"
        res.outputs = {"netlist": str(out)}
    else:
        res.summary = f"Magic did not write a netlist (exit code {code}), see the log"
    return res.save()


LVS_PEX_HEADER = "* FOSSEDAlab: post-layout netlist from LVS (devices and connections, no parasitics)"


def _pex_from_lvs(ws: Workspace, lib: str, cell: str, d: Path, echo: Echo | None) -> FlowResult:
    """PEX for a PDK whose post-layout netlist is LVS's (pdks.Pdk.pex_from): run LVS,
    then keep its extracted netlist where PEX puts its own (views.pex_netlist)."""

    res = FlowResult("pex", "error", "", str(d), "")
    lv = lvs(ws, lib, cell, echo=echo)
    res.log = lv.log
    res.inputs = dict(lv.inputs or {})
    extracted = Path((lv.outputs or {}).get("extracted", ""))
    if lv.status != "pass" or not extracted.is_file():
        res.summary = f"extracted from LVS, which did not pass: {lv.summary}"
        return res.save()
    out = d / f"{cell}_pex.spice"
    text = extracted.read_text(errors="replace")
    out.write_text(f"{LVS_PEX_HEADER}\n{text}")
    ndev = len(re.findall(r"^[A-Za-z]\S*\s", text, re.M))
    res.status = "pass"
    res.summary = f"extracted {ndev} devices (KLayout's LVS netlist: no parasitics)"
    res.outputs = {"netlist": str(out)}
    return res.save()


# --- Verilog-A ------------------------------------------------------------------------

def osdi_path(ws: Workspace, lib: str, cell: str, stem: str | None = None) -> Path:
    """Where the compiled model of a Verilog-A view goes (the run area: works
    for read-only libraries too)."""

    return ws.run_root / "verif" / lib / cell / "va" / f"{stem or cell}.osdi"


def compile_va(ws: Workspace, lib: str, cell: str, echo: Echo | None = None,
               stem: str | None = None) -> FlowResult:
    """Compile the cell's Verilog-A view <cell>.va (or <stem>.va) with OpenVAF."""

    stem = stem or cell
    va = ws.cell_dir(lib, cell) / f"{stem}.va"
    osdi = osdi_path(ws, lib, cell, stem)
    d = osdi.parent
    d.mkdir(parents=True, exist_ok=True)
    log = d / f"openvaf_{stem}.log"
    log.unlink(missing_ok=True)
    res = FlowResult("va", "error", "", str(d), str(log), inputs={"veriloga": str(va)})
    if not va.is_file():
        res.summary = f"{lib}/{cell} has no Verilog-A view {va.name}"
        return res
    osdi.unlink(missing_ok=True)
    code = run(["openvaf", str(va), "-o", str(osdi)], d, log, echo, timeout=600)
    if code == 0 and osdi.is_file():
        res.status, res.summary = "pass", f"{va.name} compiled to {osdi.name}"
        res.outputs = {"osdi": str(osdi)}
    else:
        res.status, res.summary = "fail", f"OpenVAF reported errors in {va.name}, see the log"
    return res


FLOWS = {"sim": simulate, "drc": drc, "lvs": lvs, "pex": pex, "va": compile_va}
