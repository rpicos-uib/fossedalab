"""Run tools (step 2): a nominal simulation, trying a formula, and earlier results.

Corners, Monte Carlo, sweeps and the flows run as background jobs (step 3).
"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path

from .. import calculator, flows, simenv
from ..workspace import Workspace, fmt_time
from .protocol import Tool, ToolError, text
from .tools_read import CELL, LIB, _cell

KINDS = ("nominal", "corners", "montecarlo", "sweep")
MAX_ROWS = 60                 # rows of a result table sent back (Monte Carlo: the statistics instead)
MAX_IMAGES = 4
SETUP = {"type": "string", "description": "a named setup of the testbench (default: the default setup)"}


def _setup(ws: Workspace, lib: str, cell: str, name: str) -> simenv.Setup:
    try:
        return simenv.Setup.load(ws, lib, cell, name)
    except flows.FlowError as e:
        raise ToolError(str(e))


def _num(v: float | None) -> float | None:
    return None if v is None else float(f"{v:.6g}")


def output_rows(rs: simenv.RunSet, outputs: list[simenv.Output]) -> list[dict]:
    """One row per run: its values in the shown units, and pass/fail per output with a spec."""

    rows = []
    for r in rs.results:
        row: dict = {"run": r.name, "ok": r.ok}
        if r.error:
            row["error"] = r.error
        if r.name in rs.corners:
            row["corner"] = rs.corners[r.name]
        if r.name in rs.points:
            row["point"] = rs.points[r.name]
        for o in outputs:
            raw = r.values.get(o.name)
            row[o.name] = _num(o.show(raw))
        fails = [o.name for o in outputs if o.passes(r.values.get(o.name)) is False]
        if any(o.min is not None or o.max is not None for o in outputs):
            row["meets_specs"] = not fails
            if fails:
                row["fails"] = fails
        rows.append(row)
    return rows


def describe_outputs(outputs: list[simenv.Output]) -> list[dict]:
    return [{"name": o.name, **({"label": o.label} if o.label else {}),
             **({"unit": o.unit} if o.unit else {}),
             **({"min": o.min} if o.min is not None else {}),
             **({"max": o.max} if o.max is not None else {})} for o in outputs]


def summarize(rs: simenv.RunSet, outputs: list[simenv.Output]) -> dict:
    out: dict = {"kind": rs.kind, "testbench": f"{rs.lib}/{rs.cell}", "time": fmt_time(rs.time),
                 "runs": len(rs.results), "failed_runs": sum(1 for r in rs.results if not r.ok),
                 "outputs": describe_outputs(outputs)}
    if rs.variation:
        out["variation"] = rs.variation
    y = rs.yield_()
    if y is not None:
        out["yield"] = round(y, 4)
    rows = output_rows(rs, outputs)
    if rs.kind == "montecarlo" or len(rows) > MAX_ROWS:
        out["statistics"] = {o.name: {k: _num(v) for k, v in o.shown_stats(rs.stats(o.name)).items()}
                             for o in outputs if rs.stats(o.name)}
    if rs.kind != "montecarlo":
        out["rows"] = rows[:MAX_ROWS]
        if len(rows) > MAX_ROWS:
            out["rows_truncated"] = f"{len(rows)} runs; first {MAX_ROWS} shown (all in results.csv)"
    else:
        bad = [r for r in rows if not r["ok"] or r.get("meets_specs") is False]
        out["failing_samples"] = bad[:20]
    out["run_folder"] = rs.run_dir
    return out


def charts(run_dir: Path, limit: int = MAX_IMAGES) -> list[dict]:
    """The PNG charts of a run, as MCP image content."""

    pngs = sorted(Path(run_dir).glob("*.png"), key=lambda p: (p.name != "waves.png", p.name))[:limit]
    out = []
    for p in pngs:
        try:
            data = base64.b64encode(p.read_bytes()).decode()
        except OSError:
            continue
        out += [text(f"chart: {p.name}"), {"type": "image", "data": data, "mimeType": "image/png"}]
    return out


def _run_dir(ws: Workspace, lib: str, cell: str, kind: str, setup: str) -> Path:
    return ws.sim_dir(lib, cell) / (f"{kind}.{setup}" if setup else kind)


def record_result(ctx, tool: str, testbench: str, summary: dict, **extra) -> None:
    """The numbers of a run, in the record (what the supervisor shows)."""
    if not ctx.record:
        return
    keep = {k: summary[k] for k in ("kind", "status", "summary", "runs", "failed_runs", "yield",
                                    "statistics", "measurements", "value", "errors", "violations")
            if k in summary}
    rows = summary.get("rows") or []
    if len(rows) == 1:
        keep["values"] = {k: v for k, v in rows[0].items() if k not in ("run",)}
    elif rows:                       # corners, sweeps: which runs miss a spec
        keep["failing_runs"] = [r["run"] for r in rows if r.get("meets_specs") is False or not r["ok"]][:30]
    ctx.record.write("result", tool=tool, testbench=testbench, **keep, **extra)


def register(server, ctx) -> None:
    ws: Workspace = ctx.ws

    def note_result(tool: str, testbench: str, summary: dict) -> None:
        record_result(ctx, tool, testbench, summary)

    def simulate(lib: str, cell: str, setup: str = "", how: str = "setup", with_charts: bool = True):
        _cell(ws, lib, cell)
        ctx.jobs.busy_error()
        if how == "testbench":
            res = flows.simulate(ws, lib, cell, setup=setup, echo=lambda s: None)
            log = Path(res.log).read_text(errors="replace") if res.log and Path(res.log).is_file() else ""
            out = {"how": "the testbench as it is (Cell > Run > Simulate)", "status": res.status,
                   "summary": res.summary, "units": "as ngspice printed them: SI (Hz, V, A, W, s)",
                   "measurements": {k: _num(v) for k, v in
                                                            simenv.parse_results(log).items()},
                   "run_folder": res.run_dir}
            if not res.ok:
                out["log_tail"] = log.splitlines()[-25:]
            if res.outputs.get("erc"):
                out["netlist_warnings"] = res.outputs["erc"][:20]
            note_result("simulate", f"{lib}/{cell}", out)
            return out
        s = _setup(ws, lib, cell, setup)
        t0 = time.time()
        try:
            rs = simenv.run_nominal(ws, lib, cell, s, echo=lambda x: None)
        except (flows.FlowError, ValueError) as e:
            raise ToolError(f"the nominal run could not start: {e}")
        out = {"how": "the Simulation Environment's nominal run (typical models, the setup's variables)",
               "seconds": round(time.time() - t0, 1), **summarize(rs, s.outputs)}
        if not s.outputs:
            out["note"] = ("this setup has no outputs: nothing is measured. The testbench's own measurements "
                           "are in how='testbench'; outputs are added in the Simulation Environment, tab Outputs.")
        r0 = rs.results[0] if rs.results else None
        if r0 is not None and not r0.ok:
            log = Path(rs.run_dir) / r0.name / "ngspice.log"
            if log.is_file():
                out["log_tail"] = log.read_text(errors="replace").splitlines()[-25:]
        note_result("simulate", f"{lib}/{cell}", out)
        content = [text(json.dumps(out, indent=1, default=str))]
        return content + (charts(Path(rs.run_dir)) if with_charts else [])

    server.add(Tool("simulate",
                    "Run a testbench once. how='setup' (default): the Simulation Environment's nominal run, which "
                    "gives the setup's outputs with their specs (pass/fail) and the waveform chart. "
                    "how='testbench': the testbench exactly as drawn (Cell > Run > Simulate), with the "
                    "measurements ngspice printed. Takes seconds (IHP) to minutes (SKY130).",
                    simulate,
                    {"lib": LIB, "cell": {"type": "string", "description": "the testbench cell"},
                     "setup": SETUP,
                     "how": {"type": "string", "enum": ["setup", "testbench"]},
                     "with_charts": {"type": "boolean", "description": "send the charts as images (default true)"}},
                    ["lib", "cell"], read_only=False))

    def evaluate_output(lib: str, cell: str, formula: str, setup: str = "", name: str = "try_it"):
        _cell(ws, lib, cell)
        if not formula.strip():
            raise ToolError("evaluate_output: the formula is empty")
        ctx.jobs.busy_error()
        s = _setup(ws, lib, cell, setup)
        o = simenv.Output(name=name, expr=formula)
        try:
            values, errors = calculator.try_output(ws, lib, cell, s, o)
        except (flows.FlowError, ValueError) as e:
            raise ToolError(str(e))
        out = {"formula": formula, "value": _num(values.get(name.lower(), values.get(name))),
               "units": "as ngspice computes it: SI (Hz, V, A, W, s), dB, degrees"}
        if errors:
            out["errors"] = errors[:10]
            out["value"] = None
        note_result("evaluate_output", f"{lib}/{cell}", out)
        return out

    server.add(Tool("evaluate_output",
                    "Try a measurement on a testbench without saving it (the Calculator's 'Try it'): run once with "
                    "one formula in ngspice's language and return its value. A 'meas' statement "
                    "('meas ac ugf when vdb(out)=0') or an expression ('vdb(out)[0]'); several separated by ';', "
                    "the last gives the value. It may use the setup's other outputs.",
                    evaluate_output,
                    {"lib": LIB, "cell": {"type": "string", "description": "the testbench cell"},
                     "formula": {"type": "string", "description": "ngspice meas statement or expression"},
                     "setup": SETUP,
                     "name": {"type": "string", "description": "the value's name (default try_it)"}},
                    ["lib", "cell", "formula"], read_only=False))

    def list_results(lib: str, cell: str) -> dict:
        _cell(ws, lib, cell)
        runs = []
        d = ws.sim_dir(lib, cell)
        for sub in sorted(d.iterdir()) if d.is_dir() else []:
            kind, _, name = sub.name.partition(".")
            if kind not in KINDS or not (sub / "summary.json").is_file():
                continue
            try:
                sm = json.loads((sub / "summary.json").read_text())
            except (OSError, ValueError):
                continue
            runs.append({"kind": kind, "setup": name or "(default)", "time": fmt_time(sm.get("time", 0)),
                         "runs": sm.get("runs"), "failed_runs": sm.get("failed_runs"),
                         **({"yield": sm["yield"]} if sm.get("yield") is not None else {}),
                         "charts": sorted(p.name for p in sub.glob("*.png"))})
        st = ws.status(lib, cell).results
        flows_ = {f: {"status": r.get("status", ""), "summary": r.get("summary", ""),
                      "time": fmt_time(r.get("time", 0))} for f, r in st.items()}
        return {"testbench": f"{lib}/{cell}", "runs": runs, "flows": flows_,
                **({} if runs or flows_ else {"note": "nothing has been run yet"})}

    server.add(Tool("list_results",
                    "What has been run on a cell: the Simulation Environment's runs (nominal, corners, Monte Carlo, "
                    "sweep, per setup) with their yield, and the last Simulate/DRC/LVS/PEX status.",
                    list_results, {"lib": LIB, "cell": CELL}, ["lib", "cell"]))

    def get_result(lib: str, cell: str, kind: str = "nominal", setup: str = "", with_charts: bool = True):
        _cell(ws, lib, cell)
        d = _run_dir(ws, lib, cell, kind, setup)
        s = _setup(ws, lib, cell, setup)
        rs = simenv.RunSet.load(d, s.outputs)
        if rs is None:
            raise ToolError(f"no {kind} run of {lib}/{cell}" + (f" with setup {setup}" if setup else "")
                            + ": run it first (list_results shows what there is)")
        out = summarize(rs, s.outputs)
        content = [text(json.dumps(out, indent=1, default=str))]
        return content + (charts(d) if with_charts else [])

    server.add(Tool("get_result",
                    "An earlier run's results: the table of outputs per run (corner, sweep point) with pass/fail "
                    "against the specs, the statistics and yield for Monte Carlo, and its charts as images.",
                    get_result,
                    {"lib": LIB, "cell": {"type": "string", "description": "the testbench cell"},
                     "kind": {"type": "string", "enum": list(KINDS)},
                     "setup": SETUP,
                     "with_charts": {"type": "boolean", "description": "send the charts as images (default true)"}},
                    ["lib", "cell"]))
