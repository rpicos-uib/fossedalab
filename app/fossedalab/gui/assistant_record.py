"""The record of the AI assistant's work (mcp/record.py), read-only.

The supervisor shows it under a student's notes; the Library Manager opens it
from Help > Assistant record, so students see exactly what their teacher sees.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from ..mcp import record
from . import style


class RecordView(ttk.Frame):
    """A read-only text with the record grouped by session, and a one-line header."""

    def __init__(self, master, height: int = 12):
        super().__init__(master)
        self.head = ttk.Label(self, style="Muted.TLabel")
        self.head.pack(fill="x", pady=(0, 4))
        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        self.text = tk.Text(box, height=height, wrap="none", font=style.MONO)
        ys = ttk.Scrollbar(box, orient="vertical", command=self.text.yview)
        xs = ttk.Scrollbar(box, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.tag_configure("session", foreground=style.ACCENT)
        self.text.tag_configure("bad", foreground=style.FAIL)
        self.text.configure(state="disabled")

    def show(self, ws_root: Path | None, changed: list[str] | None = None, head: str = "") -> None:
        events = record.read(record.log_path(ws_root)) if ws_root else []
        s = record.summary(events)
        if not head:
            head = (f"{s['sessions']} session(s), last {s['last']}: {s['runs']} run(s), "
                    f"{s['changes']} change(s), {s['notes']} note(s)" if events else "No record.")
        if changed:
            head += f"   Record changed (found {', '.join(changed)}): parts of it were edited or deleted."
        self.head.configure(text=head, foreground=style.FAIL if changed else "")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for line in record.format_text(events).splitlines():
            tag = ("session",) if line.startswith("===") else ("bad",) if ("-> error" in line
                                                                            or "NOT met" in line) else ()
            self.text.insert("end", line + "\n", tag)
        self.text.configure(state="disabled")


def status_line(ws_root: Path) -> str:
    """The Library Manager's status-bar note ('' when there is no record)."""

    p = record.log_path(ws_root)
    if not p.is_file():
        return ""
    col = record.column(record.read(p))
    return f"AI assistant record: {col} (Help > Assistant record)" if col else ""


def open_window(master, ws_root: Path, student: bool) -> tk.Toplevel:
    w = tk.Toplevel(master)
    w.title("FOSSEDAlab: assistant record")
    w.geometry("900x520")
    style.apply(w)
    top = ttk.Frame(w, padding=8)
    top.pack(fill="x")
    ttk.Label(top, text=("What the AI assistant did in this workspace, through FOSSEDAlab's MCP server. "
                         + ("Your teacher sees exactly this in the supervisor. " if student else "")
                         + "It holds tools and runs, never your conversation."),
              wraplength=860, justify="left").pack(side="left", fill="x", expand=True)
    view = RecordView(w, height=20)
    view.pack(fill="both", expand=True, padx=8, pady=(0, 4))
    bar = ttk.Frame(w, padding=8)
    bar.pack(fill="x")
    ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")
    ttk.Button(bar, text="Refresh", command=lambda: view.show(ws_root)).pack(side="right", padx=6)
    ttk.Label(bar, text=str(record.LOG), style="Muted.TLabel").pack(side="left")
    view.show(ws_root)
    w.view = view
    return w
