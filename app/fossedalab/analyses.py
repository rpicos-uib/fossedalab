"""Analyses and parametric sweeps, set up from forms (like Cadence ADE) instead
of written as ngspice commands.

Analyses: op, dc, ac, tran and noise, each a small form (start, stop,
points...). When a setup has analyses, FOSSEDAlab writes the testbench's whole
``.control`` block from them:

    .control
    save all
    op
    write tb.raw
    set appendwrite
    ac dec 50 1 1e9
    write tb.raw
    * (the outputs' measurements follow, simenv.add_measurements)
    .endc

and the testbench's own ``.control`` blocks are left out. With no analyses the
testbench's own block is used, as before.

Parametric sweep: any design variable (or the temperature) takes a list of
values; with several variables every combination runs (nested loops). Each
combination is one ngspice job, run in parallel like corners.

    SweepVar("vdd", "lin", start="1.0", stop="1.4", n="5")   -> 1.0 1.1 1.2 1.3 1.4
    SweepVar("ib", "dec", start="1u", stop="100u", n="2")   -> 1u 3.16u 10u 31.6u 100u
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field

# --- numbers as ngspice writes them --------------------------------------------------------

_SUFFIX = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "mil": 25.4e-6, "m": 1e-3, "u": 1e-6, "µ": 1e-6,
           "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}
_NUM_RE = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(meg|mil|[tgkmuµnpfa])?[a-zA-Z]*\s*$",
                     re.I)


def number(s: str) -> float:
    """'1meg' -> 1e6, '10n' -> 1e-8, '2.5' -> 2.5, '5uA' -> 5e-6 (ngspice's rules:
    the letters after the scale factor are ignored). Raises ValueError."""

    m = _NUM_RE.match(str(s))
    if not m:
        raise ValueError(f"'{s}' is not a number (examples: 1.2, 10n, 1meg, 2.5e-6)")
    return float(m.group(1)) * _SUFFIX.get((m.group(2) or "").lower(), 1.0)


def is_number(s: str) -> bool:
    try:
        number(s)
        return True
    except ValueError:
        return False


def eng(v: float) -> str:
    """A short ngspice number: 1e-05 -> 10u, 1000000 -> 1meg, 1.2 -> 1.2."""

    if v == 0 or not math.isfinite(v):
        return f"{v:g}"
    for suf, k in (("meg", 1e6), ("k", 1e3), ("", 1.0), ("m", 1e-3), ("u", 1e-6), ("n", 1e-9),
                   ("p", 1e-12), ("f", 1e-15)):
        if abs(v) >= k * 0.9999999:
            if suf == "" and abs(v) >= 1e3:
                break
            return f"{v / k:.6g}{suf}"
    return f"{v:.6g}"


# --- analyses ------------------------------------------------------------------------------

@dataclass
class Param:
    key: str
    label: str
    default: str = ""
    kind: str = "number"            # number | choice | source | signal | bool | text
    choices: tuple[str, ...] = ()
    optional: bool = False
    hint: str = ""


SWEEP_TYPES = ("dec", "oct", "lin")

SPEC: dict[str, tuple[str, str, list[Param]]] = {
    # kind: (title, what it does, its parameters)
    "op": ("Operating point", "The DC bias point: every node voltage and branch current with the "
           "sources at their DC values. Also gives the transistors' gm, gds, Vth... (plot op1).", []),
    "dc": ("DC sweep", "Steps a source (or the temperature) and finds the DC point at every step: "
           "transfer curves, input range, I-V curves (plot dc1).", [
               Param("src", "Source to sweep", "", "source",
                     hint="a voltage or current source of the testbench (V1, Vin...), or TEMP"),
               Param("start", "Start", "0"), Param("stop", "Stop", "1.2"), Param("step", "Step", "0.01"),
               Param("src2", "Second source (optional)", "", "source", optional=True,
                     hint="nested sweep: one curve of the first source per value of this one"),
               Param("start2", "Start (second)", "", optional=True),
               Param("stop2", "Stop (second)", "", optional=True),
               Param("step2", "Step (second)", "", optional=True)]),
    "ac": ("AC (small signal)", "Linearises the circuit at its operating point and sweeps the "
           "frequency: gain, phase, bandwidth, impedances. The source driving it needs an 'AC 1' (plot ac1).", [
               Param("type", "Sweep", "dec", "choice", SWEEP_TYPES,
                     hint="dec: points per decade; oct: per octave; lin: points in total"),
               Param("points", "Points", "50"), Param("fstart", "Start frequency (Hz)", "1"),
               Param("fstop", "Stop frequency (Hz)", "1G")]),
    "tran": ("Transient", "The circuit in time, large signal: steps, slew rate, settling, "
             "oscillators, switching (plot tran1).", [
                 Param("tstep", "Step (print interval)", "1n",
                       hint="how often results are written; the simulator may take smaller steps"),
                 Param("tstop", "Stop time", "10u"),
                 Param("tstart", "Start saving at", "", optional=True, hint="empty: 0"),
                 Param("tmax", "Largest internal step", "", optional=True,
                       hint="empty: let ngspice choose; set it if fast edges are missed"),
                 Param("uic", "Use initial conditions (skip the DC point)", "", "bool", optional=True)]),
    "noise": ("Noise", "The noise at an output and referred to an input source, over frequency "
              "(plots noise1: spectra, noise2: totals). The input source needs an 'AC 1'.", [
                  Param("out", "Output", "v(out)", "signal", hint="v(node) or v(node, reference)"),
                  Param("src", "Input source", "", "source"),
                  Param("type", "Sweep", "dec", "choice", SWEEP_TYPES),
                  Param("points", "Points", "20"), Param("fstart", "Start frequency (Hz)", "1"),
                  Param("fstop", "Stop frequency (Hz)", "100meg")]),
}
KINDS = list(SPEC)


@dataclass
class Analysis:
    kind: str
    enabled: bool = True
    params: dict[str, str] = field(default_factory=dict)

    @classmethod
    def new(cls, kind: str) -> "Analysis":
        return cls(kind, True, {p.key: p.default for p in SPEC[kind][2] if p.default})

    def get(self, key: str) -> str:
        return str(self.params.get(key, "")).strip()

    def errors(self) -> list[str]:
        if self.kind not in SPEC:
            return [f"unknown analysis '{self.kind}' (use {', '.join(KINDS)})"]
        out = []
        title = SPEC[self.kind][0]
        for p in SPEC[self.kind][2]:
            v = self.get(p.key)
            if not v:
                if not p.optional:
                    out.append(f"{title}: '{p.label}' is empty")
                continue
            if p.kind == "number" and not is_number(v):
                out.append(f"{title}: '{p.label}' = '{v}' is not a number")
            if p.kind == "choice" and v not in p.choices:
                out.append(f"{title}: '{p.label}' must be one of {', '.join(p.choices)}")
        if out:
            return out
        n = lambda k: number(self.get(k))  # noqa: E731
        if self.kind in ("ac", "noise"):
            if n("fstart") <= 0 and self.get("type") != "lin":
                out.append(f"{title}: the start frequency must be above 0 for a {self.get('type')} sweep")
            if n("fstop") <= n("fstart"):
                out.append(f"{title}: the stop frequency must be above the start")
            if n("points") < 1:
                out.append(f"{title}: at least 1 point")
        elif self.kind == "tran":
            if n("tstop") <= 0 or n("tstep") <= 0:
                out.append(f"{title}: step and stop time must be above 0")
            elif n("tstep") > n("tstop"):
                out.append(f"{title}: the step is longer than the simulation")
        elif self.kind == "dc":
            for suf in ("", "2"):
                if suf and not self.get("src2"):
                    continue
                if not all(self.get(k + suf) for k in ("start", "stop", "step")):
                    out.append(f"{title}: the second source needs start, stop and step")
                    continue
                step, span = n("step" + suf), n("stop" + suf) - n("start" + suf)
                if step == 0 or span / step < 0:
                    out.append(f"{title}: the step must go from start towards stop")
                elif span / step > 100000:
                    out.append(f"{title}: more than 100000 steps")
        return out

    def command(self) -> str:
        """The ngspice command: 'ac dec 50 1 1G', 'tran 1n 10u', ..."""

        g = self.get
        if self.kind == "op":
            return "op"
        if self.kind == "dc":
            cmd = f"dc {g('src')} {g('start')} {g('stop')} {g('step')}"
            if g("src2"):
                cmd += f" {g('src2')} {g('start2')} {g('stop2')} {g('step2')}"
            return cmd
        if self.kind == "ac":
            return f"ac {g('type')} {g('points')} {g('fstart')} {g('fstop')}"
        if self.kind == "tran":
            cmd = f"tran {g('tstep')} {g('tstop')}"
            if g("tstart") or g("tmax"):
                cmd += f" {g('tstart') or '0'}"
            if g("tmax"):
                cmd += f" {g('tmax')}"
            if g("uic") in ("1", "true", "True", "yes"):
                cmd += " uic"
            return cmd
        if self.kind == "noise":
            return f"noise {g('out')} {g('src')} {g('type')} {g('points')} {g('fstart')} {g('fstop')}"
        raise ValueError(self.kind)

    def summary(self) -> str:
        g = self.get
        if self.kind == "op":
            return "DC operating point"
        if self.kind == "dc":
            s = f"{g('src')} from {g('start')} to {g('stop')}, step {g('step')}"
            return s + (f"; for each {g('src2')} from {g('start2')} to {g('stop2')}, step {g('step2')}"
                        if g("src2") else "")
        if self.kind == "ac":
            return f"from {g('fstart')} to {g('fstop')} Hz, {g('points')} points" + \
                {"dec": " per decade", "oct": " per octave"}.get(g("type"), "")
        if self.kind == "tran":
            return f"0 to {g('tstop')}, every {g('tstep')}" + (" (from initial conditions)" if
                                                                 g("uic") in ("1", "true", "True") else "")
        if self.kind == "noise":
            return f"at {g('out')} from {g('src')}, from {g('fstart')} to {g('fstop')} Hz"
        return ""

    def to_json(self) -> dict:
        return {"kind": self.kind, "enabled": self.enabled,
                "params": {k: v for k, v in self.params.items() if str(v).strip()}}

    @classmethod
    def from_json(cls, d: dict) -> "Analysis":
        return cls(d.get("kind", "op"), bool(d.get("enabled", True)),
                   {k: str(v) for k, v in d.get("params", {}).items()})


def plots(items: list[Analysis]) -> list[str]:
    """The ngspice plots the enabled analyses make, in order (as calculator.analyses):
    ['op1', 'ac1'], noise makes two (noise1: spectra, noise2: totals)."""

    count: dict[str, int] = {}
    out = []
    for a in items:
        if not a.enabled:
            continue
        for _ in range(2 if a.kind == "noise" else 1):
            count[a.kind] = count.get(a.kind, 0) + 1
            out.append(f"{a.kind}{count[a.kind]}")
    return out


def control_block(items: list[Analysis], raw: str) -> str:
    """The .control block for the enabled analyses, writing every plot to ``raw``."""

    lines = [".control", "* --- analyses set up in the FOSSEDAlab Simulation Environment ---", "save all"]
    first = True
    for a in items:
        if not a.enabled:
            continue
        lines.append(a.command())
        lines.append(f"write {raw}")
        if first:
            lines.append("set appendwrite")
            first = False
    lines.append(".endc")
    return "\n".join(lines) + "\n"


def replace_control(netlist: str, items: list[Analysis], raw: str) -> str:
    """The netlist with its .control blocks replaced by the analyses' one."""

    text = re.sub(r"^\s*\.control\b.*?^\s*\.endc\b[^\n]*\n?",
                  lambda m: "".join("* (testbench control, replaced) " + ln + "\n"
                                    for ln in m.group(0).splitlines()),
                  netlist, flags=re.S | re.M | re.I)
    block = control_block(items, raw)
    m = re.search(r"^\s*\.end\s*$", text, re.M | re.I)
    return (text[:m.start()] + block + text[m.start():]) if m else text + block


