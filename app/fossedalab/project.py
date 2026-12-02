"""Projects: several simulations run in order, the results of some of them
used as inputs of the others.

A characterisation often needs more than one testbench. The op-amp's
open-loop gain, for instance, can only be measured if the input is
corrected by the op-amp's own offset, which another testbench measures
first. A project says so:

    projects/opamp_char.project.json   (in the workspace, next to fossedalab.lib)
    {
      "format": 1,
      "title": "Op-amp characterisation",
      "steps": [
        {"name": "offset", "lib": "opamp_tut", "cell": "tb_opamp_offset",
         "setup": "", "analysis": "corners"},
        {"name": "gain", "lib": "opamp_tut", "cell": "tb_opamp_ol",
         "setup": "", "analysis": "corners",
         "inputs": {"vos": "offset.vos"}}            # design variable <- expression
      ]
    }

Each step is a testbench, one of its Simulation Environment setups and an
analysis (nominal, corners or Monte Carlo). ``inputs`` sets design variables
of the step from the outputs of earlier steps; the steps run in the order
their inputs need (a step never waits for one it does not use), and a step
whose testbench, setup and inputs have not changed since it last ran is not
run again.

How values go from one step to another (``offset.vos`` is output ``vos`` of
step ``offset``, in SPICE units, as ngspice printed it):

    from \\ to     nominal              corners                  Monte Carlo
    nominal       the value            the same value for all   the same value for all
    corners       offset.vos[tt_27C]   corner by corner (same   offset.vos[tt_27C]
                                       corner names)
    Monte Carlo   mean(offset.vos),    mean(...), std(...),     sample by sample: run k
                  std(...), min, max   min(...), max(...)       gets the value of run k

Sample by sample needs both Monte Carlo steps to simulate the same chip in
run k: same number of runs, same first seed, same variation (the project
makes the later step use the earlier one's), and testbenches whose random
devices are drawn in the same order (checked: ``random_signature``), which
is the case when both contain the same circuit under test and no other
random device.

Expressions may also use numbers, + - * / **, parentheses and abs, sqrt,
exp, log, log10, min(a, b, ...), max(a, b, ...).
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import shutil
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import flows, simenv
from .workspace import Workspace

FORMAT = 1
KINDS = ("nominal", "corners", "montecarlo")
KIND_LABEL = {"nominal": "nominal", "corners": "corners", "montecarlo": "Monte Carlo"}
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

Echo = Callable[[str], None]


class ProjectError(flows.FlowError):
    pass


class MissingValue(ProjectError):
    """An earlier step has no value for this job (it failed there): only this
    job is skipped."""


@dataclass
class Step:
    name: str
    lib: str
    cell: str
    setup: str = ""                     # "" = the testbench's default setup
    analysis: str = "corners"           # nominal | corners | montecarlo
    inputs: dict[str, str] = field(default_factory=dict)   # design variable -> expression
    enabled: bool = True
    note: str = ""

    def refs(self) -> list[tuple[str, str]]:
        """(step, output) pairs used by the inputs."""

        out: list[tuple[str, str]] = []
        for e in self.inputs.values():
            try:
                for r in _refs(e):
                    if r not in out:
                        out.append(r)
            except ProjectError:
                pass
        return out

    def needs(self) -> list[str]:
        return list(dict.fromkeys(s for s, _ in self.refs()))

    def label(self) -> str:
        return f"{self.lib}/{self.cell}" + (f" [{self.setup}]" if self.setup else "")


@dataclass
class Project:
    name: str
    title: str = ""
    description: str = ""
    steps: list[Step] = field(default_factory=list)

    # --- files -------------------------------------------------------------------------

    @staticmethod
    def dir(ws: Workspace) -> Path:
        return ws.root / "projects"

    @staticmethod
    def path_of(ws: Workspace, name: str) -> Path:
        return Project.dir(ws) / f"{name}.project.json"

    @staticmethod
    def names(ws: Workspace) -> list[str]:
        d = Project.dir(ws)
        return sorted(p.name[:-len(".project.json")] for p in d.glob("*.project.json")) if d.is_dir() else []

    @classmethod
    def load(cls, ws: Workspace, name: str) -> "Project":
        p = cls.path_of(ws, name)
        try:
            d = json.loads(p.read_text())
        except OSError:
            raise ProjectError(f"no project '{name}' in {cls.dir(ws)}")
        except ValueError as e:
            raise ProjectError(f"{p.name}: {e}")
        if int(d.get("format", 1)) > FORMAT:
            raise ProjectError(f"{p.name}: format {d['format']} is newer than this FOSSEDAlab ({FORMAT})")
        known = {f for f in Step.__dataclass_fields__}
        steps = [Step(**{k: v for k, v in s.items() if k in known}) for s in d.get("steps", [])]
        return cls(name, d.get("title", ""), d.get("description", ""), steps)

    def save(self, ws: Workspace) -> Path:
        check_name(self.name, "project name")
        p = self.path_of(ws, self.name)
        p.parent.mkdir(parents=True, exist_ok=True)
        d = {"format": FORMAT, "title": self.title, "description": self.description,
             "steps": [asdict(s) for s in self.steps]}
        p.write_text(json.dumps(d, indent=2) + "\n")
        return p

    def delete(self, ws: Workspace) -> None:
        self.path_of(ws, self.name).unlink(missing_ok=True)
        shutil.rmtree(run_root(ws, self.name), ignore_errors=True)

    # --- steps -------------------------------------------------------------------------

    def step(self, name: str) -> Step:
        for s in self.steps:
            if s.name == name:
                return s
        raise ProjectError(f"project {self.name} has no step '{name}'")

    def new_step_name(self, base: str = "step") -> str:
        names = {s.name for s in self.steps}
        base = re.sub(r"\W", "_", base) or "step"
        if not base[0].isalpha():
            base = "s" + base
        if base not in names:
            return base
        n = 2
        while f"{base}{n}" in names:
            n += 1
        return f"{base}{n}"

    def order(self, only: list[str] | None = None) -> list[Step]:
        """The steps to run, each after the ones it needs (else in the list's
        order). ``only``: those steps and what they need."""

        by_name = {s.name: s for s in self.steps}
        want = list(by_name) if only is None else []
        if only is not None:
            stack = list(only)
            while stack:
                n = stack.pop()
                if n not in by_name:
                    raise ProjectError(f"no step '{n}'")
                if n not in want:
                    want.append(n)
                    stack += by_name[n].needs()
        out: list[Step] = []
        state: dict[str, int] = {}

        def visit(n: str, chain: list[str]) -> None:
            if state.get(n) == 2:
                return
            if state.get(n) == 1:
                raise ProjectError("steps depend on each other: " + " -> ".join(chain + [n]))
            if n not in by_name:
                raise ProjectError(f"step {chain[-1]} uses step '{n}', which does not exist")
            state[n] = 1
            for m in by_name[n].needs():
                visit(m, chain + [n])
            state[n] = 2
            out.append(by_name[n])

        for s in self.steps:
            if s.name in want:
                visit(s.name, [])
        return out

    def problems(self, ws: Workspace) -> list[str]:
        """What is wrong with the project, in words (empty: it can run)."""

        p: list[str] = []
        names = [s.name for s in self.steps]
        for n in sorted({n for n in names if names.count(n) > 1}):
            p.append(f"two steps are called {n}")
        for s in self.steps:
            if not NAME_RE.match(s.name):
                p.append(f"step name '{s.name}': letters, digits and _, starting with a letter")
            if s.analysis not in KINDS:
                p.append(f"{s.name}: analysis '{s.analysis}' (use nominal, corners or montecarlo)")
            if not ws.view_path(s.lib, s.cell, "schematic").is_file():
                p.append(f"{s.name}: {s.lib}/{s.cell} has no schematic")
                continue
            try:
                setup = simenv.Setup.load(ws, s.lib, s.cell, s.setup)
            except (flows.FlowError, OSError, ValueError, TypeError) as e:
                p.append(f"{s.name}: {e}")
                continue
            if s.analysis == "corners" and not any(c.enabled for c in setup.corners):
                p.append(f"{s.name}: the setup has no enabled corner")
            for var, expr in s.inputs.items():
                if var not in setup.variables:
                    p.append(f"{s.name}: '{var}' is not a design variable of {s.cell} "
                             "(it is added as .param, but does the testbench use it?)")
                try:
                    refs = _refs(expr)
                except ProjectError as e:
                    p.append(f"{s.name}.{var}: {e}")
                    continue
                for src, out in refs:
                    if src not in names:
                        p.append(f"{s.name}.{var}: no step '{src}'")
                    elif src == s.name:
                        p.append(f"{s.name}.{var}: a step cannot use its own outputs")
        try:
            self.order()
        except ProjectError as e:
            p.append(str(e))
        return p


def check_name(name: str, what: str = "name") -> str:
    if not NAME_RE.match(name or ""):
        raise ProjectError(f"{what} '{name}': letters, digits and _, starting with a letter")
    return name


def run_root(ws: Workspace, name: str) -> Path:
    return ws.run_root / "sim" / "projects" / name


# --- expressions -----------------------------------------------------------------------

_FUNCS: dict[str, Callable] = {"abs": abs, "sqrt": math.sqrt, "exp": math.exp, "log": math.log,
                               "log10": math.log10}
_AGG = {"mean": statistics.fmean, "std": lambda xs: statistics.stdev(xs) if len(xs) > 1 else 0.0,
        "min": min, "max": max, "median": statistics.median}
_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b, ast.Pow: lambda a, b: a ** b}


def _parse(expr: str) -> ast.AST:
    try:
        return ast.parse(expr.strip(), mode="eval").body
    except SyntaxError:
        raise ProjectError(f"cannot read '{expr}'")


def _ref_of(node: ast.AST) -> tuple[str, str, str | None] | None:
    """step.output or step.output[corner] -> (step, output, corner)."""

    corner = None
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            corner = sl.value
        elif isinstance(sl, ast.Name):
            corner = sl.id
        else:
            raise ProjectError("a corner is written step.output[corner] or step.output[\"tt_-40C\"]")
        node = node.value
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.value.id, node.attr.lower(), corner
    return None


def _refs(expr: str) -> list[tuple[str, str]]:
    out = []

    def walk(n: ast.AST) -> None:
        r = _ref_of(n)
        if r:
            out.append((r[0], r[1]))
            return
        if isinstance(n, ast.Constant):
            if not isinstance(n.value, (int, float)):
                raise ProjectError(f"'{n.value}' is not a number")
        elif isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            walk(n.left)
            walk(n.right)
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            walk(n.operand)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and \
                (n.func.id in _FUNCS or n.func.id in _AGG) and not n.keywords:
            for a in n.args:
                walk(a)
        elif isinstance(n, ast.Name):
            raise ProjectError(f"'{n.id}': write step.output (e.g. offset.vos)")
        else:
            raise ProjectError(f"'{ast.unparse(n)}' is not allowed here")

    walk(_parse(expr))
    return out


@dataclass
class Source:
    """What a step produced, as seen by the steps after it."""

    kind: str
    results: dict[str, simenv.JobResult]

    def value(self, job: str, out: str) -> float | None:
        r = self.results.get(job)
        if r is None or not r.ok:
            return None
        return r.values.get(out)

    def column(self, out: str) -> list[float]:
        return [r.values[out] for r in self.results.values() if r.ok and out in r.values]


def evaluate(expr: str, job: str, kind: str, sources: dict[str, Source]) -> float:
    """The value of ``expr`` for job ``job`` (a corner, a Monte Carlo run or
    "nominal") of a step of analysis ``kind``. Raises ProjectError saying why not."""

    def ref(step: str, out: str, corner: str | None) -> float:
        src = sources.get(step)
        if src is None:
            raise ProjectError(f"step {step} has not run")
        if src.kind == "nominal":
            j = "nominal"
        elif corner is not None:
            if src.kind != "corners":
                raise ProjectError(f"{step} is a Monte Carlo step: use mean({step}.{out}), std(...), ...")
            if corner not in src.results:
                raise ProjectError(f"step {step} has no corner {corner}")
            j = corner
        elif src.kind == "corners":
            if kind != "corners":
                raise ProjectError(f"{step} has one value per corner: say which, e.g. "
                                   f"{step}.{out}[{next(iter(src.results), 'tt')}], or use "
                                   f"mean({step}.{out}), min(...), max(...)")
            if job not in src.results:
                raise MissingValue(f"step {step} has no corner {job}")
            j = job
        else:                                           # Monte Carlo
            if kind != "montecarlo":
                raise ProjectError(f"{step} has one value per Monte Carlo run: use "
                                   f"mean({step}.{out}), std(...), min(...), max(...)")
            j = job
        v = src.value(j, out)
        if v is None:
            r = src.results.get(j)
            if r is None or not r.ok:
                raise MissingValue(f"{step} failed in {j}")
            raise MissingValue(f"{step} gave no '{out}' in {j}")
        return v

    def ev(n: ast.AST) -> float:
        r = _ref_of(n)
        if r:
            return ref(*r)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            f = n.func.id
            if f in _AGG and len(n.args) == 1:
                rr = _ref_of(n.args[0])
                if not rr or rr[2] is not None:
                    raise ProjectError(f"{f}(...) takes a step's output, e.g. {f}(offset.vos)")
                src = sources.get(rr[0])
                if src is None:
                    raise ProjectError(f"step {rr[0]} has not run")
                xs = src.column(rr[1])
                if not xs:
                    raise MissingValue(f"step {rr[0]} gave no '{rr[1]}'")
                return float(_AGG[f](xs))
            if f in ("min", "max"):
                return float(_AGG[f]([ev(a) for a in n.args]))
            if f in _FUNCS and len(n.args) == 1:
                return float(_FUNCS[f](ev(n.args[0])))
        raise ProjectError(f"'{ast.unparse(n)}' is not allowed here")

    try:
        return ev(_parse(expr))
    except (ZeroDivisionError, ValueError, OverflowError) as e:
        raise ProjectError(f"{expr}: {e}")


def fmt_value(v: float) -> str:
    return f"{v:.10g}"


# --- same chips in two Monte Carlo testbenches -------------------------------------------

def _logical_lines(text: str) -> list[str]:
    out: list[str] = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("*"):
            continue
        if ln.startswith("+") and out:
            out[-1] += " " + ln[1:]
        else:
            out.append(ln)
    return out


_RANDOM = re.compile(r"\b(a?gauss|a?unif|limit)\s*\(", re.I)


def random_signature(netlist: str) -> list[str]:
    """The random draws of a netlist, in the order ngspice makes them: the PDK
    devices (their mismatch is drawn per instance), in the order the
    subcircuits expand, and random .param's. Two Monte Carlo testbenches with
    the same signature draw the same chip for the same seed."""

    lines = _logical_lines(netlist)
    subckts: dict[str, list[str]] = {}
    top: list[str] = []
    cur: list[str] | None = None
    control = False
    for ln in lines:
        low = ln.lower()
        if low.startswith(".control"):
            control = True
        elif low.startswith(".endc"):
            control = False
        elif control:
            continue
        elif low.startswith(".subckt"):
            parts = ln.split()
            cur = subckts.setdefault(parts[1].lower() if len(parts) > 1 else "", [])
        elif low.startswith(".ends"):
            cur = None
        else:
            (cur if cur is not None else top).append(ln)

    sig: list[str] = []

    def expand(body: list[str], depth: int) -> None:
        if depth > 50:
            return
        for ln in body:
            low = ln.lower()
            if low.startswith(".param") and _RANDOM.search(ln):
                sig.append("param:" + re.split(r"[\s=]", ln.split(None, 1)[1], 1)[0].lower())
            elif low.startswith("x"):
                toks = [t for t in ln.split() if "=" not in t]
                name = toks[-1].lower() if len(toks) > 1 else ""
                if name in subckts:
                    expand(subckts[name], depth + 1)
                else:
                    sig.append(name)
            elif low[:1] in "rcmqd" and _RANDOM.search(ln):
                sig.append(low.split()[0][:1] + ":random")

    expand(top, 0)
    return sig


# --- running ---------------------------------------------------------------------------

@dataclass
class StepResult:
    step: Step
    rs: simenv.RunSet
    cached: bool
    inputs: dict[str, dict[str, str]]          # job -> {variable: value}
    skipped: dict[str, str]                    # job -> why it could not run

    @property
    def outputs(self) -> list[simenv.Output]:
        return self.rs.outputs


def _hash(plan: simenv.Plan, ws: Workspace) -> str:
    h = hashlib.sha256()
    h.update(f"{plan.kind}|{plan.variation}|{FORMAT}".encode())
    for name, net, seed in plan.jobs:
        h.update(f"\0{name}\0{seed}\0{plan.skipped.get(name, '')}\0".encode())
        h.update(net.encode())
        # files the netlist loads that may change without the netlist changing
        for m in re.finditer(r"^\s*(?:pre_osdi|\.include|\.inc)\s+\"?([^\s\"]+)", net, re.M | re.I):
            p = Path(m.group(1))
            if p.is_file() and (ws.root in p.parents or ws.run_root in p.parents):
                h.update(p.read_bytes())
    return h.hexdigest()


def _state_path(d: Path) -> Path:
    return d / "step.json"


def load_results(ws: Workspace, project: Project) -> dict[str, StepResult]:
    """The results of the project's last runs (steps that never ran are missing)."""

    out = {}
    for s in project.steps:
        d = run_root(ws, project.name) / s.name
        try:
            st = json.loads(_state_path(d).read_text())
            setup = simenv.Setup.load(ws, s.lib, s.cell, s.setup)
        except (OSError, ValueError, flows.FlowError, TypeError):
            continue
        rs = simenv.RunSet.load(d, setup.outputs)
        if rs:
            out[s.name] = StepResult(s, rs, True, st.get("inputs", {}), st.get("skipped", {}))
    return out


