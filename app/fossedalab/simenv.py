"""Simulation environment: design variables, outputs with specs, corners and
Monte Carlo for a testbench.

The setup of each testbench is kept next to it, in ``<tb>.simenv.json``, and
edited from the Simulation Environment window (gui/simenv_window.py):

    {
      "variables": {"vdd": "1.2", "vcm": "0.8"},          # design variables
      "outputs": [                                         # what to collect
        {"name": "a0",  "label": "DC gain (dB)", "min": 55, "max": null},
        ...],
      "corners": [                                         # one row per corner
        {"name": "tt_27", "enabled": true, "mos": "mos_tt", "cap": "cap_typ",
         "res": "res_typ", "temp": 27, "vars": {"vdd": "1.2"}},
        ...],
      "montecarlo": {"runs": 200, "variation": "mismatch", "seed": 1, "jobs": 4},
      "views": {"opamp_tut/opamp": {"view": "veriloga",     # which view of each
                "params": {"A0dB": "agauss(A0dB_mean, A0dB_sd, 1)"}}},  # cell (views.py)
      "analyses": [{"kind": "ac", "params": {"type": "dec", "points": "50",   # analyses.py: when
                    "fstart": "1", "fstop": "1G"}}],                        # given, they replace
      "sweep": {"vars": [{"name": "vdd", "mode": "lin", "start": "1.0",       # the testbench's
                          "stop": "1.4", "n": "5"}], "corners": false}      # .control block
    }

A testbench can have several named setups (like saved states): the default one
in ``<tb>.simenv.json`` and others in ``<tb>.<name>.simenv.json``, e.g. the
same testbench with the op-amp's transistors and with its Verilog-A model.

How a run works: the testbench is netlisted once with xschem; then, for every
job (a corner or a Monte Carlo sample) the netlist is copied with
  * the PDK's model sections replaced (IHP: .lib cornerMOSlv.lib mos_tt -> mos_ss, ...),
  * every ``.param <variable>=`` line set to the job's value,
  * the temperature set (.option temp / .param temp),
  * for Monte Carlo, ``.option seed=<n>`` so each run draws new random values,
and ngspice runs it. A parametric sweep (kind "sweep") is one job per
combination of the swept variables' values, at the nominal models or at
every enabled corner. Every ``name = value`` that ngspice prints (``meas`` and
``print``) is collected; the outputs listed in the setup are shown and
checked against their limits.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import analyses as an, cancel, flows, pdks, views
from .workspace import Workspace

Echo = Callable[[str], None]

# The model sections a corner chooses and the Monte Carlo variations come from
# the PDK description (share/pdks/<pdk>.toml). For IHP: families mos, cap, res;
# variations "mismatch" (device-to-device: offset, matching) and "process"
# (wafer-to-wafer: Vth, mobility, Cox...).

def families(pdk: pdks.Pdk | None = None) -> list[pdks.Family]:
    return (pdk or pdks.current()).families


def sections(family: str, pdk: pdks.Pdk | None = None) -> list[str]:
    f = (pdk or pdks.current()).family(family)
    return f.sections if f else []


def variations(pdk: pdks.Pdk | None = None) -> list[str]:
    return (pdk or pdks.current()).variations()


@dataclass
class Output:
    name: str
    label: str = ""
    min: float | None = None
    max: float | None = None
    scale: float = 1.0           # shown value = raw * scale (e.g. 1e-6 for MHz)
    unit: str = ""
    # How to compute it, in ngspice's language, if the testbench does not:
    # a 'meas' statement ("meas ac f1m find vdb(out) at=1e6") or an
    # expression ("vdb(out)[0]", stored with 'let'). Several statements are
    # separated by ';' (the calculator writes them, calculator.py); the last
    # one gives the value. Empty: the testbench itself prints <name>.
    expr: str = ""

    def statements(self) -> list[str]:
        return [x.strip() for x in re.split(r";|\n", self.expr) if x.strip()]

    def control_lines(self) -> list[str]:
        parts = self.statements()
        if not parts:
            return []
        *body, last = parts
        low = last.lower()
        if low.startswith("meas"):
            return body + [last]
        if low.startswith("let "):
            return body + [last, f"print {self.name}"]
        return body + [f"let {self.name} = {last}", f"print {self.name}"]

    def show(self, raw: float | None) -> float | None:
        return None if raw is None else raw * self.scale

    def shown_stats(self, st: dict[str, float]) -> dict[str, float]:
        """Statistics (RunSet.stats) in the shown units: with a negative scale
        the smallest raw value is the largest shown one."""

        if not st:
            return {}
        lo, hi = sorted((st["min"] * self.scale, st["max"] * self.scale))
        return {"n": st["n"], "mean": st["mean"] * self.scale, "std": abs(st["std"] * self.scale),
                "min": lo, "max": hi}

    def passes(self, raw: float | None) -> bool | None:
        if raw is None:
            return None
        v = self.show(raw)
        if self.min is not None and v < self.min:
            return False
        if self.max is not None and v > self.max:
            return False
        return True


@dataclass
class Corner:
    """One row of the corner table. ``sections``: the model section of each of
    the PDK's families (IHP: mos, cap, res); a family not given is typical.
    Saved flat: {"name", "enabled", "mos": ..., "cap": ..., "temp", "vars"}."""

    name: str
    enabled: bool = True
    sections: dict[str, str] = field(default_factory=dict)
    temp: float = 27.0
    vars: dict[str, str] = field(default_factory=dict)

    KEYS = ("name", "enabled", "temp", "vars")

    def section(self, family: "pdks.Family") -> str:
        return self.sections.get(family.name) or family.typical

    @classmethod
    def from_json(cls, d: dict) -> "Corner":
        return cls(str(d.get("name", "corner")), bool(d.get("enabled", True)),
                   {k: str(v) for k, v in d.items() if k not in cls.KEYS and isinstance(v, str)},
                   float(d.get("temp", 27.0)), {k: str(v) for k, v in (d.get("vars") or {}).items()})

    def to_json(self) -> dict:
        return {"name": self.name, "enabled": self.enabled, **self.sections,
                "temp": self.temp, "vars": dict(self.vars)}

    def copy(self, **changes) -> "Corner":
        c = Corner(self.name, self.enabled, dict(self.sections), self.temp, dict(self.vars))
        for k, v in changes.items():
            setattr(c, k, v)
        return c


@dataclass
class MonteCarlo:
    runs: int = 100
    variation: str = "mismatch"
    seed: int = 1
    jobs: int = 4
    # the waveforms (.raw files) of the first keep_runs runs stay, for the
    # waveform viewer; the others are deleted once read (disk: about 0.3 MB a run)
    keep_waves: bool = False
    keep_runs: int = 20


@dataclass
class Setup:
    variables: dict[str, str] = field(default_factory=dict)
    outputs: list[Output] = field(default_factory=list)
    corners: list[Corner] = field(default_factory=list)
    montecarlo: MonteCarlo = field(default_factory=MonteCarlo)
    schematic: str = ""          # which schematic of the cell (default <cell>.sch)
    # A waveform saved from every run and drawn on top of each other
    # (corners: one curve per corner; Monte Carlo: the family of curves),
    # e.g. "vdb(out)" after an ac analysis. Empty: none.
    wave: str = ""
    wave_logx: bool = False
    wave_logy: bool = False      # e.g. a noise spectrum
    # which view of each cell to simulate: {"lib/cell": {"view": ..., "params": {...}}}
    views: dict[str, dict] = field(default_factory=dict)
    # The testbench's own analyses, with the changes made here, and the added ones
    # (analyses.py); empty: as the testbench has them
    analyses: list[an.Analysis] = field(default_factory=list)
    wave_plot: str = ""          # the plot the waveform is taken from (ac1, tran1...); "": the last
    sweep: an.Sweep = field(default_factory=an.Sweep)
    name: str = ""               # "" = the default setup (not saved in the file)

    @staticmethod
    def path(ws: Workspace, lib: str, cell: str, name: str = "") -> Path:
        return ws.cell_dir(lib, cell) / (f"{cell}.{name}.simenv.json" if name else f"{cell}.simenv.json")

    @staticmethod
    def names(ws: Workspace, lib: str, cell: str) -> list[str]:
        """The testbench's setups: "" (the default) and the named ones."""

        d = ws.cell_dir(lib, cell)
        named = sorted(p.name[len(cell) + 1:-len(".simenv.json")] for p in d.glob(f"{cell}.*.simenv.json"))
        return [""] + [n for n in named if n and "." not in n]

    @classmethod
    def load(cls, ws: Workspace, lib: str, cell: str, name: str = "") -> "Setup":
        p = cls.path(ws, lib, cell, name)
        if not p.is_file():
            if name:
                raise flows.FlowError(f"{lib}/{cell} has no setup '{name}'")
            return cls.default(ws, lib, cell)
        d = json.loads(p.read_text())
        return cls(
            variables={k: str(v) for k, v in d.get("variables", {}).items()},
            outputs=[Output(**o) for o in d.get("outputs", [])],
            corners=[Corner.from_json(c) for c in d.get("corners", [])],
            montecarlo=MonteCarlo(**d.get("montecarlo", {})),
            schematic=d.get("schematic", ""),
            wave=d.get("wave", ""),
            wave_logx=bool(d.get("wave_logx", False)),
            wave_logy=bool(d.get("wave_logy", False)),
            views={k: views.Binding.from_json(v).to_json() for k, v in d.get("views", {}).items()},
            analyses=[an.Analysis.from_json(a) for a in d.get("analyses", [])],
            wave_plot=d.get("wave_plot", ""),
            sweep=an.Sweep.from_json(d.get("sweep")),
            name=name,
        )

    def plots(self, schematic_text: str = "") -> list[str]:
        """The ngspice plots a run makes, in order: the testbench's analyses
        with the changes of this setup."""

        return an.plots(an.sync(self.analyses, schematic_text) if schematic_text else self.analyses)

    def schematic_text(self, ws: Workspace, lib: str, cell: str) -> str:
        sch = ws.view_path(lib, cell, "schematic")
        if self.schematic:
            sch = ws.cell_dir(lib, cell) / self.schematic
        return sch.read_text(errors="replace") if sch.is_file() else ""

    def bindings(self) -> dict[str, views.Binding]:
        return {k: views.Binding.from_json(v) for k, v in self.views.items()}

    def set_binding(self, key: str, b: views.Binding) -> None:
        if b.view == views.SCHEMATIC and not b.params:
            self.views.pop(key, None)
        else:
            self.views[key] = b.to_json()

    @classmethod
    def default(cls, ws: Workspace, lib: str, cell: str) -> "Setup":
        s = cls()
        sch = ws.view_path(lib, cell, "schematic")
        if sch.is_file():
            s.variables = scan_variables(sch.read_text(errors="replace"))
        fams = families(ws.pdk)
        if fams:
            first = fams[0]
            s.corners = []
            for sec in first.sections:
                s.corners.append(Corner(f"{first.short(sec)}_27", True,
                                        {f.name: sec if f is first else f.typical for f in fams}, 27))
        return s

    def save(self, ws: Workspace, lib: str, cell: str, name: str | None = None) -> Path:
        if name is not None:
            self.name = views_name(name)
        p = self.path(ws, lib, cell, self.name)
        p.write_text(json.dumps(self.to_json(), indent=2) + "\n")
        return p

    def to_json(self) -> dict:
        """As saved in <cell>[.<name>].simenv.json."""

        d = asdict(self)
        d.pop("name")
        d["corners"] = [c.to_json() for c in self.corners]
        # (as the testbench has them: nothing to keep, they are read from it)
        d["analyses"] = [a.to_json() for a in self.analyses] if an.changed(self.analyses) else []
        d["sweep"] = self.sweep.to_json()
        return d


