"""The calculator: ngspice measurements from plain choices.

Instead of writing ``meas`` statements, pick what to measure ("unity-gain
frequency", "slew rate", "settling time"...), the signal (from the
testbench's own nets and sources) and a few numbers; the calculator writes
the ngspice code, which becomes an output of the Simulation Environment
(simenv.Output.expr, statements separated by ';').

    m = MEASURES["ugf"]
    code = m.code("ugf", {"sig": "v(out)"}, plots=["op1", "ac1"])
    # -> ['setplot ac1', 'let ugf_g = db(v(out))', 'meas ac ugf when ugf_g=0']

Every measurement keeps its helper vectors under its own name (ugf_g, ...),
so outputs never step on each other or on the testbench.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import analyses as an

RESULTS = "results"            # the group of measurements made from earlier results

ANALYSES = {"op": "Operating point", "dc": "DC sweep", "ac": "AC (frequency)",
            "tran": "Transient (time)", "noise": "Noise", RESULTS: "Earlier results"}


@dataclass
class Param:
    key: str
    label: str
    kind: str = "number"          # number | signal | source | choice | text
    default: str = ""
    choices: tuple[str, ...] = ()
    hint: str = ""


@dataclass
class Measure:
    key: str
    analysis: str
    title: str
    help: str
    params: list[Param]
    build: Callable[[str, dict], list[str]]     # (name, values) -> statements
    label: str = ""
    unit: str = ""
    scale: float = 1.0

    def code(self, name: str, values: dict[str, str], plots: list[str] | None = None) -> list[str]:
        """The statements for output ``name``; ``plots``: the testbench's plots
        in order (see analyses()), to select the right one first."""

        v = {p.key: (values.get(p.key) or p.default).strip() for p in self.params}
        out = []
        plot = plot_name(self.analysis, plots or [])
        if plot:
            out.append(f"setplot {plot}")
        return out + self.build(name, v)


def plot_name(analysis: str, plots: list[str]) -> str:
    """The ngspice plot of the last ``analysis`` of the testbench: 'ac1', 'tran1',
    'noise1' (the spectra; noise2 holds the totals)..."""

    found = [p for p in plots if re.fullmatch(analysis + r"\d+", p)]
    if analysis == "noise":
        found = [p for p in found if int(p[5:]) % 2 == 1]
    return found[-1] if found else ""


# --- the catalogue -------------------------------------------------------------------------

SIG = Param("sig", "Signal", "signal", "v(out)", hint="a node voltage v(net), a current i(source), "
            "or any expression of them, e.g. v(out)-v(inp)")


def _num(key, label, default, hint=""):
    return Param(key, label, "number", default, hint=hint)


def _ac_vectors(n, sig):
    return [f"let {n}_g = db({sig})", f"let {n}_p = 180/PI*cph({sig})"]


MEASURES_LIST: list[Measure] = [
    # --- AC
    Measure("gain_at", "ac", "Gain at a frequency",
            "The gain in dB at one frequency. At a low frequency (e.g. 10 Hz) this is the DC gain.",
            [SIG, _num("f", "Frequency (Hz)", "10")],
            lambda n, v: [f"let {n}_g = db({v['sig']})", f"meas ac {n} find {n}_g at={v['f']}"],
            "Gain", "dB"),
    Measure("ugf", "ac", "Unity-gain frequency",
            "Where the gain falls to 0 dB (1 V/V). For a one-pole op-amp it is also the gain-bandwidth product.",
            [SIG],
            lambda n, v: [f"let {n}_g = db({v['sig']})", f"meas ac {n} when {n}_g=0"],
            "Unity-gain frequency", "MHz", 1e-6),
    Measure("bw3db", "ac", "−3 dB bandwidth",
            "The frequency where the gain has fallen 3 dB below its value at a low reference frequency.",
            [SIG, _num("f0", "Reference (low) frequency (Hz)", "10")],
            lambda n, v: [f"let {n}_g = db({v['sig']})", f"meas ac {n}_ref find {n}_g at={v['f0']}",
                          f"let {n}_lvl = {n}_ref - 3", f"meas ac {n} when {n}_g=$&{n}_lvl fall=1"],
            "-3 dB bandwidth", "kHz", 1e-3),
    Measure("f_at_gain", "ac", "Frequency where the gain is …",
            "The first frequency where the gain crosses a level, in dB.",
            [SIG, _num("level", "Gain level (dB)", "20")],
            lambda n, v: [f"let {n}_g = db({v['sig']})", f"meas ac {n} when {n}_g={v['level']}"],
            "Frequency", "MHz", 1e-6),
    Measure("phase_at", "ac", "Phase at a frequency",
            "The phase in degrees at one frequency (unwrapped: it can go below −180°).",
            [SIG, _num("f", "Frequency (Hz)", "1e6")],
            lambda n, v: [f"let {n}_p = 180/PI*cph({v['sig']})", f"meas ac {n} find {n}_p at={v['f']}"],
            "Phase", "deg"),
    Measure("pm", "ac", "Phase margin",
            "180° minus the phase lost between a low frequency and the unity-gain frequency. Works for "
            "inverting and non-inverting gains alike. Use it on the open-loop gain.",
            [SIG, _num("f0", "Low frequency (Hz)", "10")],
            lambda n, v: _ac_vectors(n, v["sig"]) + [
                f"meas ac {n}_p0 find {n}_p at={v['f0']}", f"meas ac {n}_pu find {n}_p when {n}_g=0",
                f"180 - ({n}_p0 - {n}_pu)"],
            "Phase margin", "deg"),
    Measure("gm", "ac", "Gain margin",
            "How far below 0 dB the gain is where the phase has turned 180° from its low-frequency value. "
            "Use it on the open-loop gain.",
            [SIG, _num("f0", "Low frequency (Hz)", "10")],
            lambda n, v: _ac_vectors(n, v["sig"]) + [
                f"meas ac {n}_p0 find {n}_p at={v['f0']}", f"let {n}_p180 = {n}_p0 - 180",
                f"meas ac {n}_gx find {n}_g when {n}_p=$&{n}_p180", f"-{n}_gx"],
            "Gain margin", "dB"),
    Measure("peak", "ac", "Peak gain",
            "The largest gain in dB over the whole sweep (peaking of a closed loop, resonance).",
            [SIG],
            lambda n, v: [f"let {n}_g = db({v['sig']})", f"meas ac {n} max {n}_g"],
            "Peak gain", "dB"),
    # --- transient
    Measure("value_at", "tran", "Value at a time",
            "The signal at one instant.",
            [SIG, _num("t", "Time (s)", "1u")],
            lambda n, v: [f"meas tran {n} find {v['sig']} at={v['t']}"],
            "Value", "V"),
    Measure("stat", "tran", "Maximum, minimum, average, RMS … in a time window",
            "A statistic of the signal between two instants (empty: the whole simulation).",
            [SIG, Param("what", "What", "choice", "max", ("max", "min", "pp", "avg", "rms", "integ")),
             _num("t1", "From (s, empty: start)", ""), _num("t2", "To (s, empty: end)", "")],
            lambda n, v: [f"meas tran {n} {v['what']} {v['sig']}"
                          + (f" from={v['t1']}" if v["t1"] else "") + (f" to={v['t2']}" if v["t2"] else "")],
            "Value", "V"),
    Measure("edge_time", "tran", "Rise or fall time",
            "Time between two levels of an edge, e.g. 10 % and 90 % of the step. The step's levels are taken "
            "from the signal's minimum and maximum over the window.",
            [SIG, Param("edge", "Edge", "choice", "rise", ("rise", "fall")),
             Param("pct", "Between", "choice", "10-90", ("10-90", "20-80")), _num("k", "Which edge (1 = first)", "1"),
             _num("t1", "From (s, empty: start)", ""), _num("t2", "To (s, empty: end)", "")],
            lambda n, v: _edge(n, v, slope=False), "Rise time", "ns", 1e9),
    Measure("slew", "tran", "Slew rate",
            "The voltage change between two levels of an edge divided by the time it takes "
            "(e.g. 20 % to 80 % of the step), in V/s.",
            [SIG, Param("edge", "Edge", "choice", "rise", ("rise", "fall")),
             Param("pct", "Between", "choice", "20-80", ("10-90", "20-80")), _num("k", "Which edge (1 = first)", "1"),
             _num("t1", "From (s, empty: start)", ""), _num("t2", "To (s, empty: end)", "")],
            lambda n, v: _edge(n, v, slope=True), "Slew rate", "V/us", 1e-6),
    Measure("delay", "tran", "Delay between two signals",
            "From the moment the first signal crosses its level to the moment the second crosses its level.",
            [Param("sig", "First signal (trigger)", "signal", "v(inp)"), _num("l1", "its level (V)", "0.85"),
             Param("e1", "its edge", "choice", "rise", ("rise", "fall", "cross")),
             Param("sig2", "Second signal (target)", "signal", "v(out)"), _num("l2", "its level (V)", "0.85"),
             Param("e2", "its edge", "choice", "rise", ("rise", "fall", "cross"))],
            lambda n, v: [f"meas tran {n} trig {v['sig']} val={v['l1']} {v['e1']}=1 "
                          f"targ {v['sig2']} val={v['l2']} {v['e2']}=1"],
            "Delay", "ns", 1e9),
    Measure("overshoot", "tran", "Overshoot (%)",
            "How far the signal goes past its final value after a step, in % of the step.",
            [SIG, _num("t1", "Step at (s)", "1u"), _num("t2", "Final value at (s)", "1.9u")],
            lambda n, v: [f"meas tran {n}_ini find {v['sig']} at={v['t1']}",
                          f"meas tran {n}_fin find {v['sig']} at={v['t2']}",
                          f"meas tran {n}_max max {v['sig']} from={v['t1']} to={v['t2']}",
                          f"meas tran {n}_min min {v['sig']} from={v['t1']} to={v['t2']}",
                          f"let {n}_up = {n}_fin > {n}_ini",      # 1 for a rising step, 0 for a falling one
                          f"{n}_up*100*({n}_max - {n}_fin)/({n}_fin - {n}_ini) + "
                          f"(1 - {n}_up)*100*({n}_fin - {n}_min)/({n}_ini - {n}_fin)"],
            "Overshoot", "%"),
    Measure("settling", "tran", "Settling time",
            "From the step until the signal stays within ± a band around its final value.",
            [SIG, _num("t1", "Step at (s)", "1u"), _num("t2", "Final value at (s)", "1.95u"),
             _num("band", "Band (± V)", "1m")],
            lambda n, v: [f"meas tran {n}_fin find {v['sig']} at={v['t2']}",
                          f"let {n}_err = abs({v['sig']} - {n}_fin)",
                          f"meas tran {n}_t when {n}_err={v['band']} cross=last from={v['t1']} to={v['t2']}",
                          f"{n}_t - {v['t1']}"],
            "Settling time", "ns", 1e9),
    Measure("freq", "tran", "Frequency of an oscillation",
            "From the time between two rising crossings of a level (skip the first ones, while it starts).",
            [SIG, _num("level", "Level (V)", "0.6"), _num("k", "From crossing number", "3")],
            lambda n, v: [f"meas tran {n}_t1 when {v['sig']}={v['level']} rise={v['k']}",
                          f"meas tran {n}_t2 when {v['sig']}={v['level']} rise={int(float(v['k'] or 3)) + 1}",
                          f"1/({n}_t2 - {n}_t1)"],
            "Frequency", "MHz", 1e-6),
    # --- DC sweep
    Measure("dc_at", "dc", "Value at a sweep point",
            "The signal at one value of the swept source.",
            [SIG, _num("x", "Sweep value", "0.6")],
            lambda n, v: [f"meas dc {n} find {v['sig']} at={v['x']}"], "Value", "V"),
    Measure("dc_cross", "dc", "Where the signal crosses a level",
            "The value of the swept source where the signal first crosses a level (e.g. a switching threshold).",
            [SIG, _num("level", "Level (V)", "0.6")],
            lambda n, v: [f"meas dc {n} when {v['sig']}={v['level']} cross=1"], "Threshold", "V"),
    Measure("dc_slope", "dc", "Largest slope (small-signal gain)",
            "The largest derivative of the signal with respect to the swept source, as a magnitude: "
            "the gain of a transfer characteristic.",
            [SIG],
            lambda n, v: [f"let {n}_d = abs(deriv({v['sig']}))", f"meas dc {n} max {n}_d"], "Gain", "V/V"),
    Measure("dc_stat", "dc", "Maximum or minimum",
            "The largest or smallest value of the signal over the sweep.",
            [SIG, Param("what", "What", "choice", "max", ("max", "min", "pp"))],
            lambda n, v: [f"meas dc {n} {v['what']} {v['sig']}"], "Value", "V"),
    # --- operating point
    Measure("op_value", "op", "Voltage or current",
            "A node voltage, a current, or any expression of them at the operating point, "
            "e.g. v(out)-v(inp).",
            [SIG], lambda n, v: [v["sig"]], "Value", "V"),
    Measure("op_power", "op", "Power delivered by a supply",
            "−V·I of a voltage source: the power it gives the circuit.",
            [Param("node", "Supply node", "signal", "v(vdd)"), Param("src", "Its voltage source", "source", "i(vvdd)")],
            lambda n, v: [f"-{v['node']} * {v['src']}"], "Power", "uW", 1e6),
    # --- noise
    Measure("noise_in", "noise", "Input-referred noise at a frequency",
            "The noise density referred to the input source of the noise analysis, in V/√Hz, at the first "
            "point of the sweep at or above the frequency.",
            [_num("f", "Frequency (Hz)", "1e3")],
            lambda n, v: _noise(n, v, "inoise_spectrum"), "Input noise", "nV/√Hz", 1e9),
    Measure("noise_out", "noise", "Output noise at a frequency",
            "The noise density at the output of the noise analysis, in V/√Hz.",
            [_num("f", "Frequency (Hz)", "1e3")],
            lambda n, v: _noise(n, v, "onoise_spectrum"), "Output noise", "uV/√Hz", 1e6),
]


def _edge(n: str, v: dict, slope: bool) -> list[str]:
    lo, hi = (0.1, 0.9) if v["pct"] == "10-90" else (0.2, 0.8)
    win = (f" from={v['t1']}" if v["t1"] else "") + (f" to={v['t2']}" if v["t2"] else "")
    first, second = (lo, hi) if v["edge"] == "rise" else (hi, lo)
    k = v["k"] or "1"
    out = [f"meas tran {n}_lo min {v['sig']}{win}", f"meas tran {n}_hi max {v['sig']}{win}",
           f"let {n}_l1 = {n}_lo + {first}*({n}_hi - {n}_lo)", f"let {n}_l2 = {n}_lo + {second}*({n}_hi - {n}_lo)",
           f"meas tran {n}_t1 when {v['sig']}=$&{n}_l1 {v['edge']}={k}{win}",
           f"meas tran {n}_t2 when {v['sig']}=$&{n}_l2 {v['edge']}={k}{win}"]
    if slope:
        return out + [f"abs({n}_l2 - {n}_l1)/({n}_t2 - {n}_t1)"]
    return out + [f"{n}_t2 - {n}_t1"]


def _noise(n: str, v: dict, vec: str) -> list[str]:
    return [f"let {n}_k = 0",
            f"while ({n}_k < length(frequency) - 1) & (frequency[{n}_k] < {v['f']} * 0.9999)",
            f"let {n}_k = {n}_k + 1",
            "end",
            f"{vec}[{n}_k]"]


MEASURES_LIST.append(
    Measure("combine", RESULTS, "Combine results",
            "A formula of results computed before this one: the outputs above it in the Outputs tab, and "
            "what the testbench itself measures. For example i11 / i12 (a ratio), a0 - 6 or ugf / 1e6. "
            "Use + - * / ^, parentheses and ngspice's functions (abs, sqrt, log10, db...).",
            [Param("expr", "Formula", "formula", "", hint=(
                "Pick a result to add its name. A result of another analysis is written with its plot "
                "(ac1.a0): the calculator adds it. The output is added at the end of the list, so after "
                "the results it uses."))],
            lambda n, v: [v["expr"]], "Result", ""))

MEASURES = {m.key: m for m in MEASURES_LIST}


# --- earlier results ----------------------------------------------------------------------

@dataclass
class Result:
    """A value computed before a new output: by the testbench or by an output."""

    name: str
    plot: str                    # the ngspice plot that holds it ('' = not known)
    source: str                  # "testbench" or "output"


def earlier_results(schematic_text: str, outputs: list, plots: list[str]) -> list[Result]:
    """What a new output can use: the names the testbench's .control block
    measures (meas, print), then the setup's own outputs, in order, each with
    the plot it is computed in. An output with no setplot of its own is
    computed in the plot that is current after the analyses (the last one)."""

    out: list[Result] = []
    seen: set[str] = set()
    count: dict[str, int] = {}
    for site in an.sites(schematic_text):
        w = site.cmd.split()[0].lower().lstrip(".")
        if w == "meas":
            continue
        count[w] = count.get(w, 0) + (2 if w == "noise" else 1)
        plot = f"{w}{count[w]}"
        for name in site.measures:
            if name.lower() not in seen:
                seen.add(name.lower())
                out.append(Result(name, plot, "testbench"))
    last = plots[-1] if plots else ""
    for o in outputs:
        if not o.expr.strip() or o.name.lower() in seen:
            continue
        plot = last
        for st in o.statements():
            m = re.match(r"setplot\s+(\w+)$", st, re.I)
            if m and not m.group(1).startswith("$"):
                plot = m.group(1)
        seen.add(o.name.lower())
        out.append(Result(o.name, plot, "output"))
    return out


def qualify(formula: str, results: list[Result], here: str) -> str:
    """Write each result of another plot with its plot's name: a0 -> ac1.a0
    when the formula is computed in tran1. Names already qualified stay."""

    where = {r.name.lower(): r.plot for r in results}

    def repl(m: re.Match) -> str:
        plot = where.get(m.group(1).lower())
        if not plot or not here or plot == here:
            return m.group(1)
        return f"{plot}.{m.group(1)}"
    return re.sub(r"(?<![\w.$&])([A-Za-z_]\w*)\b(?!\s*\()(?!\.)", repl, formula)


def depends_on(output, outputs: list) -> list:
    """The outputs ``output`` uses (and those they use), in the setup's order."""

    by = {o.name.lower(): o for o in outputs}
    need: set[str] = set()
    todo = [output]
    while todo:
        o = todo.pop()
        for w in re.findall(r"[A-Za-z_]\w*", o.expr):
            w = w.lower()
            if w in by and w not in need and w != output.name.lower():
                need.add(w)
                todo.append(by[w])
    return [o for o in outputs if o.name.lower() in need]