_CMD_RE = re.compile(r"^\s*(op|dc|ac|tran|noise)\b(.*)$", re.I)


def parse_command(line: str) -> Analysis | None:
    """'ac dec 50 1 1e9' -> Analysis('ac', ...); None if it is not an analysis
    this helper knows (or has a form it cannot hold)."""

    m = _CMD_RE.match(line.split(";")[0])
    if not m:
        return None
    kind, w = m.group(1).lower(), m.group(2).split()
    if kind == "op":
        return Analysis("op")
    if kind == "dc" and len(w) in (4, 8):
        a = Analysis("dc", True, dict(zip(("src", "start", "stop", "step"), w[:4])))
        if len(w) == 8:
            a.params.update(dict(zip(("src2", "start2", "stop2", "step2"), w[4:])))
        return a
    if kind == "ac" and len(w) == 4 and w[0].lower() in SWEEP_TYPES:
        return Analysis("ac", True, dict(zip(("type", "points", "fstart", "fstop"), [w[0].lower()] + w[1:])))
    if kind == "tran" and len(w) >= 2:
        uic = bool(w) and w[-1].lower() == "uic"
        w = w[:-1] if uic else w
        p = dict(zip(("tstep", "tstop", "tstart", "tmax"), w))
        if uic:
            p["uic"] = "true"
        return Analysis("tran", True, p)
    if kind == "noise":
        # the output may be written with a space: v(out, ref)
        s = m.group(2).strip()
        mo = re.match(r"(v\([^)]*\)|\S+)\s+(.*)$", s, re.I)
        if mo:
            rest = mo.group(2).split()
            if len(rest) >= 5 and rest[1].lower() in SWEEP_TYPES:
                return Analysis("noise", True, dict(zip(("out", "src", "type", "points", "fstart", "fstop"),
                                                        [mo.group(1)] + rest[:5])))
    return None