def views_name(name: str) -> str:
    """A setup's name: letters, digits, _ and - (it goes into a file name)."""

    name = name.strip()
    if name and not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError(f"setup name '{name}': use letters, digits, _ and -")
    return name


# --- netlist editing -------------------------------------------------------------

_PARAM_RE = re.compile(r"^\s*\.param\s+(.*)$", re.I | re.M)


def scan_variables(text: str) -> dict[str, str]:
    """``.param name=value`` lines of a testbench (its design variables).
    Lines whose value calls a random function belong to the models: skipped."""

    out: dict[str, str] = {}
    for m in _PARAM_RE.finditer(text):
        for name, value in re.findall(r"(\w+)\s*=\s*('[^']*'|\{[^}]*\}|\S+)", m.group(1)):
            if name.lower() == "temp" or "gauss" in value:
                continue
            out[name] = value.strip("'{}")
    return out


def set_param(text: str, name: str, value: str) -> str:
    """Set every ``.param name=...`` (alone on its line or among others); add one if missing."""

    pat = re.compile(r"(^\s*\.param\b[^\n]*?\b" + re.escape(name) + r"\s*=\s*)('[^']*'|\{[^}]*\}|[^\s]+)",
                     re.I | re.M)
    new, n = pat.subn(lambda m: m.group(1) + str(value), text)
    if n:
        return new
    return _insert_before_control(text, f".param {name}={value}\n")


