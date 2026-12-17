"""Verbose mode (FOSSEDALAB_VERBOSE=1, or "fossedalab --verbose"): say on stderr
what starts and when, on the same clock as fossedalab-run (FOSSEDALAB_T0), so a
slow start shows where its time goes. Never on stdout ("fossedalab mcp" uses it)."""
from __future__ import annotations

import os
import sys
import time


def on() -> bool:
    return bool(os.environ.get("FOSSEDALAB_VERBOSE"))


def note(msg: str) -> None:
    if not on():
        return
    try:
        t0 = float(os.environ.get("FOSSEDALAB_T0") or 0)
    except ValueError:
        t0 = 0
    when = f"{time.time() - t0:.1f}s" if t0 else "-"
    print(f"fossedalab: [{when}] {msg}", file=sys.stderr, flush=True)


def mainloop(root, what: str = "the window") -> None:
    """root.mainloop(), saying when the first window is on the screen."""
    if on():
        root.after_idle(lambda: note(f"{what} is up"))
    root.mainloop()
