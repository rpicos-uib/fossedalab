"""Roster: every student at a glance, with private notes per student.

Reads the students' workspaces through the group ACLs set at install
(read-only); writes only to the supervisor's own workspace
(<ws>/.fossedalab/supervisor/notes/<user>.txt, and <user>.assistant.json: the size
and hash of the part of the student's assistant record seen last, so that a record
cut short or edited shows as "record changed").
"""

from __future__ import annotations

import csv
import os
import queue
import threading
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from .. import config
from ..mcp import record
from ..workspace import Workspace, fmt_time
from . import sorting, style
from .assistant_record import RecordView


@dataclass
class StudentRow:
    user: str
    state: str
    libs: int = 0
    cells: int = 0
    last: float = 0.0
    sim: str = ""
    drc: str = ""
    lvs: str = ""
    pex: str = ""
    assistant: str = ""
    changed: list = field(default_factory=list)     # dates the assistant record was found changed


def assistant_state(notes_dir: Path, user: str) -> Path:
    return notes_dir / f"{user}.assistant.json"


def scan_assistant(row: StudentRow, ws_root: Path, notes_dir: Path | None) -> None:
    log = record.log_path(ws_root)
    row.assistant = record.column(record.read(log))
    if notes_dir is not None and (log.exists() or assistant_state(notes_dir, row.user).exists()):
        row.changed = record.check_seen(log, assistant_state(notes_dir, row.user))
    if row.changed:
        row.assistant = "record changed" + (f"; {row.assistant}" if row.assistant else "")


def scan_student(user: str, home: Path, course: str = "", notes_dir: Path | None = None) -> StudentRow:
    ws = Workspace(config.student_workspace(course, home), readonly=True)
    row = _scan(user, ws)
    if row.state not in ("no workspace", "no access"):
        try:
            scan_assistant(row, ws.root, notes_dir)
        except OSError:
            pass
    return row


def _scan(user: str, ws: Workspace) -> StudentRow:
    if not ws.root.exists():
        return StudentRow(user, "no workspace")
    if not os.access(ws.root, os.R_OK | os.X_OK):
        return StudentRow(user, "no access")
    if not ws.lib_file.is_file():
        return StudentRow(user, "empty")
    row = StudentRow(user, "ok")
    counts = {f: [0, 0] for f in ("sim", "drc", "lvs", "pex")}   # [pass, total]
    try:
        libs = ws.own_libraries()
        row.libs = len(libs)
        for lib in libs:
            for cell in ws.cells(lib):
                row.cells += 1
                for flow, r in ws.status(lib.name, cell).results.items():
                    if flow in counts:
                        counts[flow][1] += 1
                        counts[flow][0] += r.get("status") == "pass"
        row.last = ws.last_modified()
    except OSError:
        row.state = "partial access"
    for f, (ok, total) in counts.items():
        setattr(row, f, f"{ok}/{total}" if total else "")
    return row