def add_missing_variables(text: str, variables: dict[str, str]) -> str:
    """Define the design variables the netlist does not define yet (``.param``)."""

    for name, value in variables.items():
        if not re.search(r"^\s*\.param\b[^\n]*?\b" + re.escape(name) + r"\s*=", text, re.I | re.M):
            text = _insert_before_control(text, f".param {name}={value}\n")
    return text


def _insert_before_control(text: str, lines: str) -> str:
    m = re.search(r"^\s*\.control\b", text, re.M | re.I)
    if m:
        return text[:m.start()] + lines + text[m.start():]
    m = re.search(r"^\s*\.end\s*$", text, re.M | re.I)
    return (text[:m.start()] + lines + text[m.start():]) if m else text + lines


def set_section(text: str, family: str, section: str) -> str:
    """``.lib cornerMOSlv.lib mos_tt`` -> ``... <section>`` (family: one of the PDK's, e.g. mos)."""

    f = pdks.current().family(family)
    if f is None:
        return text

    def repl(m: re.Match) -> str:
        if f.known_only and m.group(2) not in f.sections:
            return m.group(0)          # another family's line in the same file (gf180: res_typical)
        return m.group(1) + section
    return pdks.section_re(f).sub(repl, text)


def add_section(text: str, family: str, section: str) -> str:
    """Monte Carlo sections loaded next to the corner's (gf180: statistical):
    after each of the family's .lib lines, the same line with ``section``."""

    f = pdks.current().family(family)
    if f is None:
        return text

    def repl(m: re.Match) -> str:
        if f.known_only and m.group(2) not in f.sections:
            return m.group(0)
        return m.group(0) + "\n" + m.group(1) + section
    return pdks.section_re(f).sub(repl, text)


def ensure_section(text: str, family: str, section: str) -> str:
    """Like set_section, adding the .lib line when the testbench has none
    (needed for MC of capacitors/resistors in a testbench that only has MOS)."""

    new = set_section(text, family, section)
    if new != text or re.search(section, text):
        return new
    fams = families()
    f = pdks.current().family(family)
    if f is None or f is fams[0] or not f.file or f.known_only:
        return new          # known_only: the file is shared, its line is the other family's
    return _insert_before_control(text, f".lib {f.file} {section}\n")


WAVE_FILE = "fossedalab_wave.txt"
RAW_FILE = "fossedalab.raw"         # a run's waveforms when the testbench writes none


_LET_RE = re.compile(r"^(\s*)let\s+([A-Za-z_]\w*)\s*=", re.I)


def print_lets(text: str) -> str:
    """After each ``let NAME = ...`` of the testbench's .control blocks, print
    NAME when it is a single value, so that it becomes a result (and an output
    "Add all from last run" can take): ngspice prints a meas, but not a let.
    Vectors (``let gain = vdb(out)``) are not printed. Only in the run's copy."""

    out: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        out.append(line)
        low = line.strip().lower()
        if low.startswith(".control"):
            inside = True
        elif low.startswith(".endc"):
            inside = False
        elif inside:
            m = _LET_RE.match(line)
            if m:
                ind, name = m.group(1), m.group(2)
                nl = "" if line.endswith("\n") else "\n"
                out.append(f"{nl}{ind}if length({name}) = 1\n{ind}print {name}\n{ind}end\n")
    return "".join(out)


def testbench_statement(text: str, name: str) -> str:
    """The testbench's own line that computes ``name`` (its last ``let name =``
    or ``meas ... name ...``), as the Outputs tab shows it; "" if none."""

    pat = re.compile(r"^\s*((?:let\s+" + re.escape(name) + r"\s*=|meas\w*\s+\w+\s+" + re.escape(name)
                     + r"\b)[^\n]*)", re.I | re.M)
    found = pat.findall(text)
    return found[-1].strip().rstrip("\\").strip() if found else ""