def run(ws: Workspace, project: Project, only: list[str] | None = None, force: bool = False,
        echo: Echo | None = None, progress: Callable[[str, int, int], None] | None = None,
        stop: Callable[[], bool] | None = None) -> dict[str, StepResult]:
    """Run the project (or the steps in ``only`` and what they need). A step
    whose netlists are the same as last time is not run again unless ``force``."""

    echo = echo or (lambda s: print(s, flush=True))
    bad = [p for p in project.problems(ws) if "is added as .param" not in p]
    if bad:
        raise ProjectError("; ".join(bad))
    steps = [s for s in project.order(only) if s.enabled or (only and s.name in only)]
    disabled = {s.name for s in project.steps if not s.enabled}
    done: dict[str, StepResult] = {}
    sources: dict[str, Source] = {}
    signatures: dict[str, list[str]] = {}
    mcs: dict[str, simenv.MonteCarlo] = {}
    previous = load_results(ws, project)
    root = run_root(ws, project.name)
    for s in steps:
        if stop and stop():
            echo("stopped")
            break
        missing = [n for n in s.needs() if n not in sources]
        for n in missing:
            if n in disabled and n in previous:        # disabled: use its last results
                sources[n] = Source(previous[n].rs.kind, {r.name: r for r in previous[n].rs.results})
                try:
                    m = json.loads(_state_path(root / n).read_text()).get("montecarlo")
                    if m:
                        mcs[n] = simenv.MonteCarlo(**m)
                except (OSError, ValueError, TypeError):
                    pass
        missing = [n for n in s.needs() if n not in sources]
        if missing:
            echo(f"=== {s.name}: skipped, it needs {', '.join(missing)} (disabled, never run)")
            continue
        echo(f"=== step {s.name}: {s.label()}, {KIND_LABEL.get(s.analysis, s.analysis)}")
        setup = simenv.Setup.load(ws, s.lib, s.cell, s.setup)
        mc_from = [n for n in s.needs() if sources[n].kind == "montecarlo"
                   and any(_ref_is_plain(e, n) for e in s.inputs.values())]
        if s.analysis == "montecarlo" and mc_from:
            # run k of this step must be the same chip as run k of the steps it uses
            unknown = [n for n in mc_from if n not in mcs]
            if unknown:
                raise ProjectError(f"{s.name}: run {', '.join(unknown)} again first (its Monte Carlo "
                                   "settings were not recorded)")
            m0 = mcs[mc_from[0]]
            for n in mc_from[1:]:
                m = mcs[n]
                if (m.runs, m.seed, m.variation) != (m0.runs, m0.seed, m0.variation):
                    raise ProjectError(f"{s.name} uses Monte Carlo steps {mc_from[0]} and {n}, "
                                       "which have different runs, seeds or variation")
            mine = setup.montecarlo
            if (mine.runs, mine.seed, mine.variation) != (m0.runs, m0.seed, m0.variation):
                echo(f"  same chips as {mc_from[0]}: {m0.runs} runs, seeds from {m0.seed}, {m0.variation}")
            setup.montecarlo = simenv.MonteCarlo(m0.runs, m0.variation, m0.seed, mine.jobs)
        d = root / s.name
        nd = d / "netlist"
        if nd.is_dir():
            shutil.rmtree(nd)
        nd.mkdir(parents=True)

        def inputs(job: str, s=s) -> dict[str, str] | str:
            vals = {}
            for var, expr in s.inputs.items():
                try:
                    vals[var] = fmt_value(evaluate(expr, job, s.analysis, sources))
                except MissingValue as e:          # this job only
                    return f"input {var}: {e}"
                except ProjectError as e:          # every job: the project is wrong
                    raise ProjectError(f"{s.name}, input {var} = {expr}: {e}")
            return vals
        plan = simenv.prepare(ws, s.lib, s.cell, setup, s.analysis, nd, echo, inputs if s.inputs else None)
        sig = random_signature(plan.base)
        signatures[s.name] = sig
        if s.analysis == "montecarlo":
            for n in mc_from:
                other = signatures.get(n)
                if other is None and n in previous:
                    try:
                        other = json.loads(_state_path(root / n).read_text()).get("signature")
                    except (OSError, ValueError):
                        other = None
                if other is not None and other != sig:
                    raise ProjectError(
                        f"{s.name} takes {n}'s Monte Carlo values run by run, but the two testbenches "
                        f"do not draw the same random devices in the same order ({len(other)} vs {len(sig)} "
                        "draws), so run k is not the same chip in both. Use the same circuit under test "
                        f"and no other random device, or take mean({n}.<output>) instead.")
        for job, why in plan.skipped.items():
            echo(f"  {job}: not run, {why}")
        key = _hash(plan, ws)
        old = previous.get(s.name)
        try:
            old_key = json.loads(_state_path(d).read_text()).get("hash")
        except (OSError, ValueError):
            old_key = None
        if not force and old and old_key == key:
            echo("  unchanged since the last run: results kept")
            old.rs.outputs = setup.outputs
            res = StepResult(s, old.rs, True, plan.inputs, plan.skipped)
        else:
            for child in d.iterdir():
                if child.name != "netlist":
                    shutil.rmtree(child) if child.is_dir() else child.unlink()
            prog = (lambda a, b, s=s: progress(s.name, a, b)) if progress else None
            rs = simenv.execute(plan, d, echo, prog)
            _state_path(d).write_text(json.dumps({
                "hash": key, "time": time.time(), "analysis": s.analysis, "testbench": s.label(),
                "signature": sig, "inputs": plan.inputs, "skipped": plan.skipped,
                "montecarlo": asdict(setup.montecarlo) if s.analysis == "montecarlo" else None}, indent=1))
            res = StepResult(s, rs, False, plan.inputs, plan.skipped)
        done[s.name] = res
        sources[s.name] = Source(res.rs.kind, {r.name: r for r in res.rs.results})
        if res.rs.kind == "montecarlo":
            mcs[s.name] = setup.montecarlo
        _echo_summary(res, echo)
    write_report(ws, project, {**load_results(ws, project), **done})
    return done