def from_testbench(text: str) -> tuple[list[Analysis], list[str]]:
    """The analyses written in a testbench's .control blocks (schematic or
    netlist text), and the lines this helper could not take."""

    found, skipped = [], []
    for body in re.findall(r"\.control(.*?)\.endc", text, re.S | re.I):
        for line in body.splitlines():
            line = line.strip()
            if not _CMD_RE.match(line):
                continue
            a = parse_command(line)
            (found.append(a) if a else skipped.append(line))
    return found, skipped


# --- parametric sweeps -------------------------------------------------------------------------

MODES = {
    "list": "List of values",
    "step": "From / To, linear, by step",
    "lin": "From / To, linear, number of points",
    "dec": "From / To, logarithmic, points per decade",
    "log": "From / To, logarithmic, number of points",
}
TEMP = "temp"
MAX_POINTS = 2000


@dataclass
class SweepVar:
    name: str
    mode: str = "list"
    values: str = ""         # list mode: "1.08 1.2 1.32" (spaces or commas)
    start: str = ""
    stop: str = ""
    n: str = ""              # step (mode step) or number of points (lin, dec, log)
    enabled: bool = True

    def points(self) -> list[str]:
        """The values, as ngspice numbers. Raises ValueError saying what is wrong."""

        who = f"sweep of {self.name or '?'}"
        if self.mode == "list":
            vals = [v for v in re.split(r"[\s,;]+", self.values.strip()) if v]
            if not vals:
                raise ValueError(f"{who}: no values")
            for v in vals:
                number(v)
            return vals
        if self.mode not in MODES:
            raise ValueError(f"{who}: unknown mode '{self.mode}'")
        try:
            a, b, k = number(self.start), number(self.stop), number(self.n)
        except ValueError as e:
            raise ValueError(f"{who}: {e}") from None
        if self.mode == "step":
            if k == 0 or (b - a) / k < 0:
                raise ValueError(f"{who}: the step must go from start towards stop")
            m = int(math.floor((b - a) / k + 1e-9)) + 1
            vals = [a + i * k for i in range(min(m, MAX_POINTS + 1))]
        elif self.mode == "lin":
            m = int(round(k))
            if m < 1:
                raise ValueError(f"{who}: at least 1 point")
            vals = [a] if m == 1 else [a + (b - a) * i / (m - 1) for i in range(min(m, MAX_POINTS + 1))]
        else:
            if a <= 0 or b <= 0:
                raise ValueError(f"{who}: a logarithmic sweep needs values above 0")
            if self.mode == "dec":
                if k <= 0:
                    raise ValueError(f"{who}: at least 1 point per decade")
                m = int(math.floor(abs(math.log10(b / a)) * k + 1e-9)) + 1
                ratio = 10 ** (math.copysign(1, b - a) / k)
                vals = [a * ratio ** i for i in range(min(m, MAX_POINTS + 1))]
                if abs(math.log10(vals[-1] / b)) > 1e-6:      # end at the stop value
                    vals.append(b)
            else:
                m = int(round(k))
                if m < 1:
                    raise ValueError(f"{who}: at least 1 point")
                vals = [a] if m == 1 else [a * (b / a) ** (i / (m - 1)) for i in range(min(m, MAX_POINTS + 1))]
        if len(vals) > MAX_POINTS:
            raise ValueError(f"{who}: more than {MAX_POINTS} values")
        return [eng(v) for v in vals]

    def summary(self) -> str:
        if self.mode == "list":
            return self.values.strip()
        unit = {"step": "step", "lin": "points", "dec": "points/decade", "log": "points (log)"}.get(self.mode, "")
        return f"{self.start} to {self.stop}, {self.n} {unit}"

    def to_json(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in ("", None)}

    @classmethod
    def from_json(cls, d: dict) -> "SweepVar":
        return cls(**{k: (bool(v) if k == "enabled" else str(v)) for k, v in d.items()
                      if k in cls.__dataclass_fields__})