# --- what the testbench offers -------------------------------------------------------------

def analyses(schematic_text: str) -> list[str]:
    """The ngspice plots the testbench makes by itself, in order:
    ['op1', 'ac1'], ['tran1'], ['op1', 'noise1', 'noise2']..."""

    return an.plots(an.from_testbench(schematic_text))


def signals(schematic_text: str) -> tuple[list[str], list[str]]:
    """(node voltages, source currents) of a testbench, from its schematic:
    v(net) for every net label and pin, i(vname) for every voltage source."""

    nets = sorted({n for n in re.findall(r"\blab=([^\s}]+)", schematic_text) if n.upper() not in ("GND", "0")})
    srcs = sorted({n.lower() for n in re.findall(r"\{name=(V[\w]*)", schematic_text, re.I)})
    return [f"v({n})" for n in nets], [f"i({s})" for s in srcs]


def testbench_info(sch: Path) -> tuple[list[str], list[str], list[str]]:
    text = sch.read_text(errors="replace") if sch.is_file() else ""
    v, i = signals(text)
    return analyses(text), v, i


def measures_for(plots: list[str], results: bool = False) -> list[Measure]:
    """The measurements for these plots; ``results``: there are earlier results to combine."""

    have = {re.sub(r"\d+$", "", p) for p in plots} | ({RESULTS} if results else set())
    return [m for m in MEASURES_LIST if m.analysis in have]


# --- trying it ---------------------------------------------------------------------------------

def try_output(ws, lib: str, cell: str, setup, output, echo=None) -> tuple[dict[str, float], list[str]]:
    """Run the testbench once (nominal, the setup's variables) with this one
    output: (every value ngspice printed, the error lines)."""

    import copy
    from . import simenv
    s = copy.deepcopy(setup)
    # the outputs it uses run first (a formula of earlier results)
    s.outputs = [o for o in depends_on(output, s.outputs) if o.name != output.name] + [output]
    s.wave = ""
    d = ws.sim_dir(lib, cell) / "calculator"
    import shutil
    if d.is_dir():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    plan = simenv.prepare(ws, lib, cell, s, "nominal", d, echo or (lambda x: None))
    rs = simenv.execute(plan, d, echo or (lambda x: None))
    log = (d / "nominal" / "ngspice.log")
    errors = []
    if log.is_file():
        errors = [ln.strip() for ln in log.read_text(errors="replace").splitlines()
                  if re.search(r"\b(error|failed)\b", ln, re.I) and "warning" not in ln.lower()]
    # a failed meas still prints "name = 0": with errors, no value is trusted
    return ({} if errors else rs.results[0].values), errors