def _ref_is_plain(expr: str, step: str) -> bool:
    """Does ``expr`` use ``step``'s values run by run (not through mean(), ...)?"""

    try:
        node = _parse(expr)
    except ProjectError:
        return False
    found = False

    def walk(n: ast.AST, in_agg: bool) -> None:
        nonlocal found
        r = _ref_of(n)
        if r:
            if r[0] == step and not in_agg and r[2] is None:
                found = True
            return
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _AGG and len(n.args) == 1:
            for a in n.args:
                walk(a, True)
            return
        for c in ast.iter_child_nodes(n):
            walk(c, in_agg)

    walk(node, False)
    return found


def _echo_summary(res: StepResult, echo: Echo) -> None:
    rs = res.rs
    bad = sum(1 for r in rs.results if not r.ok)
    for o in rs.outputs:
        st = o.shown_stats(rs.stats(o.name))
        if not st:
            echo(f"  {o.name}: no data")
            continue
        if rs.kind == "nominal":
            echo(f"  {o.name} = {simenv.fmt(st['mean'])} {o.unit}")
        else:
            echo(f"  {o.name}: {simenv.fmt(st['min'])} .. {simenv.fmt(st['max'])} {o.unit}"
                 + (f" (mean {simenv.fmt(st['mean'])}, σ {simenv.fmt(st['std'])})"
                    if rs.kind == "montecarlo" else ""))
    if bad:
        echo(f"  {bad} of {len(rs.results)} runs failed")