def add_measurements(text: str, outputs: list[Output], wave: str = "", wave_plot: str = "") -> str:
    """Put the outputs' own measurements (and the waveform to save) at the end
    of the last .control block, after the testbench's analyses. The testbench's
    single-valued lets are printed too (print_lets)."""

    text = print_lets(text)
    lines: list[str] = []
    moved = False                # an output chose its plot (setplot): the next one starts from the testbench's
    for part in [o.control_lines() for o in outputs]:
        chooses = any(ln.lower().startswith("setplot") for ln in part)
        if part and moved and not chooses:
            lines.append(an.BACK_PLOT)
            moved = False
        lines += part
        moved = moved or chooses
    if wave.strip():
        if wave_plot.strip():
            lines.append(f"setplot {wave_plot.strip()}")
        elif moved:
            lines.append(an.BACK_PLOT)
        lines.append(f"wrdata {WAVE_FILE} {wave.strip()}")
    if not lines:
        return text
    if an.BACK_PLOT in lines:
        lines.insert(0, an.KEEP_PLOT)
    ends = list(re.finditer(r"^\s*\.endc\b", text, re.M | re.I))
    block = "* --- added by the FOSSEDAlab Simulation Environment ---\n" + "\n".join(lines) + "\n"
    if not ends:
        return _insert_before_control(text, ".control\n" + block + ".endc\n")
    pos = ends[-1].start()
    return text[:pos] + block + text[pos:]


def writes_raw(text: str) -> bool:
    """Does the netlist's .control block write a .raw file itself?"""
    return bool(re.search(r"^\s*write\b", text, re.M | re.I))


def save_raw(text: str, plots: list[str]) -> str:
    """At the very end of the last .control block, write every plot of the run
    into RAW_FILE, for the waveform viewer (after the measurements: setplot
    changes the current plot)."""

    lines = ["set appendwrite"]
    for p in plots or [""]:
        if p:
            lines.append(f"setplot {p}")
        lines.append(f"write {RAW_FILE}")
    block = "* --- the run's waveforms, for the viewer (FOSSEDAlab) ---\n" + "\n".join(lines) + "\n"
    ends = list(re.finditer(r"^\s*\.endc\b", text, re.M | re.I))
    if not ends:
        return text
    pos = ends[-1].start()
    return text[:pos] + block + text[pos:]


def job_netlist(base: str, corner: Corner, variables: dict[str, str],
                seed: int | None = None, variation: str | None = None,
                outputs: list[Output] | None = None, wave: str = "",
                extra: dict[str, str] | None = None, wave_plot: str = "",
                raw_plots: list[str] | None = None) -> str:
    """``extra``: values given by a project or a sweep point (they win over the corner's).
    ``raw_plots``: the testbench writes no .raw file: save these plots in one (save_raw)."""

    text = add_measurements(base, outputs or [], wave, wave_plot)
    if raw_plots is not None:
        text = save_raw(text, raw_plots)
    vars_ = dict(variables)
    vars_.update(corner.vars)
    vars_.update(extra or {})
    for name, value in vars_.items():
        text = set_param(text, name, value)
    for i, f in enumerate(families()):
        section = corner.section(f)
        extra_sec = ""
        if variation and variation in f.montecarlo:
            # IHP: mos_tt_mismatch / mos_tt_stat, cap_typ_mismatch / cap_typ_stat, res_stat;
            # "+name": load section name too (gf180: + statistical)
            mc = f.montecarlo[variation].format(section=section)
            if mc.startswith("+"):
                extra_sec = mc[1:]
            else:
                section = mc
        if i == 0:
            text = set_section(text, f.name, section)
        elif re.search(f.lib, base, re.I):
            text = ensure_section(text, f.name, section)
        if extra_sec:
            text = add_section(text, f.name, extra_sec)
    text = re.sub(r"^\s*\.param\s+temp\s*=\s*\S+", f".param temp={corner.temp}", text, flags=re.M | re.I)
    extra = f".option temp={corner.temp}\n"
    if seed is not None:
        extra += f".option seed={seed}\n"
    text = _insert_before_control(text, extra)
    # jobs already run in parallel: one thread each
    return re.sub(r"^(\s*\.control\s*\n)", r"\1set num_threads=1\n", text, count=1, flags=re.M | re.I)


# "name = value", and what meas prints after it: "x = 1.2e-06 at= 3e-06", "d = 5e-09 targ= ... trig= ..."
_RESULT_RE = re.compile(r"^\s*([A-Za-z_][\w.]*)\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
                        r"(?:\s+(?:at|from|to|targ|trig)\s*=.*)?\s*$")


