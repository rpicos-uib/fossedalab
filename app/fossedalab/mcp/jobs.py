"""Long runs (corners, Monte Carlo, sweeps, projects, DRC/LVS/PEX) as jobs.

One job at a time per server: the servers it runs on have little RAM, and
SKY130 Monte Carlo takes minutes. Each job runs in a thread, writes its log to
<workspace>/.fossedalab/jobs/<id>/job.log and its result to result.json, and
can be cancelled (cancel.py kills its processes).
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import cancel
from .protocol import ToolError

KEEP = 20            # job folders kept


@dataclass
class Job:
    id: str
    kind: str                         # corners, montecarlo, sweep, project, drc, lvs, pex
    what: str                         # "corners of opamp_tut/tb_opamp_ac" (for people)
    folder: Path
    state: str = "running"            # running | done | failed | cancelled
    started: float = field(default_factory=time.time)
    ended: float | None = None
    done: int = 0
    total: int = 0
    result: Any = None                # what the job's function returned (JSON-able, or content list)
    error: str = ""
    token: cancel.Token = field(default_factory=cancel.Token)
    thread: threading.Thread | None = None

    @property
    def log(self) -> Path:
        return self.folder / "job.log"

    def echo(self, line: str) -> None:
        with open(self.log, "a") as f:
            f.write(line.rstrip("\n") + "\n")

    def progress(self, done: int, total: int) -> None:
        if not self.token.cancelled:     # after a cancel the rest only "finish" as cancelled
            self.done, self.total = done, total

    def status(self) -> dict:
        d = {"job": self.id, "what": self.what, "state": self.state,
             "elapsed_s": round((self.ended or time.time()) - self.started, 1)}
        if self.total:
            d["progress"] = f"{self.done}/{self.total}"
        if self.error:
            d["error"] = self.error
        return d

    def tail(self, n: int) -> list[str]:
        try:
            return self.log.read_text(errors="replace").splitlines()[-n:]
        except OSError:
            return []


class Jobs:
    def __init__(self, root: Path, on_end: Callable[[Job], None] | None = None):
        self.root = Path(root)            # <workspace>/.fossedalab/jobs
        self.jobs: dict[str, Job] = {}
        self.order: list[str] = []
        self.on_end = on_end
        self._lock = threading.Lock()

    def running(self) -> Job | None:
        return next((j for j in self.jobs.values() if j.state == "running"), None)

    def busy_error(self) -> None:
        j = self.running()
        if j:
            prog = j.status().get("progress")
            raise ToolError(f"busy: job {j.id} ({j.what}) is running" + (f" ({prog})" if prog else "") + ". "
                            "One run at a time: wait for it (job_status) or stop it (job_cancel).")

    def start(self, kind: str, what: str, func: Callable[[Job], Any]) -> Job:
        with self._lock:
            self.busy_error()
            jid = f"{kind}-{time.strftime('%H%M%S')}-{len(self.order) + 1}"
            folder = self.root / jid
            folder.mkdir(parents=True, exist_ok=True)
            job = Job(jid, kind, what, folder)
            self.jobs[jid] = job
            self.order.append(jid)
        job.echo(f"{time.strftime('%Y-%m-%d %H:%M:%S')} start: {what}")

        def body():
            with cancel.active(job.token):
                try:
                    job.result = func(job)
                    job.state = "cancelled" if job.token.cancelled else "done"
                except Exception as e:                   # the job's own failure, in words
                    job.state = "cancelled" if job.token.cancelled else "failed"
                    job.error = "cancelled" if job.token.cancelled else f"{type(e).__name__}: {e}"
            job.ended = time.time()
            job.echo(f"{time.strftime('%Y-%m-%d %H:%M:%S')} end: {job.state}"
                     + (f" ({job.error})" if job.error else ""))
            try:
                (job.folder / "result.json").write_text(json.dumps(
                    {**job.status(), "result": _jsonable(job.result)}, indent=1, default=str))
            except OSError:
                pass
            if self.on_end:
                try:
                    self.on_end(job)
                except Exception:
                    pass

        job.thread = threading.Thread(target=body, daemon=True, name=jid)
        job.thread.start()
        self._prune()
        return job

    def get(self, jid: str = "") -> Job:
        if not jid:
            if not self.order:
                raise ToolError("no job has been started in this session")
            return self.jobs[self.order[-1]]
        if jid not in self.jobs:
            raise ToolError(f"no job '{jid}' in this session (jobs: {', '.join(self.order) or 'none'})")
        return self.jobs[jid]

    def wait(self, job: Job, seconds: float) -> bool:
        if job.thread:
            job.thread.join(max(0.0, seconds))
        return job.state != "running"

    def cancel(self, job: Job) -> None:
        if job.state == "running":
            job.token.cancel()
            job.echo("cancel requested")

    def shutdown(self) -> None:
        """The client went away: stop what runs."""
        j = self.running()
        if j:
            self.cancel(j)
            self.wait(j, 10)

    def _prune(self) -> None:
        if not self.root.is_dir():
            return
        dirs = sorted((d for d in self.root.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
        for d in dirs[:-KEEP]:
            if d.name not in self.jobs or self.jobs[d.name].state != "running":
                shutil.rmtree(d, ignore_errors=True)


def _jsonable(result: Any) -> Any:
    """A job's result without its images (result.json keeps the numbers)."""
    if isinstance(result, list) and result and all(isinstance(c, dict) and "type" in c for c in result):
        return [c.get("text") for c in result if c.get("type") == "text"]
    return result