@dataclass
class Sweep:
    vars: list[SweepVar] = field(default_factory=list)
    corners: bool = False    # every point at every enabled corner (else: nominal models)

    def active(self) -> list[SweepVar]:
        return [v for v in self.vars if v.enabled and v.name.strip()]

    def points(self) -> list[dict[str, str]]:
        """Every combination, the first variable changing slowest:
        [{'vdd': '1.08', 'temp': '-40'}, {'vdd': '1.08', 'temp': '27'}, ...]."""

        vs = self.active()
        if not vs:
            raise ValueError("no variable to sweep: add one in Parametric sweep")
        names = [v.name.strip() for v in vs]
        if len(set(n.lower() for n in names)) != len(names):
            raise ValueError("a variable is swept twice")
        lists = [v.points() for v in vs]
        total = math.prod(len(x) for x in lists)
        if total > MAX_POINTS:
            raise ValueError(f"{total} combinations: at most {MAX_POINTS}")
        return [dict(zip(names, combo)) for combo in itertools.product(*lists)]

    def to_json(self) -> dict:
        return {"vars": [v.to_json() for v in self.vars], "corners": self.corners}

    @classmethod
    def from_json(cls, d: dict | None) -> "Sweep":
        d = d or {}
        return cls([SweepVar.from_json(v) for v in d.get("vars", [])], bool(d.get("corners", False)))