class RosterWindow(tk.Toplevel):
    COLS = (("state", "Workspace", 110), ("libs", "Libs", 50), ("cells", "Cells", 55),
            ("last", "Last change", 130), ("sim", "Sim ok", 65), ("drc", "DRC ok", 65),
            ("lvs", "LVS ok", 65), ("pex", "PEX ok", 65), ("assistant", "Assistant", 200),
            ("note", "Notes", 190))

    def __init__(self, master, my_ws: Workspace, on_open: Callable[[str], None], course: str = ""):
        super().__init__(master)
        self.my_ws, self.on_open, self.course = my_ws, on_open, course
        self.notes_dir = my_ws.root / ".fossedalab" / "supervisor" / "notes" / course if course else \
            my_ws.root / ".fossedalab" / "supervisor" / "notes"
        self.rows: list[StudentRow] = []
        self.title(f"FOSSEDAlab roster: {course}" if course else "FOSSEDAlab roster")
        self.geometry("1240x660")
        style.apply(self)

        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ttk.Label(bar, text=f"Students of course {course}" if course else
                  f"Students in group '{config.STUDENT_GROUP}'", style="Head.TLabel").pack(side="left")
        ttk.Button(bar, text="Export CSV...", command=self.export).pack(side="right")
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right", padx=6)

        frame = ttk.Frame(self, padding=(8, 0, 8, 0))
        frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(frame, columns=[c for c, _, _ in self.COLS], selectmode="browse")
        self.tree.heading("#0", text="Student")
        self.tree.column("#0", width=120)
        for c, t, w in self.COLS:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c in ("note", "state", "last", "assistant") else "center")
        ys = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")
        self.tree.tag_configure("bad", foreground=style.FAIL)
        self.tree.tag_configure("idle", foreground=style.MUTED)
        self.tree.bind("<Double-1>", lambda e: self.open_selected())
        self.sorter = sorting.Sorter(self.tree)

        nb = ttk.Frame(self, padding=8)
        nb.pack(fill="x")
        ttk.Button(nb, text="Open workspace", style="Accent.TButton",
                   command=self.open_selected).pack(side="left")
        tabs = ttk.Notebook(self)
        tabs.pack(fill="x", padx=8, pady=(0, 8))
        notes = ttk.Frame(tabs, padding=6)
        tabs.add(notes, text="Notes")
        nh = ttk.Frame(notes)
        nh.pack(fill="x")
        ttk.Label(nh, text="Notes on the selected student (only you see them):",
                  style="Muted.TLabel").pack(side="left")
        ttk.Button(nh, text="Save notes", command=self.save_note).pack(side="right")
        self.note = tk.Text(notes, height=7, wrap="word")
        self.note.pack(fill="x", pady=(4, 0))
        self.record = RecordView(tabs, height=8)
        self.record.configure(padding=6)
        tabs.add(self.record, text="Assistant record")
        self.tabs = tabs
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.select())
        self.refresh()

    def _note_path(self, user: str) -> Path:
        return self.notes_dir / f"{user}.txt"

    def refresh(self) -> None:
        roster = config.roster(self.course or None)
        if not roster:
            messagebox.showinfo("FOSSEDAlab", (f"Course {self.course} has no students yet (Courses > Students)."
                                            if self.course else
                                            f"No students found in group '{config.STUDENT_GROUP}'.\n"
                                            "Start the supervisor with the fossedalab-supervisor command."),
                                parent=self)
        self.tree.delete(*self.tree.get_children())
        self.tree.insert("", "end", iid="__loading", text="scanning...")

        # Tk may only be touched from its own thread: the scan reports
        # through a queue that _poll() reads.
        results: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: results.put([scan_student(u, h, self.course, self.notes_dir)
                                                     for u, h in roster]),
                         daemon=True).start()
        self._poll(results)

    def _poll(self, results: queue.Queue) -> None:
        try:
            rows = results.get_nowait()
        except queue.Empty:
            if self.winfo_exists():
                self.after(100, self._poll, results)
            return
        self._show(rows)

    def _show(self, rows: list[StudentRow]) -> None:
        self.rows = rows
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            note = ""
            p = self._note_path(r.user)
            if p.is_file():
                note = p.read_text(errors="replace").strip().splitlines()[0:1]
                note = note[0] if note else ""
            tag = "bad" if r.state in ("no access", "partial access") or r.changed else \
                ("idle" if r.state != "ok" else "")
            self.tree.insert("", "end", iid=r.user, text=r.user, tags=(tag,) if tag else (),
                             values=(r.state, r.libs or "", r.cells or "", fmt_time(r.last),
                                     r.sim, r.drc, r.lvs, r.pex, r.assistant, note))
        self.sorter.apply()

    def selected(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel and sel[0] != "__loading" else None

    def open_selected(self) -> None:
        user = self.selected()
        if user:
            self.on_open(user)

    def select(self) -> None:
        self.load_note()
        self.load_record()

    def load_record(self) -> None:
        user = self.selected()
        row = next((r for r in self.rows if r.user == user), None)
        if row is None:
            self.record.show(None, head="Select a student.")
            return
        home = dict(config.roster(self.course or None)).get(user)
        ws_root = config.student_workspace(self.course, home) if home else None
        self.record.show(ws_root, row.changed)

    def load_note(self) -> None:
        self.note.delete("1.0", "end")
        user = self.selected()
        if user and self._note_path(user).is_file():
            self.note.insert("1.0", self._note_path(user).read_text(errors="replace"))

    def save_note(self) -> None:
        user = self.selected()
        if not user:
            return
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self._note_path(user).write_text(self.note.get("1.0", "end").rstrip() + "\n")
        first = self.note.get("1.0", "2.0").strip()
        self.tree.set(user, "note", first)

    def export(self) -> None:
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv",
                                            initialfile="fossedalab_roster.csv")
        if not path:
            return
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["user", "workspace", "libraries", "cells", "last_change",
                        "sim_ok", "drc_ok", "lvs_ok", "pex_ok", "assistant"])
            for r in self.rows:
                w.writerow([r.user, r.state, r.libs, r.cells, fmt_time(r.last),
                            r.sim, r.drc, r.lvs, r.pex, r.assistant])
