"""Help > PDKs: the PDKs FOSSEDAlab knows, and what works with each.

Each row shows the result of that PDK's last self-test (fossedalab selftest
--pdk NAME, saved in ~/.cache/fossedalab/selftest/<pdk>.json); "Test" runs it
again and shows its output.
"""

from __future__ import annotations

import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk

from .. import pdks, selftest
from . import style

COLUMNS = [("sim", "Sim."), ("corners", "Corners"), ("mc", "MC"),
           ("drc", "DRC"), ("lvs", "LVS"), ("pex", "PEX"), ("post", "Post-layout")]
MARK = {True: "✔", False: "✘", None: "–"}


class PdksWindow(tk.Toplevel):
    def __init__(self, master, current: str = ""):
        super().__init__(master)
        self.title("PDKs")
        self.geometry("1120x520")
        self.current = current
        top = ttk.Frame(self, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        ttk.Label(top, text="The PDKs FOSSEDAlab knows (in bold, this workspace's). A workspace uses one, chosen "
                  "when it is created (File > New workspace). The marks are each PDK's last self-test: an "
                  "inverter through every flow (– : not set up for that PDK).", wraplength=1080,
                  justify="left").pack(anchor="w")
        cols = ["title", "tested"] + [k for k, _ in COLUMNS]
        self.tree = ttk.Treeview(self, columns=cols, show="tree headings", height=6, selectmode="browse")
        self.tree.heading("#0", text="PDK")
        self.tree.column("#0", width=150, stretch=False)
        self.tree.heading("title", text="Process")
        self.tree.column("title", width=340)
        self.tree.heading("tested", text="Last test")
        self.tree.column("tested", width=150, anchor="center", stretch=False)
        for k, label in COLUMNS:
            self.tree.heading(k, text=label)
            self.tree.column(k, width={"post": 92, "corners": 72}.get(k, 60), anchor="center", stretch=False)
        self.tree.tag_configure("missing", foreground=style.MUTED)
        self.tree.tag_configure("current", font=("TkDefaultFont", 10, "bold"))
        self.tree.pack(fill="x", padx=10)
        bar = ttk.Frame(self, padding=(10, 6))
        bar.pack(fill="x")
        self.test_btn = ttk.Button(bar, text="Test the selected PDK", command=self.run_test)
        self.test_btn.pack(side="left")
        self.status = ttk.Label(bar, text="", style="Muted.TLabel")
        self.status.pack(side="left", padx=10)
        self.log = tk.Text(self, height=12, wrap="none", font=style.MONO)
        self.log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.queue: queue.Queue = queue.Queue()
        self.proc: subprocess.Popen | None = None
        self.fill()
        self.protocol("WM_DELETE_WINDOW", self.close)

    def fill(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for name in pdks.names():
            try:
                p = pdks.get(name)
            except (KeyError, ValueError) as e:
                self.tree.insert("", "end", iid=name, text=name, values=(f"error: {e}",), tags=("missing",))
                continue
            if not p.root.is_dir():
                self.tree.insert("", "end", iid=name, text=name, values=(p.title, "not installed"),
                                 tags=("missing",))
                continue
            last = selftest.last_result(name)
            marks = [MARK[(last or {}).get("parts", {}).get(k)] for k, _ in COLUMNS]
            when = last["time"][:16].replace("T", " ") if last else "never"
            self.tree.insert("", "end", iid=name, text=name, values=(p.title, when, *marks),
                             tags=("current",) if name == self.current else ())
        if self.current in self.tree.get_children():
            self.tree.selection_set(self.current)

    # --- running a self-test --------------------------------------------------------

    def run_test(self) -> None:
        sel = self.tree.selection()
        if not sel or self.proc is not None:
            return
        name = sel[0]
        self.log.delete("1.0", "end")
        self.status.configure(text=f"testing {name} (a few minutes)...")
        self.test_btn.state(["disabled"])
        self.proc = subprocess.Popen([sys.executable, "-m", "fossedalab", "selftest", "--pdk", name],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     stdin=subprocess.DEVNULL, errors="replace")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.after(200, self._poll)

    def _reader(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            self.queue.put(line)
        proc.wait()
        self.queue.put(None)

    def _poll(self) -> None:
        done = False
        try:
            while True:
                line = self.queue.get_nowait()
                if line is None:
                    done = True
                    break
                self.log.insert("end", line)
                self.log.see("end")
        except queue.Empty:
            pass
        if done:
            rc = self.proc.returncode if self.proc else 1
            self.proc = None
            self.test_btn.state(["!disabled"])
            self.status.configure(text="all passed" if rc == 0 else "some checks failed (see above)")
            self.fill()
        else:
            self.after(200, self._poll)

    def close(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
        self.destroy()