def parse_results(log_text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for line in log_text.splitlines():
        m = _RESULT_RE.match(line)
        if m:
            out[m.group(1).lower()] = float(m.group(2))
    return out


# --- running -------------------------------------------------------------------------

@dataclass
class JobResult:
    name: str
    values: dict[str, float]
    ok: bool
    error: str = ""
    seed: int | None = None
    wave: tuple[list[float], list[float]] | None = None


def read_wave(path: Path) -> tuple[list[float], list[float]] | None:
    """x and y columns of an ngspice 'wrdata' file."""

    if not path.is_file():
        return None
    xs, ys = [], []
    for line in path.read_text(errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                xs.append(float(parts[0]))
                ys.append(float(parts[1]))
            except ValueError:
                continue
    return (xs, ys) if xs else None


def _run_job(work: Path, name: str, netlist: str, seed: int | None, keep_raw: bool = True) -> JobResult:
    d = work / name
    d.mkdir(parents=True, exist_ok=True)
    net = d / "netlist.spice"
    net.write_text(netlist)
    tok = cancel.current()              # a job of the MCP server that may be cancelled
    if tok and tok.cancelled:
        return JobResult(name, {}, False, "cancelled", seed)
    p = subprocess.Popen(["ngspice", "-b", net.name], cwd=d, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, stdin=subprocess.DEVNULL, errors="replace", start_new_session=bool(tok))
    if tok:
        tok.add(p)
    try:
        out, err = p.communicate(timeout=1800)
        log = out + err
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return JobResult(name, {}, False, "timeout", seed)
    finally:
        if tok:
            tok.discard(p)
    if tok and tok.cancelled:
        return JobResult(name, {}, False, "cancelled", seed)
    (d / "ngspice.log").write_text(log)
    errors = [ln for ln in log.splitlines() if re.match(r"^\s*(Error|ERROR)\b", ln)]
    vals = parse_results(log)
    res = JobResult(name, vals, not errors and bool(vals), errors[0] if errors else "", seed,
                    read_wave(d / WAVE_FILE))
    if not keep_raw:
        for r in d.glob("*.raw"):
            r.unlink()
    return res


@dataclass
class RunSet:
    kind: str                      # corners | montecarlo | nominal | sweep
    lib: str
    cell: str
    run_dir: str
    outputs: list[Output]
    results: list[JobResult]
    time: float = field(default_factory=time.time)
    variation: str = ""
    # sweep: job -> the swept values ({"vdd": "1.2", "temp": "27"}), and its corner
    points: dict[str, dict[str, str]] = field(default_factory=dict)
    corners: dict[str, str] = field(default_factory=dict)

    def swept(self) -> list[str]:
        """The swept variables, in order."""
        return list(next(iter(self.points.values()), {}))

    def column(self, name: str) -> list[float]:
        return [r.values[name] for r in self.results if r.ok and name in r.values]

    def stats(self, name: str) -> dict[str, float]:
        xs = self.column(name)
        if not xs:
            return {}
        out = {"n": len(xs), "mean": statistics.fmean(xs), "min": min(xs), "max": max(xs)}
        out["std"] = statistics.stdev(xs) if len(xs) > 1 else 0.0
        return out

    def yield_(self) -> float | None:
        checked = [o for o in self.outputs if o.min is not None or o.max is not None]
        if not checked or not self.results:
            return None
        good = sum(1 for r in self.results if r.ok and
                   all(o.passes(r.values.get(o.name)) for o in checked))
        return good / len(self.results)

    def write_csv(self, path: Path) -> Path:
        names = [o.name for o in self.outputs] or sorted({k for r in self.results for k in r.values})
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            swept = self.swept()
            corner = ["corner"] if self.corners else []
            w.writerow(["run", "seed", "ok", *corner, *swept, *names])
            for r in self.results:
                p = self.points.get(r.name, {})
                w.writerow([r.name, r.seed if r.seed is not None else "", int(r.ok),
                            *([self.corners.get(r.name, "")] if corner else []),
                            *[p.get(v, "") for v in swept], *[r.values.get(n, "") for n in names]])
        return path

    def save(self) -> None:
        d = Path(self.run_dir)
        self.write_csv(d / "results.csv")
        summary = {"kind": self.kind, "lib": self.lib, "cell": self.cell, "time": self.time,
                   "variation": self.variation, "runs": len(self.results),
                   "failed_runs": sum(1 for r in self.results if not r.ok),
                   "yield": self.yield_(),
                   "stats": {o.name: self.stats(o.name) for o in self.outputs}}
        (d / "summary.json").write_text(json.dumps(summary, indent=2))
        (d / "results.json").write_text(json.dumps(
            [{"name": r.name, "ok": r.ok, "error": r.error, "seed": r.seed, "values": r.values,
              **({"point": self.points[r.name]} if r.name in self.points else {}),
              **({"corner": self.corners[r.name]} if r.name in self.corners else {})}
             for r in self.results], indent=1))

    @classmethod
    def load(cls, run_dir: Path, outputs: list[Output]) -> "RunSet | None":
        """A run saved earlier (None if there is none)."""

        d = Path(run_dir)
        try:
            summary = json.loads((d / "summary.json").read_text())
            rows = json.loads((d / "results.json").read_text())
        except (OSError, ValueError):
            return None
        results = [JobResult(r["name"], {k: float(v) for k, v in r.get("values", {}).items()},
                             bool(r.get("ok")), r.get("error", ""), r.get("seed"),
                             read_wave(d / r["name"] / WAVE_FILE)) for r in rows]
        return cls(summary.get("kind", ""), summary.get("lib", ""), summary.get("cell", ""), str(d),
                   outputs, results, summary.get("time", 0.0), summary.get("variation", ""),
                   {r["name"]: r["point"] for r in rows if "point" in r},
                   {r["name"]: r["corner"] for r in rows if "corner" in r})


def base_netlist(ws: Workspace, lib: str, cell: str, setup: Setup, out_dir: Path,
                 echo: Echo | None = None) -> str:
    pdks.use(ws)                 # run with the workspace's PDK
    sch = None
    if setup.schematic:
        sch = ws.cell_dir(lib, cell) / setup.schematic
    net = flows.netlist(ws, lib, cell, out_dir, schematic=sch, echo=echo)
    text = flows.add_pdk_models(ws, net.read_text(errors="replace"))   # corners then switch its sections
    net.write_text(text)
    b = setup.bindings()
    if any(x.view != views.SCHEMATIC for x in b.values()):
        # the variables first: the views' parameters may use them
        text = views.apply(ws, add_missing_variables(text, setup.variables), b, out_dir, echo)
        net.write_text(text)
    if setup.analyses:
        items = an.sync(setup.analyses, text)
        bad = [e for a in items if a.enabled and a.edited() for e in a.errors()]
        if bad:
            raise flows.FlowError("; ".join(bad))
        if items and not any(a.enabled for a in items):
            raise flows.FlowError("no analysis is enabled (tab Analyses)")
        text = an.apply(text, items, f"{cell}.raw")
        net.write_text(text)
    # graphs and interactive commands make no sense in batch runs
    # (setplot NAME only selects a plot: it stays; a bare setplot is a menu)
    text = re.sub(r"^\s*(plot\b.*|setplot\s*|gnuplot\b.*|wrdata\s+/dev.*)$", r"* (removed by FOSSEDAlab) \g<0>",
                  text, flags=re.M | re.I)
    return text


def _run_dir(ws: Workspace, lib: str, cell: str, kind: str, name: str = "") -> Path:
    d = ws.sim_dir(lib, cell) / (f"{kind}.{name}" if name else kind)
    if d.is_dir():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


@dataclass
class Plan:
    """The jobs of one run, netlisted and ready for ngspice (see ``prepare``)."""

    kind: str                      # corners | montecarlo | nominal | sweep
    lib: str
    cell: str
    setup: Setup
    jobs: list[tuple[str, str, int | None]]     # (name, netlist, seed)
    skipped: dict[str, str] = field(default_factory=dict)   # job -> why it cannot run
    inputs: dict[str, dict[str, str]] = field(default_factory=dict)  # job -> values given to it
    variation: str = ""
    base: str = ""                 # the testbench's netlist, before the jobs' changes
    points: dict[str, dict[str, str]] = field(default_factory=dict)   # sweep: job -> swept values
    corners: dict[str, str] = field(default_factory=dict)             # sweep: job -> its corner

    def names(self) -> list[str]:
        return [n for n, _, _ in self.jobs]


# What a project gives each job: job name -> {variable: value}, or a string
# saying why the job cannot run (e.g. the step it depends on failed there).
Inputs = Callable[[str], "dict[str, str] | str"]


def job_names(setup: Setup, kind: str) -> list[str]:
    if kind == "corners":
        return [c.name for c in setup.corners if c.enabled]
    if kind == "montecarlo":
        return [f"run{i + 1:04d}" for i in range(setup.montecarlo.runs)]
    if kind == "sweep":
        return [j.name for j in sweep_jobs(setup)]
    return ["nominal"]


@dataclass
class SweepJob:
    name: str
    corner: Corner                 # models and temperature of the job
    values: dict[str, str]         # design variables set by the sweep
    point: dict[str, str]          # every swept value, the temperature included
    corner_name: str = ""          # "" when the sweep runs at the nominal models


def sweep_jobs(setup: Setup) -> list[SweepJob]:
    """The jobs of a parametric sweep. The temperature is swept as ``temp``;
    every other name is a design variable. Raises ValueError if the sweep
    cannot be expanded."""

    pts = setup.sweep.points()
    unknown = [v for v in pts[0] if v.lower() != an.TEMP and v not in setup.variables]
    if unknown:
        raise ValueError(f"not a design variable: {', '.join(unknown)} (add it in Design variables)")
    corners = [c for c in setup.corners if c.enabled] if setup.sweep.corners else [None]
    if not corners:
        raise ValueError("the sweep runs at every corner, but no corner is enabled")
    out = []
    for c in corners:
        base = c or Corner("nominal")
        for p in pts:
            temp = next((v for k, v in p.items() if k.lower() == an.TEMP), None)
            job_c = base.copy(enabled=True, temp=an.number(temp) if temp is not None else base.temp)
            out.append(SweepJob(an.point_name(p, c.name if c else ""), job_c,
                                {k: v for k, v in p.items() if k.lower() != an.TEMP}, dict(p),
                                c.name if c else ""))
    return out


def prepare(ws: Workspace, lib: str, cell: str, setup: Setup, kind: str, netlist_dir: Path,
            echo: Echo | None = None, inputs: Inputs | None = None,
            corner: Corner | None = None) -> Plan:
    """Netlist the testbench (in ``netlist_dir``) and write every job's netlist."""
    pdks.use(ws)                 # run with the workspace's PDK

    if kind not in ("corners", "montecarlo", "nominal", "sweep"):
        raise flows.FlowError(f"unknown analysis '{kind}' (use nominal, corners, montecarlo or sweep)")
    sweep: list[SweepJob] = []
    if kind == "sweep":
        try:
            sweep = sweep_jobs(setup)
        except ValueError as e:
            raise flows.FlowError(str(e)) from None
    base = base_netlist(ws, lib, cell, setup, netlist_dir, echo)
    plan = Plan(kind, lib, cell, setup, [], base=base)
    mc = setup.montecarlo
    fixed: dict[str, dict[str, str]] = {}
    if kind == "sweep":
        todo = [(j.name, j.corner, None) for j in sweep]
        fixed = {j.name: j.values for j in sweep}
        plan.points = {j.name: j.point for j in sweep}
        plan.corners = {j.name: j.corner_name for j in sweep if j.corner_name}
    elif kind == "corners":
        todo = [(c.name, c, None) for c in setup.corners if c.enabled]
        if not todo:
            raise flows.FlowError("no corner is enabled")
    elif kind == "montecarlo":
        if not variations():
            raise flows.FlowError(f"{pdks.current().title}: Monte Carlo is not set up for this PDK "
                                  "(its description has no Monte Carlo sections)")
        if mc.variation not in variations():
            raise flows.FlowError(f"unknown variation '{mc.variation}' (use {', '.join(variations())})")
        plan.variation = mc.variation
        todo = [(f"run{i + 1:04d}", corner or Corner("nominal"), mc.seed + i) for i in range(mc.runs)]
    else:
        todo = [("nominal", Corner("nominal"), None)]
    raw_plots = None if writes_raw(base) else an.plots(an.sync(setup.analyses, base))
    for name, c, seed in todo:
        extra: dict[str, str] = dict(fixed.get(name, {}))
        if inputs:
            got = inputs(name)
            if isinstance(got, str):
                plan.skipped[name] = got
                plan.jobs.append((name, "", seed))
                continue
            extra.update(got)
            plan.inputs[name] = dict(got)
        plan.jobs.append((name, job_netlist(base, c, setup.variables, seed=seed,
                                             variation=plan.variation or None, outputs=setup.outputs,
                                             wave=setup.wave, extra=extra, wave_plot=setup.wave_plot,
                                             raw_plots=raw_plots), seed))
    return plan


def execute(plan: Plan, run_dir: Path, echo: Echo | None = None,
            progress: Callable[[int, int], None] | None = None, jobs: int | None = None) -> RunSet:
    """Run a prepared plan's jobs with ngspice; results, charts and summary in ``run_dir``."""

    echo = echo or (lambda s: print(s, flush=True))
    setup = plan.setup
    todo = [j for j in plan.jobs if j[0] not in plan.skipped]
    what = {"corners": f"{len(plan.jobs)} corners",
            "montecarlo": f"{len(plan.jobs)} Monte Carlo samples ({plan.variation})"
                          + (f", seeds {plan.jobs[0][2]}..{plan.jobs[-1][2]}" if plan.jobs else ""),
            "nominal": "the nominal run",
            "sweep": f"{len(plan.jobs)} sweep points" + (f" at {len(set(plan.corners.values()))} corners"
                                                         if plan.corners else "")}[plan.kind]
    echo(f"running {what}" + (f" ({len(plan.skipped)} without inputs)" if plan.skipped else ""))
    keep: set[str] | None = None            # None: every run keeps its waveforms
    if plan.kind == "montecarlo":
        mc = setup.montecarlo
        keep = {n for n, _, _ in plan.jobs[:max(0, int(mc.keep_runs))]} if mc.keep_waves else set()
    done = _parallel(run_dir, todo, 1 if plan.kind == "nominal" else (jobs or setup.montecarlo.jobs),
                     echo, progress, keep)
    by_name = {r.name: r for r in done}
    results = [by_name.get(n) or JobResult(n, {}, False, plan.skipped.get(n, "not run"), s)
               for n, _, s in plan.jobs]
    rs = RunSet(plan.kind, plan.lib, plan.cell, str(run_dir), setup.outputs, results,
                variation=plan.variation, points=plan.points, corners=plan.corners)
    rs.save()
    for o in setup.outputs:
        if plan.kind == "corners":
            bar_chart(rs, o, run_dir / f"bars_{o.name}.png")
        elif plan.kind == "sweep":
            sweep_chart(rs, o, run_dir / f"sweep_{o.name}.png")
        elif plan.kind == "montecarlo":
            histogram(rs, o, run_dir / f"hist_{o.name}.png")
    if setup.wave:
        wave_plot(rs, setup, run_dir / "waves.png")
    return rs


def run_corners(ws: Workspace, lib: str, cell: str, setup: Setup | None = None,
                echo: Echo | None = None, progress: Callable[[int, int], None] | None = None,
                jobs: int | None = None) -> RunSet:
    setup = setup or Setup.load(ws, lib, cell)
    d = _run_dir(ws, lib, cell, "corners", setup.name)
    return execute(prepare(ws, lib, cell, setup, "corners", d, echo), d, echo, progress, jobs)


def run_montecarlo(ws: Workspace, lib: str, cell: str, setup: Setup | None = None,
                   echo: Echo | None = None, progress: Callable[[int, int], None] | None = None,
                   corner: Corner | None = None) -> RunSet:
    setup = setup or Setup.load(ws, lib, cell)
    d = _run_dir(ws, lib, cell, "montecarlo", setup.name)
    return execute(prepare(ws, lib, cell, setup, "montecarlo", d, echo, corner=corner), d, echo, progress)


def run_sweep(ws: Workspace, lib: str, cell: str, setup: Setup | None = None,
              echo: Echo | None = None, progress: Callable[[int, int], None] | None = None,
              jobs: int | None = None) -> RunSet:
    setup = setup or Setup.load(ws, lib, cell)
    d = _run_dir(ws, lib, cell, "sweep", setup.name)
    return execute(prepare(ws, lib, cell, setup, "sweep", d, echo), d, echo, progress, jobs)


def run_nominal(ws: Workspace, lib: str, cell: str, setup: Setup | None = None,
                echo: Echo | None = None) -> RunSet:
    setup = setup or Setup.load(ws, lib, cell)
    d = _run_dir(ws, lib, cell, "nominal", setup.name)
    return execute(prepare(ws, lib, cell, setup, "nominal", d, echo), d, echo or (lambda s: None))


def _parallel(work: Path, jobs: list[tuple[str, str, int | None]], n: int, echo: Echo,
              progress: Callable[[int, int], None] | None, keep: set[str] | None = None) -> list[JobResult]:
    """``keep``: the runs whose .raw files stay (None: all)."""
    n = max(1, min(int(n or 1), os.cpu_count() or 1, len(jobs)))
    done = 0
    results: dict[str, JobResult] = {}
    with ThreadPoolExecutor(max_workers=n) as ex:
        futs = {ex.submit(_run_job, work, name, net, seed, keep is None or name in keep): name
                for name, net, seed in jobs}
        for fut in futs:
            r = fut.result()
            results[r.name] = r
            done += 1
            echo(f"  {r.name}: {'ok' if r.ok else 'FAILED ' + r.error}")
            if progress:
                progress(done, len(jobs))
    return [results[name] for name, _, _ in jobs]


def histogram(rs: RunSet, out: Output, path: Path, bins: int = 25) -> Path | None:
    xs = [out.show(x) for x in rs.column(out.name)]
    if len(xs) < 2:
        return None
    plt = _plt()
    st = rs.stats(out.name)
    mean, std = st["mean"] * out.scale, abs(st["std"] * out.scale)
    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=110)
    lo, hi = min(xs), max(xs)
    span = max(hi - lo, abs(mean) * 1e-3, 1e-12)
    x1, x2 = lo - 0.15 * span, hi + 0.15 * span
    off_scale = []
    for lim in (out.min, out.max):
        if lim is None:
            continue
        if x1 - 2 * span <= lim <= x2 + 2 * span:   # near the data: draw it
            x1, x2 = min(x1, lim - 0.05 * span), max(x2, lim + 0.05 * span)
            ax.axvline(lim, color="#b3261e", linestyle="--", linewidth=1.2)
        else:
            off_scale.append(f"{lim:g}")
    ax.hist(xs, bins=bins, range=(lo - 0.02 * span, hi + 0.02 * span), color="#3a6ea5", edgecolor="white")
    ax.set_xlim(x1, x2)
    ax.axvline(mean, color="#1b1b1b", linewidth=1)
    label = out.label or out.name
    ax.set_xlabel(f"{label}" + (f" ({out.unit})" if out.unit else ""))
    ax.set_ylabel("runs")
    note = f"   [spec {', '.join(off_scale)}: off scale]" if off_scale else ""
    ax.set_title(f"{label}: mean {mean:.4g}, σ {std:.3g}  (N={len(xs)}){note}", fontsize=9)
    ax.grid(axis="y", alpha=.3)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def bar_chart(rs: RunSet, out: Output, path: Path) -> Path | None:
    """One bar per corner, with the specification limits."""

    names = [r.name for r in rs.results if r.ok and out.name in r.values]
    vals = [out.show(r.values[out.name]) for r in rs.results if r.ok and out.name in r.values]
    if not vals:
        return None
    plt = _plt()
    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=110)
    colors = ["#b3261e" if out.passes(r.values[out.name]) is False else "#3a6ea5"
              for r in rs.results if r.ok and out.name in r.values]
    ax.bar(range(len(vals)), vals, color=colors)
    ax.set_xticks(range(len(vals)), names, rotation=60, ha="right", fontsize=8)
    for lim in (out.min, out.max):
        if lim is not None:
            ax.axhline(lim, color="#b3261e", linestyle="--", linewidth=1.2)
    lo, hi = min(vals + [v for v in (out.min, out.max) if v is not None]), \
        max(vals + [v for v in (out.min, out.max) if v is not None])
    pad = (hi - lo) * 0.15 or abs(hi) * 0.1 or 1
    ax.set_ylim(lo - pad, hi + pad)
    label = out.label or out.name
    ax.set_title(f"{label} per corner" + (f" ({out.unit})" if out.unit else ""), fontsize=10)
    ax.grid(axis="y", alpha=.3)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def sweep_chart(rs: RunSet, out: Output, path: Path) -> Path | None:
    """The output against the first swept variable: one curve for every value of
    the others (and every corner), with the specification limits."""

    swept = rs.swept()
    if not swept:
        return None
    x_var, others = swept[0], swept[1:]
    curves: dict[str, list[tuple[float, float, bool]]] = {}
    for r in rs.results:
        p = rs.points.get(r.name)
        if not p or not r.ok or out.name not in r.values:
            continue
        key = ", ".join(([rs.corners[r.name]] if r.name in rs.corners else []) + [f"{k}={p[k]}" for k in others])
        curves.setdefault(key, []).append((an.number(p[x_var]), out.show(r.values[out.name]),
                                           out.passes(r.values[out.name]) is False))
    if not curves:
        return None
    plt = _plt()
    fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=110)
    xs_all = [x for pts in curves.values() for x, _, _ in pts]
    many = len(curves) > 10
    for key, pts in curves.items():
        pts.sort()
        xs, ys = [x for x, _, _ in pts], [y for _, y, _ in pts]
        ax.plot(xs, ys, marker="o" if len(xs) < 30 else None, markersize=3,
                linewidth=0.8 if many else 1.4, label=None if many or not key else key)
        bad = [(x, y) for x, y, f in pts if f]
        if bad:
            ax.plot([x for x, _ in bad], [y for _, y in bad], "x", color="#b3261e", markersize=7)
    for lim in (out.min, out.max):
        if lim is not None:
            ax.axhline(lim, color="#b3261e", linestyle="--", linewidth=1.2)
    if min(xs_all) > 0 and max(xs_all) / min(xs_all) > 50:
        ax.set_xscale("log")
    if x_var.lower() != an.TEMP:
        from matplotlib.ticker import EngFormatter
        ax.xaxis.set_major_formatter(EngFormatter())
    label = out.label or out.name
    ax.set_xlabel(x_var)
    ax.set_ylabel(label + (f" ({out.unit})" if out.unit else ""))
    ax.set_title(f"{label} against {x_var}" + (f", for each {', '.join(others)}" if others else ""), fontsize=10)
    ax.grid(alpha=.3)
    if not many and len(curves) > 1:
        ax.legend(fontsize=7, ncol=2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def wave_plot(rs: RunSet, setup: Setup, path: Path) -> Path | None:
    """The saved waveform of every run, on top of each other."""

    runs = [r for r in rs.results if r.wave]
    if not runs:
        return None
    plt = _plt()
    fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=110)
    many = len(runs) > 12
    for r in runs:
        xs, ys = r.wave
        ax.plot(xs, ys, linewidth=0.6 if many else 1.2, alpha=0.35 if many else 1.0,
                color="#3a6ea5" if many else None, label=None if many else r.name)
    if setup.wave_logy and all(y > 0 for r in runs for y in r.wave[1]):
        ax.set_yscale("log")
    if setup.wave_logx:
        ax.set_xscale("log")
    ax.set_title(f"{setup.wave}: {len(runs)} runs", fontsize=10)
    ax.grid(alpha=.3)
    if not many:
        ax.legend(fontsize=7, ncol=3)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


def fmt(v: float | None) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return f"{v:.4g}"
