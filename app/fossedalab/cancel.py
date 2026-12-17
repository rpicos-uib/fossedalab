"""Stopping a running job from another thread.

The MCP server (mcp/jobs.py) runs one job at a time and makes a Token active
while it runs. ``flows.run`` and ``simenv._run_job`` register the processes
they start with the active token (each in its own process group), and start
nothing once it is cancelled; ``cancel()`` kills the running ones. With no
active token (the GUI, the CLI) nothing changes.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager

_active: "Token | None" = None


class Token:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._procs: set[subprocess.Popen] = set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def add(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs.add(proc)
        if self.cancelled:              # cancelled while it was starting
            _kill(proc)

    def discard(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs.discard(proc)

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            _kill(p)


def _kill(p: subprocess.Popen) -> None:
    """SIGTERM to the process's group, SIGKILL if it is still there after 3 s."""

    def group(sig):
        try:
            os.killpg(p.pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                p.send_signal(sig)
            except ProcessLookupError:
                pass

    if p.poll() is not None:
        return
    group(signal.SIGTERM)

    def later():
        time.sleep(3)
        if p.poll() is None:
            group(signal.SIGKILL)
    threading.Thread(target=later, daemon=True).start()


def current() -> Token | None:
    return _active


@contextmanager
def active(token: Token):
    global _active
    _active = token
    try:
        yield token
    finally:
        _active = None
