"""Job tools (step 3): corners, Monte Carlo, sweeps, projects and DRC/LVS/PEX
in the background, with job_status, job_log and job_cancel."""

from __future__ import annotations

import copy
import json
from dataclasses import asdict
from pathlib import Path

from .. import flows, simenv
from ..workspace import Workspace
from .jobs import Job, Jobs
from .protocol import Tool, ToolError, text
from .tools_read import CELL, LIB, _cell
from .tools_run import SETUP, _num, _setup, charts, record_result, summarize

WAIT = {"type": "integer",
        "description": "seconds to wait for it to finish before answering with the job id (default 20, at most 120)"}
CHARTS = {"type": "boolean", "description": "send the charts as images (default true)"}


def _wait(w: int | None) -> int:
    return 20 if w is None else max(0, min(int(w), 120))


def register(server, ctx) -> None:
    ws: Workspace = ctx.ws
    jobs: Jobs = ctx.jobs

    def answer(job: Job, wait: int | None):
        """The result if the job ended within ``wait`` seconds, else where it is."""
        if jobs.wait(job, _wait(wait)):
            return finished(job)
        return {**job.status(),
                "next": "still running: call job_status (it waits up to 'wait' seconds) or job_cancel. "
                        "Meanwhile, explain to the person what this run shows and how to read it."}

    ctx.answer = answer                      # tools_pdk's test_pdk answers the same way

    def finished(job: Job):
        st = job.status()
        if job.state != "done":
            return [text(json.dumps({**st, "log_tail": job.tail(15)}, indent=1))]
        r = job.result
        if isinstance(r, list):              # content (text + images)
            return [text(json.dumps(st))] + r
        return [text(json.dumps({**st, "result": r}, indent=1, default=str))]

    # --- the Simulation Environment's runs ----------------------------------------------

    def setup_run(kind: str, lib: str, cell: str, setup: str, with_charts: bool, adjust=None):
        _cell(ws, lib, cell)
        s = copy.deepcopy(_setup(ws, lib, cell, setup))
        if adjust:
            adjust(s)
        if kind == "corners" and not any(c.enabled for c in s.corners):
            raise ToolError(f"the setup of {lib}/{cell} has no enabled corners (Simulation Environment, tab Corners)")
        if kind == "sweep" and not s.sweep.active():
            raise ToolError(f"the setup of {lib}/{cell} sweeps nothing (Simulation Environment, tab Parametric sweep)")
        run = {"corners": simenv.run_corners, "montecarlo": simenv.run_montecarlo,
               "sweep": simenv.run_sweep}[kind]

        def body(job: Job):
            kw = {"echo": job.echo, "progress": job.progress}
            rs = run(ws, lib, cell, s, **kw)
            out = summarize(rs, s.outputs)
            record_result(ctx, f"run_{kind}", f"{lib}/{cell}", out, job=job.id,
                          **({"cancelled": True} if job.token.cancelled else {}))
            return [text(json.dumps(out, indent=1, default=str))] + \
                (charts(Path(rs.run_dir), limit=6) if with_charts else [])

        what = f"{kind} of {lib}/{cell}" + (f" (setup {setup})" if setup else "")
        return jobs.start(kind, what, body)

    def run_corners(lib: str, cell: str, setup: str = "", wait: int | None = None, with_charts: bool = True):
        jobs.busy_error()
        return answer(setup_run("corners", lib, cell, setup, with_charts), wait)

    def run_montecarlo(lib: str, cell: str, setup: str = "", runs: int | None = None, variation: str = "",
                       wait: int | None = None, with_charts: bool = True):
        jobs.busy_error()
        allowed = simenv.variations(ws.pdk)
        if variation and variation not in allowed:
            raise ToolError(f"variation '{variation}': this PDK has {', '.join(allowed) or 'no statistical models'}")
        if not allowed:
            raise ToolError(f"the PDK {ws.pdk_name} has no statistical models: no Monte Carlo here")
        if runs is not None and not 2 <= runs <= 1000:
            raise ToolError("runs: between 2 and 1000")

        def adjust(s):
            if runs is not None:
                s.montecarlo.runs = runs
            if variation:
                s.montecarlo.variation = variation
        return answer(setup_run("montecarlo", lib, cell, setup, with_charts, adjust), wait)

    def run_sweep(lib: str, cell: str, setup: str = "", wait: int | None = None, with_charts: bool = True):
        jobs.busy_error()
        return answer(setup_run("sweep", lib, cell, setup, with_charts), wait)

    TB = {"type": "string", "description": "the testbench cell"}
    server.add(Tool("run_corners",
                    "Run the testbench at every enabled corner of its setup (process sections, temperature, "
                    "variables) in the background. Returns the table of outputs per corner with pass/fail and a "
                    "bar chart per output, or a job id if it takes longer than 'wait'.",
                    run_corners, {"lib": LIB, "cell": TB, "setup": SETUP, "wait": WAIT, "with_charts": CHARTS},
                    ["lib", "cell"], read_only=False))
    server.add(Tool("run_montecarlo",
                    "Run Monte Carlo (process and/or mismatch variation) in the background: statistics, yield "
                    "against the specs, the failing samples and a histogram per output. 'runs' and 'variation' "
                    "change this run only, not the saved setup.",
                    run_montecarlo,
                    {"lib": LIB, "cell": TB, "setup": SETUP,
                     "runs": {"type": "integer", "description": "number of samples (default: the setup's)"},
                     "variation": {"type": "string", "description": "e.g. mismatch, process, both (see the PDK)"},
                     "wait": WAIT, "with_charts": CHARTS},
                    ["lib", "cell"], read_only=False))
    server.add(Tool("run_sweep",
                    "Run the setup's parametric sweep (design variables or temperature, optionally at every corner) "
                    "in the background: each output against the swept values, with a chart per output.",
                    run_sweep, {"lib": LIB, "cell": TB, "setup": SETUP, "wait": WAIT, "with_charts": CHARTS},
                    ["lib", "cell"], read_only=False))

    # --- projects ------------------------------------------------------------------------

    def run_project(name: str, steps: list | None = None, force: bool = False, wait: int | None = None):
        jobs.busy_error()
        from .. import project as pj
        try:
            p = pj.Project.load(ws, name)
        except pj.ProjectError as e:
            raise ToolError(f"{e} (projects: {', '.join(pj.Project.names(ws)) or 'none'})")
        only = [str(s) for s in steps] if steps else None

        def body(job: Job):
            def prog(step, done, total):
                job.progress(done, total)
            res = pj.run(ws, p, only=only, force=force, echo=job.echo, progress=prog,
                         stop=lambda: job.token.cancelled)
            pj.write_report(ws, p, res)
            rows = []
            for r in pj.table(res, p):
                if r["kind"] == "montecarlo":
                    r.pop("per_job", None)            # the statistics say it
                else:
                    r["per_job"] = {k: _num(v) for k, v in r["per_job"].items()}
                rows.append({k: _num(v) if isinstance(v, float) else v for k, v in r.items()})
            out = {"project": name, "steps_run": [s for s, r in res.items() if not r.cached],
                   "steps_reused": [s for s, r in res.items() if r.cached], "table": rows}
            if ctx.record:
                ctx.record.write("result", tool="run_project", project=name, job=job.id,
                                 table=[{k: r.get(k) for k in ("step", "output", "kind", "pass", "pass_rate", "mean")}
                                        for r in rows][:60])
            return out
        return answer(jobs.start("project", f"project {name}", body), wait)

    server.add(Tool("run_project",
                    "Run a project (simulations in order, later steps using earlier results: the characterisation "
                    "datasheet) in the background. Steps whose netlists did not change are reused unless force.",
                    run_project,
                    {"name": {"type": "string", "description": "the project's name (Projects window)"},
                     "steps": {"type": "array", "items": {"type": "string"},
                               "description": "only these steps (and what they need)"},
                     "force": {"type": "boolean", "description": "run every step again"},
                     "wait": WAIT},
                    ["name"], read_only=False))

    # --- DRC, LVS, PEX ------------------------------------------------------------------

    def flow_run(flow: str, lib: str, cell: str, wait: int | None):
        jobs.busy_error()
        _cell(ws, lib, cell)

        def body(job: Job):
            res = flows.FLOWS[flow](ws, lib, cell, echo=job.echo)
            d = asdict(res)
            out = {"flow": flow, "status": res.status, "summary": res.summary,
                   **({"violations": d["outputs"]["violations"]} if "violations" in d["outputs"] else {}),
                   "run_folder": res.run_dir}
            if not res.ok:
                out["log_tail"] = Path(res.log).read_text(errors="replace").splitlines()[-20:] \
                    if res.log and Path(res.log).is_file() else []
            record_result(ctx, f"run_{flow}", f"{lib}/{cell}", out, job=job.id)
            return out
        return answer(jobs.start(flow, f"{flow.upper()} of {lib}/{cell}", body), wait)

    for flow, desc in (("drc", "Design rule check of the cell's layout (KLayout, the PDK's deck): clean, or the "
                               "violations per rule."),
                       ("lvs", "Layout versus schematic (KLayout): do the layout's devices and nets match the "
                               "schematic?"),
                       ("pex", "Parasitic extraction of the layout: the extracted netlist a post-layout simulation "
                               "uses (simulate with the setup that binds the extracted view).")):
        server.add(Tool(f"run_{flow}", desc + " Runs in the background.",
                        (lambda f: lambda lib, cell, wait=None: flow_run(f, lib, cell, wait))(flow),
                        {"lib": LIB, "cell": CELL, "wait": WAIT}, ["lib", "cell"], read_only=False))

    # --- the jobs ------------------------------------------------------------------------

    JOB = {"type": "string", "description": "the job id (default: the last job)"}

    def job_status(job: str = "", wait: int | None = None):
        j = jobs.get(job)
        if j.state == "running" and jobs.wait(j, _wait(wait)) is False:
            return {**j.status(), "last_lines": j.tail(5)}
        return finished(j)

    def job_log(job: str = "", lines: int = 40):
        j = jobs.get(job)
        return {**j.status(), "log": j.tail(max(1, min(lines, 400)))}

    def job_cancel(job: str = ""):
        j = jobs.get(job)
        if j.state != "running":
            return {**j.status(), "note": "it is not running"}
        jobs.cancel(j)
        jobs.wait(j, 15)
        return j.status()

    server.add(Tool("job_status",
                    "A background run: running (progress, last lines) or finished (its full result). Waits up to "
                    "'wait' seconds (default 20) for it to finish.",
                    job_status, {"job": JOB, "wait": WAIT}))
    server.add(Tool("job_log", "The last lines of a background run's log.", job_log,
                    {"job": JOB, "lines": {"type": "integer", "description": "how many (default 40)"}}))
    server.add(Tool("job_cancel", "Stop a background run (its simulator processes are killed).", job_cancel,
                    {"job": JOB}, read_only=False))