# --- the project's results in one table ---------------------------------------------------

def table(results: dict[str, StepResult], project: Project) -> list[dict]:
    """One row per step output: step, output, spec, and per kind of analysis
    the values (corners), statistics (Monte Carlo) or the value (nominal)."""

    rows = []
    for s in project.steps:
        r = results.get(s.name)
        if not r:
            continue
        rs = r.rs
        for o in rs.outputs:
            st = rs.stats(o.name)
            xs = rs.column(o.name)
            npass = sum(1 for x in xs if o.passes(x))
            checked = o.min is not None or o.max is not None
            row = {"step": s.name, "output": o.name, "label": o.label or o.name, "unit": o.unit,
                   "spec": spec_text(o), "kind": rs.kind, "n": len(xs), "runs": len(rs.results),
                   "pass": (npass == len(xs) and len(xs) == len(rs.results)) if checked and xs else None,
                   "pass_rate": (npass / len(rs.results)) if checked and rs.results else None,
                   "per_job": {j.name: o.show(j.values.get(o.name)) if j.ok else None for j in rs.results}}
            if st:
                row.update({k: v for k, v in o.shown_stats(st).items() if k != "n"})
            rows.append(row)
    return rows


def spec_text(o: simenv.Output) -> str:
    if o.min is not None and o.max is not None:
        return f"{o.min:g} .. {o.max:g}"
    if o.min is not None:
        return f">= {o.min:g}"
    if o.max is not None:
        return f"<= {o.max:g}"
    return ""


def write_report(ws: Workspace, project: Project, results: dict[str, StepResult]) -> Path:
    """results.csv and results.json of the whole project, next to its steps' runs."""

    import csv
    d = run_root(ws, project.name)
    d.mkdir(parents=True, exist_ok=True)
    rows = table(results, project)
    with open(d / "results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["step", "output", "unit", "spec", "analysis", "mean", "std", "min", "max", "pass %"])
        for r in rows:
            w.writerow([r["step"], r["output"], r["unit"], r["spec"], r["kind"],
                        *[simenv.fmt(r.get(k)) for k in ("mean", "std", "min", "max")],
                        f"{100 * r['pass_rate']:.1f}" if r["pass_rate"] is not None else ""])
    (d / "results.json").write_text(json.dumps({"project": project.name, "time": time.time(),
                                                "rows": rows}, indent=1))
    return d / "results.csv"