def point_name(point: dict[str, str], corner: str = "") -> str:
    """A job's name (and folder): 'vdd=1.2,temp=27', 'ss_27,vdd=1.2'."""

    s = ",".join(f"{k}={v}" for k, v in point.items())
    s = re.sub(r"[^\w.=,+-]", "_", s)
    return f"{corner},{s}" if corner else s


def parse_cli(spec: str) -> SweepVar:
    """The command line's --var: 'vdd=1.0,1.2,1.4' (list), 'vdd=1.0:1.4:0.1'
    (by step), 'vdd=lin:1.0:1.4:5', 'ib=dec:1u:100u:5', 'ib=log:1u:100u:7'."""

    if "=" not in spec:
        raise ValueError(f"--var {spec}: use NAME=VALUES (e.g. vdd=1.0:1.4:0.1)")
    name, rhs = (x.strip() for x in spec.split("=", 1))
    parts = rhs.split(":")
    if len(parts) == 1:
        return SweepVar(name, "list", values=rhs.replace(",", " "))
    if len(parts) == 3:
        return SweepVar(name, "step", start=parts[0], stop=parts[1], n=parts[2])
    if len(parts) == 4 and parts[0] in ("lin", "dec", "log", "step"):
        return SweepVar(name, parts[0], start=parts[1], stop=parts[2], n=parts[3])
    raise ValueError(f"--var {spec}: use v1,v2,...  or start:stop:step  or lin|dec|log:start:stop:n")
