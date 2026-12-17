"""Project window: the steps of a project (testbench, setup, analysis, and
the inputs each takes from earlier steps), running them in order, and the
results of all of them in one table. See project.py.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from .. import flows, simenv, tools
from .. import project as pj
from ..workspace import Workspace
from . import style
from .fitimage import FitImage
from .sorting import Sorter

MODES = [  # how an input takes an earlier step's output
    ("each", "the same corner / Monte Carlo run"),
    ("corner", "one corner of it"),
    ("mean", "its mean"), ("std", "its standard deviation (σ)"),
    ("min", "its minimum"), ("max", "its maximum"),
    ("value", "its value (nominal step)"),
]


def _testbenches(ws: Workspace, lib: str) -> list[str]:
    try:
        return [c for c in ws.cells(lib) if ws.view_path(lib, c, "schematic").is_file()]
    except (KeyError, OSError, ValueError):
        return []


def _setup_of(ws: Workspace, step: pj.Step) -> simenv.Setup | None:
    try:
        return simenv.Setup.load(ws, step.lib, step.cell, step.setup)
    except (flows.FlowError, OSError, ValueError, TypeError):
        return None



def _scrollbars(box, w) -> None:
    """Put ``w`` in ``box`` with a vertical scroll bar on its right and a horizontal one below."""
    ys = ttk.Scrollbar(box, orient="vertical", command=w.yview)
    xs = ttk.Scrollbar(box, orient="horizontal", command=w.xview)
    w.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
    w.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    xs.grid(row=1, column=0, sticky="we")
    box.rowconfigure(0, weight=1)
    box.columnconfigure(0, weight=1)

class InputDialog(tk.Toplevel):
    """One input of a step: a design variable and where its value comes from."""

    def __init__(self, master, ws: Workspace, project: pj.Project, step: pj.Step, variables: list[str],
                 var: str = "", expr: str = ""):
        super().__init__(master)
        self.title("Input of step " + step.name)
        self.transient(master)
        self.ws, self.project, self.step = ws, project, step
        self.result: tuple[str, str] | None = None
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        others = [s for s in project.steps if s.name != step.name]
        self.var = tk.StringVar(value=var or (variables[0] if variables else ""))
        self.src = tk.StringVar(value=others[0].name if others else "")
        self.out = tk.StringVar()
        self.mode = tk.StringVar(value=MODES[0][1])
        self.corner = tk.StringVar()
        self.expr = tk.StringVar(value=expr)
        rows = (("Design variable of " + step.cell, ttk.Combobox(body, textvariable=self.var, values=variables,
                                                                   width=28)),
                ("takes from step", ttk.Combobox(body, textvariable=self.src, state="readonly", width=28,
                                                 values=[s.name for s in others])),
                ("output", ttk.Combobox(body, textvariable=self.out, width=28)),
                ("as", ttk.Combobox(body, textvariable=self.mode, state="readonly", width=40,
                                    values=[m[1] for m in MODES])),
                ("corner", ttk.Combobox(body, textvariable=self.corner, width=28)))
        self.widgets = {}
        for i, (label, w) in enumerate(rows):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 8))
            w.grid(row=i, column=1, sticky="we")
            self.widgets[label] = w
        ttk.Label(body, text="Expression").grid(row=6, column=0, sticky="w", pady=(12, 3))
        ttk.Entry(body, textvariable=self.expr, width=44, font=style.MONO).grid(row=6, column=1, sticky="we",
                                                                               pady=(12, 3))
        ttk.Label(body, style="Muted.TLabel", wraplength=460, justify="left", text=(
            "Built from the choices above; you may edit it, e.g. -offset.vos or offset.vos*2. "
            "Values are in SPICE units (V, A, Hz), as ngspice prints them. Functions: mean, std, min, max, "
            "median of a step's output; abs, sqrt, exp, log, log10.")).grid(row=7, column=0, columnspan=2,
                                                                         sticky="w")
        bar = ttk.Frame(body)
        bar.grid(row=8, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="OK", style="Accent.TButton", command=self._ok).pack(side="right", padx=6)
        self.widgets["takes from step"].bind("<<ComboboxSelected>>", lambda e: self._source_changed())
        for k in ("output", "as", "corner"):
            self.widgets[k].bind("<<ComboboxSelected>>", lambda e: (self._mode_changed(), self._build_expr()))
        self.widgets["output"].bind("<KeyRelease>", lambda e: self._build_expr())
        self._from_expr(expr)
        self._source_changed(keep_expr=bool(expr))
        self._mode_changed()
        style.apply(self)
        self.grab_set()
        self.wait_window()

    def _from_expr(self, expr: str) -> None:
        """Set the choices from an existing input's expression, when it is a simple one."""

        import re
        m = re.fullmatch(r"\s*(?:(\w+)\(\s*)?(\w+)\.(\w+)(?:\[\s*\"?([^\]\"]+)\"?\s*\])?\s*\)?\s*", expr or "")
        if not m or (m.group(1) and not expr.strip().endswith(")")):
            return
        fn, src, out, corner = m.groups()
        if src not in [s.name for s in self.project.steps]:
            return
        self.src.set(src)
        self.out.set(out)
        if fn in ("mean", "std", "min", "max"):
            self.mode.set(dict(MODES)[fn])
        elif corner:
            self.mode.set(dict(MODES)["corner"])
            self.corner.set(corner)
        elif not fn:
            kind = self.project.step(src).analysis
            self.mode.set(dict(MODES)["value" if kind == "nominal" else "each"])

    def _mode_changed(self) -> None:
        corner = next((k for k, v in MODES if v == self.mode.get()), "") == "corner"
        self.widgets["corner"].configure(state="normal" if corner else "disabled")

    def _source_changed(self, keep_expr: bool = False) -> None:
        try:
            src = self.project.step(self.src.get())
        except pj.ProjectError:
            return
        setup = _setup_of(self.ws, src)
        outs = [o.name for o in setup.outputs] if setup else []
        self.widgets["output"].configure(values=outs)
        if outs and self.out.get() not in outs and not keep_expr:
            self.out.set(outs[0])
        corners = [c.name for c in setup.corners if c.enabled] if setup else []
        self.widgets["corner"].configure(values=corners)
        if corners and self.corner.get() not in corners:
            self.corner.set("tt_27C" if "tt_27C" in corners else corners[0])
        # a sensible default for how to take it
        if src.analysis == "nominal":
            mode = "value"
        elif src.analysis == self.step.analysis:
            mode = "each"
        else:
            mode = "corner" if src.analysis == "corners" else "mean"
        if not keep_expr:
            self.mode.set(dict(MODES)[mode])
            self._mode_changed()
            self._build_expr()

    def _build_expr(self) -> None:
        mode = next((k for k, v in MODES if v == self.mode.get()), "each")
        ref = f"{self.src.get()}.{self.out.get()}"
        if mode in ("each", "value"):
            e = ref
        elif mode == "corner":
            c = self.corner.get()
            e = f"{ref}[{c}]" if c.isidentifier() else f'{ref}["{c}"]'
        else:
            e = f"{mode}({ref})"
        self.expr.set(e)

    def _ok(self) -> None:
        var, expr = self.var.get().strip(), self.expr.get().strip()
        if not var or not expr:
            messagebox.showerror("FOSSEDAlab", "Choose a variable and where its value comes from.", parent=self)
            return
        try:
            pj._refs(expr)
        except pj.ProjectError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        self.result = (var, expr)
        self.destroy()


class StepDialog(tk.Toplevel):
    """A step: name, testbench, setup, analysis, inputs."""

    def __init__(self, master, ws: Workspace, project: pj.Project, step: pj.Step, new: bool = False):
        super().__init__(master)
        self.title("New step" if new else f"Step {step.name}")
        self.transient(master)
        self.ws, self.project = ws, project
        self.step = pj.Step(**{**step.__dict__, "inputs": dict(step.inputs)})
        self.orig_name = step.name if not new else None
        self.result: pj.Step | None = None
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        libs = [l.name for l in ws.libraries()]
        self.name = tk.StringVar(value=step.name)
        self.lib = tk.StringVar(value=step.lib)
        self.cell = tk.StringVar(value=step.cell)
        self.setup = tk.StringVar(value=step.setup or "(default)")
        self.analysis = tk.StringVar(value=pj.KIND_LABEL.get(step.analysis, step.analysis))
        self.enabled = tk.BooleanVar(value=step.enabled)
        self.note = tk.StringVar(value=step.note)
        self.lib_box = ttk.Combobox(body, textvariable=self.lib, values=libs, state="readonly", width=30)
        self.cell_box = ttk.Combobox(body, textvariable=self.cell, state="readonly", width=30)
        self.setup_box = ttk.Combobox(body, textvariable=self.setup, state="readonly", width=30)
        rows = (("Step name", ttk.Entry(body, textvariable=self.name, width=32)),
                ("Library", self.lib_box), ("Testbench", self.cell_box), ("Setup", self.setup_box),
                ("Analysis", ttk.Combobox(body, textvariable=self.analysis, state="readonly", width=30,
                                          values=[pj.KIND_LABEL[k] for k in pj.KINDS])),
                ("Note", ttk.Entry(body, textvariable=self.note, width=50)),
                ("", ttk.Checkbutton(body, text="Enabled (a disabled step keeps its last results)",
                                     variable=self.enabled)))
        for i, (label, w) in enumerate(rows):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 8))
            w.grid(row=i, column=1, sticky="w")
        ttk.Label(body, text="Inputs: design variables set from earlier steps",
                  style="Head.TLabel").grid(row=10, column=0, columnspan=2, sticky="w", pady=(14, 2))
        self.tree = ttk.Treeview(body, columns=("expr",), height=5, selectmode="browse")
        self.tree.heading("#0", text="Variable")
        self.tree.heading("expr", text="Value (expression)")
        self.tree.column("#0", width=150)
        self.tree.column("expr", width=360)
        self.tree.grid(row=11, column=0, columnspan=2, sticky="nsew")
        self.tree.bind("<Double-1>", lambda e: self._edit_input())
        bar = ttk.Frame(body)
        bar.grid(row=12, column=0, columnspan=2, sticky="w", pady=4)
        for text, cmd in (("Add input...", self._add_input), ("Edit...", self._edit_input),
                          ("Remove", self._del_input)):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 6))
        bar = ttk.Frame(body)
        bar.grid(row=13, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="OK", style="Accent.TButton", command=self._ok).pack(side="right", padx=6)
        self.lib_box.bind("<<ComboboxSelected>>", lambda e: self._lib_changed())
        self.cell_box.bind("<<ComboboxSelected>>", lambda e: self._cell_changed())
        self._lib_changed(keep=True)
        self._fill_inputs()
        style.apply(self)
        self.grab_set()
        self.wait_window()

    def _lib_changed(self, keep: bool = False) -> None:
        tbs = _testbenches(self.ws, self.lib.get())
        self.cell_box.configure(values=tbs)
        if not keep or self.cell.get() not in tbs:
            self.cell.set(next((t for t in tbs if t.startswith("tb")), tbs[0] if tbs else ""))
        self._cell_changed(keep=keep)

    def _cell_changed(self, keep: bool = False) -> None:
        names = ["(default)" if not n else n for n in
                 (simenv.Setup.names(self.ws, self.lib.get(), self.cell.get()) if self.cell.get() else [""])]
        self.setup_box.configure(values=names)
        if not keep or self.setup.get() not in names:
            self.setup.set(names[0])
        if not keep and (not self.name.get() or self.name.get().startswith("step")):
            base = self.cell.get().removeprefix("tb_").removeprefix("opamp_") or "step"
            self.name.set(self.project.new_step_name(base))

    def _read(self) -> pj.Step:
        s = self.step
        s.name, s.lib, s.cell = self.name.get().strip(), self.lib.get(), self.cell.get()
        s.setup = "" if self.setup.get() == "(default)" else self.setup.get()
        s.analysis = next((k for k, v in pj.KIND_LABEL.items() if v == self.analysis.get()), "corners")
        s.enabled, s.note = self.enabled.get(), self.note.get().strip()
        return s

    def _fill_inputs(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for var, expr in self.step.inputs.items():
            self.tree.insert("", "end", iid=var, text=var, values=(expr,))

    def _variables(self) -> list[str]:
        setup = _setup_of(self.ws, self._read())
        return list(setup.variables) if setup else []

    def _add_input(self, var: str = "", expr: str = "") -> None:
        s = self._read()
        if len([x for x in self.project.steps if x.name != (self.orig_name or s.name)]) == 0:
            messagebox.showinfo("FOSSEDAlab", "Add first the step whose results this one uses.", parent=self)
            return
        d = InputDialog(self, self.ws, self.project, s, self._variables(), var, expr)
        if d.result:
            if var and var != d.result[0]:
                self.step.inputs.pop(var, None)
            self.step.inputs[d.result[0]] = d.result[1]
            self._fill_inputs()

    def _edit_input(self) -> None:
        sel = self.tree.selection()
        if sel:
            self._add_input(sel[0], self.step.inputs[sel[0]])

    def _del_input(self) -> None:
        for v in self.tree.selection():
            self.step.inputs.pop(v, None)
        self._fill_inputs()

    def _ok(self) -> None:
        s = self._read()
        try:
            pj.check_name(s.name, "step name")
        except pj.ProjectError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        if s.name != self.orig_name and s.name in [x.name for x in self.project.steps]:
            messagebox.showerror("FOSSEDAlab", f"There is already a step called {s.name}.", parent=self)
            return
        if not s.cell:
            messagebox.showerror("FOSSEDAlab", "Choose a testbench.", parent=self)
            return
        self.result = s
        self.destroy()


class ProjectWindow(tk.Toplevel):
    def __init__(self, master, ws: Workspace, name: str = "", open_simenv=None):
        super().__init__(master)
        self.ws = ws
        self.open_simenv = open_simenv
        self.project: pj.Project | None = None
        self.results: dict[str, pj.StepResult] = {}
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.stop_flag = False
        self.images: list[tk.PhotoImage] = []
        self.dirty = False
        self.title("Projects")
        self.geometry("1400x1060")
        style.apply(self)
        self._build()
        self._fill_projects(name)
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self.close)

    # --- layout ------------------------------------------------------------------------

    def _build(self) -> None:
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Project", style="Banner.TLabel").pack(side="left")
        self.name_var = tk.StringVar()
        self.name_box = ttk.Combobox(top, textvariable=self.name_var, width=22, state="readonly")
        self.name_box.pack(side="left", padx=8)
        self.name_box.bind("<<ComboboxSelected>>", lambda e: self.load(self.name_var.get()))
        ro = "disabled" if self.ws.readonly else "normal"
        for text, cmd in (("New...", self.new), ("Save", self.save), ("Copy as...", self.copy_as),
                          ("Delete", self.delete)):
            ttk.Button(top, text=text, command=cmd, state=ro).pack(side="left", padx=(0, 6))
        if self.ws.readonly:
            ttk.Label(top, text="READ ONLY: runs go to your own workspace", style="RO.TLabel").pack(
                side="right", padx=8)
        tf = ttk.Frame(self, padding=(8, 0))
        tf.pack(fill="x")
        ttk.Label(tf, text="Title").pack(side="left")
        self.title_var = tk.StringVar()
        ttk.Entry(tf, textvariable=self.title_var).pack(side="left", fill="x", expand=True, padx=8)
        self.title_var.trace_add("write", lambda *a: self._touch())
        self.desc = ttk.Label(self, style="Muted.TLabel", wraplength=1350, justify="left", padding=(8, 4))
        self.desc.pack(fill="x")
        self.desc.bind("<Configure>", lambda e: self.desc.configure(wraplength=max(200, e.width - 20)))

        # status and progress at the bottom, packed before the panes: they never get squeezed out
        lf = ttk.Frame(self, padding=8)
        lf.pack(fill="x", side="bottom")
        self.progress = ttk.Progressbar(lf, mode="determinate")
        self.progress.pack(fill="x")
        self.status = ttk.Label(lf, style="Muted.TLabel", text="")
        self.status.pack(anchor="w")

        pw = ttk.PanedWindow(self, orient="vertical")
        pw.pack(fill="both", expand=True, padx=8)
        self.panes = pw
        # drag the divider under the steps to give them (or the results) more room; it then stays
        self._fit_key: tuple = ()
        self._user_sash = False
        pw.bind("<ButtonRelease-1>", lambda e: setattr(self, "_user_sash", True))

        # steps
        sf = ttk.Frame(pw)
        self.steps_frame = sf
        pw.add(sf, weight=0)          # as tall as its steps (see _fit_steps)
        ttk.Label(sf, text="Steps, in the order they run (a step runs after the ones whose results it uses)",
                  style="Head.TLabel").pack(anchor="w")
        cols = ("tb", "setup", "analysis", "inputs", "status")
        sbox = ttk.Frame(sf)
        self.steps = ttk.Treeview(sbox, columns=cols, height=7, selectmode="browse")
        for c, h, w, st in (("#0", "Step", 120, False), ("tb", "Testbench", 220, False),
                            ("setup", "Setup", 100, False), ("analysis", "Analysis", 110, False),
                            ("inputs", "Inputs", 300, True), ("status", "Last run", 220, False)):
            self.steps.heading(c, text=h)
            self.steps.column(c, width=w, stretch=st, anchor="w")
        self.steps.tag_configure("off", foreground=style.MUTED)
        self.steps.tag_configure("fail", foreground=style.FAIL)
        _scrollbars(sbox, self.steps)
        sbox.pack(fill="both", expand=True, pady=4)
        self.steps.bind("<Double-1>", lambda e: self.edit_step())
        self.steps.bind("<<TreeviewSelect>>", lambda e: self._step_selected())
        bar = ttk.Frame(sf)
        bar.pack(fill="x", side="bottom", before=sbox)     # before the list: it keeps its room
        self.edit_buttons = []
        for text, cmd in (("Add step...", self.add_step), ("Edit...", self.edit_step),
                          ("Remove", self.remove_step), ("Up", lambda: self.move(-1)),
                          ("Down", lambda: self.move(1))):
            b = ttk.Button(bar, text=text, command=cmd, state="disabled" if self.ws.readonly else "normal")
            b.pack(side="left", padx=(0, 6))
            self.edit_buttons.append(b)
        ttk.Button(bar, text="Simulation Environment...", command=self.step_simenv).pack(side="left", padx=(12, 0))
        self.force = tk.BooleanVar(value=False)
        self.run_btn = ttk.Button(bar, text="Run project", style="Accent.TButton", command=lambda: self.run())
        self.run_btn.pack(side="right")
        ttk.Button(bar, text="Run this step", command=self.run_step).pack(side="right", padx=6)
        ttk.Checkbutton(bar, text="also unchanged steps", variable=self.force).pack(side="right", padx=6)
        self.stop_btn = ttk.Button(bar, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="right")

        # results
        nb = ttk.Notebook(pw)
        pw.add(nb, weight=1)
        self.nb = nb
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="Results")
        rp = ttk.PanedWindow(f, orient="horizontal")
        rp.pack(fill="both", expand=True)
        left = ttk.Frame(rp)
        rp.add(left, weight=3)
        cols = ("output", "spec", "mean", "std", "min", "max", "pass")
        rbox = ttk.Frame(left)
        self.res = ttk.Treeview(rbox, columns=cols, height=10, selectmode="browse")
        for c, h, w, a in (("#0", "Step", 80, "w"), ("output", "Output", 185, "w"), ("spec", "Spec", 66, "e"),
                           ("mean", "Mean", 66, "e"), ("std", "σ", 60, "e"), ("min", "Min", 62, "e"),
                           ("max", "Max", 62, "e"), ("pass", "Pass", 56, "e")):
            self.res.heading(c, text=h)
            self.res.column(c, width=w, anchor=a, stretch=c == "output")
        self.res.tag_configure("fail", foreground=style.FAIL)
        self.res.tag_configure("pass", foreground=style.PASS)
        _scrollbars(rbox, self.res)
        rbox.pack(fill="both", expand=True)
        self.res.bind("<<TreeviewSelect>>", lambda e: self._show_chart())
        self.res_sorter = Sorter(self.res)
        rb = ttk.Frame(left)
        rb.pack(fill="x", pady=(4, 0), side="bottom", before=rbox)
        ttk.Button(rb, text="Waveforms...", command=self.open_waves).pack(side="left", padx=(0, 6))
        ttk.Button(rb, text="Open results.csv", command=self.open_csv).pack(side="left")
        ttk.Button(rb, text="Terminal in run folder", command=self.open_folder).pack(side="left", padx=6)
        self.chart = FitImage(rp)              # follows the window and the dividers
        rp.add(self.chart, weight=4)
        # the table gets the width its columns ask for, the chart the rest (the picture
        # no longer sets the pane's width: it fits whatever it gets)
        self.res_panes, self._res_left = rp, left
        self.after(150, self._place_chart_divider)

        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="Inputs given")
        ttk.Label(f, style="Muted.TLabel", text=(
            "The values the selected step received from earlier steps, run by run (SPICE units).")).pack(anchor="w")
        ibox = ttk.Frame(f)
        ibox.pack(fill="both", expand=True)
        self.inp = ttk.Treeview(ibox, show="headings", height=10)
        _scrollbars(ibox, self.inp)

        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="Log")
        self.log = tk.Text(f, height=10, font=style.MONO, wrap="none")
        _scrollbars(f, self.log)

        # the buttons stay visible: the dividers and the window cannot shrink past them
        self._steps_bar, self._res_bar, self._top_bar = bar, rb, top
        for w in (pw, rp):
            w.bind("<B1-Motion>", lambda e: self._clamp_dividers(), add="+")
            w.bind("<ButtonRelease-1>", lambda e: self._clamp_dividers(), add="+")
            w.bind("<Configure>", lambda e: self.after_idle(self._clamp_dividers), add="+")
        self.after(200, self._set_minsize)

    def _min_steps(self) -> int:
        """The steps pane's least height: its title, two rows and its buttons."""
        return self.steps_frame.winfo_children()[0].winfo_reqheight() + self._steps_bar.winfo_reqheight() + 80

    def _min_results(self) -> int:
        """The results pane's least height: its tabs, a few rows and its buttons."""
        return self._res_bar.winfo_reqheight() + 140

    def _clamp_dividers(self) -> None:
        if not self.winfo_exists():
            return
        total = self.panes.winfo_height()
        if total > 1:
            lo, hi = self._min_steps(), total - self._min_results()
            pos = self.panes.sashpos(0)
            new = max(lo, min(pos, hi)) if hi >= lo else lo
            if new != pos:
                self.panes.sashpos(0, new)
        width = self.res_panes.winfo_width()
        if width > 1:
            lo, hi = self._res_bar.winfo_reqwidth() + 8, width - 120
            pos = self.res_panes.sashpos(0)
            new = max(lo, min(pos, hi)) if hi >= lo else lo
            if new != pos:
                self.res_panes.sashpos(0, new)

    def _set_minsize(self) -> None:
        """The window cannot get narrower than its button rows, nor lower than its panes' least heights."""
        if not self.winfo_exists():
            return
        self.update_idletasks()
        w = max(self._top_bar.winfo_reqwidth(), self._steps_bar.winfo_reqwidth() + 16,
                self._res_bar.winfo_reqwidth() + 140) + 16
        fixed = sum(c.winfo_reqheight() for c in self.pack_slaves() if c is not self.panes and c is not self.desc)
        h = fixed + 60 + self._min_steps() + self._min_results() + 30
        self.minsize(w, h)

    # --- projects ----------------------------------------------------------------------

    def _fill_projects(self, select: str = "") -> None:
        names = pj.Project.names(self.ws)
        self.name_box.configure(values=names)
        if select in names:
            self.load(select)
        elif names:
            self.load(names[0])
        else:
            self.project = None
            self.name_var.set("")
            self._fill_steps()
            self.desc.configure(text="No project yet: New... creates one. A project runs several testbenches "
                                     "in order, each one using results of the ones before.")

    def load(self, name: str) -> None:
        if not self._ask_save():
            self.name_var.set(self.project.name if self.project else "")
            return
        try:
            self.project = pj.Project.load(self.ws, name)
        except pj.ProjectError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        self.name_var.set(name)
        self.title_var.set(self.project.title)
        self.desc.configure(text=self.project.description)
        self.title(f"Project {name}")
        self.results = pj.load_results(self.ws, self.project)
        self.dirty = False
        self._fill_steps()
        self._fill_results()

    def _touch(self) -> None:
        if self.project and self.title_var.get() != self.project.title:
            self.dirty = True

    def _ask_save(self) -> bool:
        if not self.dirty or not self.project or self.ws.readonly:
            return True
        a = messagebox.askyesnocancel("FOSSEDAlab", f"Save the changes to project {self.project.name}?", parent=self)
        if a is None:
            return False
        if a:
            self.save()
        return True

    def new(self) -> None:
        if not self._ask_save():
            return
        name = simpledialog.askstring("New project", "Project name (letters, digits, _):", parent=self)
        if not name:
            return
        try:
            pj.check_name(name, "project name")
        except pj.ProjectError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        if name in pj.Project.names(self.ws):
            messagebox.showerror("FOSSEDAlab", f"Project {name} exists.", parent=self)
            return
        pj.Project(name, title=name).save(self.ws)
        self._fill_projects(name)

    def save(self) -> None:
        if not self.project or self.ws.readonly:
            return
        self.project.title = self.title_var.get().strip()
        self.project.save(self.ws)
        self.dirty = False
        self._say(f"saved {pj.Project.path_of(self.ws, self.project.name)}")

    def copy_as(self) -> None:
        if not self.project:
            return
        name = simpledialog.askstring("Copy project", "New project name:", parent=self)
        if not name:
            return
        try:
            pj.check_name(name, "project name")
        except pj.ProjectError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        p = pj.Project(name, self.title_var.get(), self.project.description,
                       [pj.Step(**{**s.__dict__, "inputs": dict(s.inputs)}) for s in self.project.steps])
        p.save(self.ws)
        self.dirty = False
        self._fill_projects(name)

    def delete(self) -> None:
        if not self.project:
            return
        if not messagebox.askyesno("FOSSEDAlab", f"Delete project {self.project.name} and its results? "
                                   "(The testbenches are not touched.)", parent=self):
            return
        self.project.delete(self.ws)
        self.dirty = False
        self._fill_projects()

    def close(self) -> None:
        if self._ask_save():
            self.stop_flag = True
            self.destroy()

    # --- steps -------------------------------------------------------------------------

    def _fill_steps(self) -> None:
        t = self.steps
        sel = t.selection()
        t.delete(*t.get_children())
        if not self.project:
            return
        try:
            order = [s.name for s in self.project.order()]
        except pj.ProjectError:
            order = []
        for s in self.project.steps:
            r = self.results.get(s.name)
            status, tags = "never run", ()
            if r:
                bad = sum(1 for x in r.rs.results if not x.ok)
                n = len(r.rs.results)
                status = f"{n - bad}/{n} ok, " + simenv_time(r.rs.time)
                if bad:
                    tags = ("fail",)
            if not s.enabled:
                status, tags = "disabled; " + status, ("off",)
            n = order.index(s.name) + 1 if s.name in order else "?"
            t.insert("", "end", iid=s.name, text=f"{n}. {s.name}", tags=tags, values=(
                f"{s.lib}/{s.cell}", s.setup or "(default)", pj.KIND_LABEL.get(s.analysis, s.analysis),
                ", ".join(f"{v} = {e}" for v, e in s.inputs.items()) or "-", status))
        if sel and t.exists(sel[0]):
            t.selection_set(sel[0])
        self._fit_steps()
        probs = self.project.problems(self.ws)
        self.status.configure(text=("Problems: " + "; ".join(probs)) if probs else "", foreground=style.FAIL)

    def _fit_steps(self) -> None:
        """Show every step (up to 16) without scrolling; the results get the rest."""

        n = len(self.project.steps) if self.project else 0
        key = (self.project.name if self.project else "", n)
        if key == self._fit_key:
            return                          # a refresh: leave the divider where it is
        if key[0] != (self._fit_key[0] if self._fit_key else None):
            self._user_sash = False         # another project: fit it
        self._fit_key = key
        if self._user_sash:
            return                          # the person placed the divider: keep it
        self.steps.configure(height=max(4, min(n, 16)))
        # the sash can only be placed once the window has its size
        self.after(100, lambda: self.winfo_exists() and (
            self.panes.sashpos(0, self.steps_frame.winfo_reqheight()), self._clamp_dividers()))

    def _sel_step(self) -> pj.Step | None:
        sel = self.steps.selection()
        if not sel or not self.project:
            return None
        return self.project.step(sel[0])

    def add_step(self) -> None:
        if not self.project:
            self.new()
            if not self.project:
                return
        last = self.project.steps[-1] if self.project.steps else None
        lib = last.lib if last else next((l.name for l in self.ws.own_libraries()), "work")
        d = StepDialog(self, self.ws, self.project, pj.Step(self.project.new_step_name(), lib, ""), new=True)
        if d.result:
            self.project.steps.append(d.result)
            self._changed(d.result.name)

    def edit_step(self) -> None:
        s = self._sel_step()
        if not s or self.ws.readonly:
            return
        d = StepDialog(self, self.ws, self.project, s)
        if d.result:
            i = self.project.steps.index(s)
            old = s.name
            self.project.steps[i] = d.result
            if old != d.result.name:          # inputs that used the old name
                for o in self.project.steps:
                    o.inputs = {v: _rename_ref(e, old, d.result.name) for v, e in o.inputs.items()}
            self._changed(d.result.name)

    def remove_step(self) -> None:
        s = self._sel_step()
        if not s:
            return
        users = [o.name for o in self.project.steps if s.name in o.needs()]
        msg = f"Remove step {s.name}?" + (f"\n{', '.join(users)} use its results." if users else "")
        if messagebox.askyesno("FOSSEDAlab", msg, parent=self):
            self.project.steps.remove(s)
            self._changed()

    def move(self, d: int) -> None:
        s = self._sel_step()
        if not s:
            return
        i = self.project.steps.index(s)
        j = i + d
        if 0 <= j < len(self.project.steps):
            st = self.project.steps
            st[i], st[j] = st[j], st[i]
            self._changed(s.name)

    def _changed(self, select: str = "") -> None:
        self.dirty = True
        self.save()                  # a project is small: keep it saved, like the setups
        self._fill_steps()
        if select and self.steps.exists(select):
            self.steps.selection_set(select)

    def step_simenv(self) -> None:
        s = self._sel_step()
        if not s:
            return
        from .simenv_window import SimEnvWindow
        SimEnvWindow(self, self.ws, s.lib, s.cell, s.setup)

    def _step_selected(self) -> None:
        s = self._sel_step()
        self._fill_inputs(s)
        if s:
            for iid in self.res.get_children():
                if iid.startswith(s.name + "/"):
                    self.res.selection_set(iid)
                    self.res.see(iid)
                    break

    # --- running -----------------------------------------------------------------------

    def run(self, only: list[str] | None = None) -> None:
        if self.busy or not self.project:
            return
        if self.dirty:
            self.save()
        self.busy = True
        self.stop_flag = False
        self.run_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.nb.select(2)
        self._say(f"--- project {self.project.name}" + (f": {', '.join(only)}" if only else ""))
        p, force = self.project, self.force.get()

        def work():
            echo = lambda s: self.q.put(("log", s))  # noqa: E731
            prog = lambda step, a, b: self.q.put(("prog", (step, a, b)))  # noqa: E731
            try:
                res = pj.run(self.ws, p, only=only, force=force, echo=echo, progress=prog,
                             stop=lambda: self.stop_flag)
                self.q.put(("done", res))
            except (flows.FlowError, OSError, ValueError) as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def run_step(self) -> None:
        s = self._sel_step()
        if s:
            self.run([s.name])

    def stop(self) -> None:
        self.stop_flag = True
        self._say("stopping after the running step...")

    def _poll(self) -> None:
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self._say(val)
                elif kind == "prog":
                    step, a, b = val
                    self.progress.configure(value=a, maximum=b)
                    self.status.configure(text=f"step {step}: {a}/{b}", foreground="")
                elif kind in ("done", "error"):
                    self.busy = False
                    self.run_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    if self.project:
                        self.results = pj.load_results(self.ws, self.project)
                        self._fill_steps()
                        self._fill_results()
                    if kind == "error":
                        self._say("ERROR: " + val)
                        messagebox.showerror("FOSSEDAlab", val, parent=self)
                    else:
                        self.nb.select(0)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(150, self._poll)

    def _say(self, s: str) -> None:
        self.log.insert("end", s + "\n")
        self.log.see("end")

    # --- results -----------------------------------------------------------------------

    def _fill_results(self) -> None:
        t = self.res
        t.delete(*t.get_children())
        if not self.project:
            return
        for r in pj.table(self.results, self.project):
            label = r["label"] + (f" ({r['unit']})" if r["unit"] else "")
            mc = r["kind"] == "montecarlo"
            pr = r["pass_rate"]
            tag = () if pr is None else (("pass",) if r["pass"] else ("fail",))
            t.insert("", "end", iid=f"{r['step']}/{r['output']}", text=r["step"], tags=tag, values=(
                label, r["spec"], simenv.fmt(r.get("mean")), simenv.fmt(r.get("std")) if mc else "",
                simenv.fmt(r.get("min")) if r["kind"] != "nominal" else "",
                simenv.fmt(r.get("max")) if r["kind"] != "nominal" else "",
                "" if pr is None else f"{100 * pr:.0f}%"))
        self.res_sorter.apply()
        kids = t.get_children()
        if kids:
            t.selection_set(kids[0])
        self._fill_inputs(self._sel_step())

    def _place_chart_divider(self) -> None:
        if not self.winfo_exists():
            return
        total = self.res_panes.winfo_width()
        if total < 100:
            self.after(150, self._place_chart_divider)        # not shown yet
            return
        self.res_panes.sashpos(0, min(self._res_left.winfo_reqwidth() + 8, int(total * 0.6)))
        self._clamp_dividers()

    def _show_chart(self) -> None:
        sel = self.res.selection()
        if not sel or "/" not in sel[0]:
            return
        step, out = sel[0].split("/", 1)
        r = self.results.get(step)
        if not r:
            return
        d = Path(r.rs.run_dir)
        prefix = {"montecarlo": "hist", "corners": "bars"}.get(r.rs.kind)
        png = d / f"{prefix}_{out}.png" if prefix else None
        if png is None or not png.is_file():
            png = d / "waves.png"
        self.chart.show(png if png.is_file() else None)

    def _fill_inputs(self, s: pj.Step | None) -> None:
        t = self.inp
        t.delete(*t.get_children())
        r = self.results.get(s.name) if s else None
        if not r or not (r.inputs or r.skipped):
            t.configure(columns=("msg",))
            t.heading("msg", text="")
            t.column("msg", width=600)
            t.insert("", "end", values=("(this step takes no inputs, or has not run)",))
            return
        vars_ = list(dict.fromkeys(v for d in r.inputs.values() for v in d))
        cols = ("job", *vars_, "note")
        t.configure(columns=cols)
        for c, h in zip(cols, ("Run", *vars_, "")):
            t.heading(c, text=h)
            t.column(c, width=110 if c != "note" else 400, anchor="w")
        for x in r.rs.results:
            vals = r.inputs.get(x.name, {})
            t.insert("", "end", values=(x.name, *[vals.get(v, "") for v in vars_], r.skipped.get(x.name, "")))

    def _run_dir(self) -> Path | None:
        if not self.project:
            return None
        sel = self.res.selection()
        if sel and "/" in sel[0] and sel[0].split("/")[0] in self.results:
            return Path(self.results[sel[0].split("/")[0]].rs.run_dir)
        return pj.run_root(self.ws, self.project.name)

    def open_csv(self) -> None:
        if self.project:
            p = pj.run_root(self.ws, self.project.name) / "results.csv"
            if p.is_file():
                tools.open_editor(p)

    def open_folder(self) -> None:
        d = self._run_dir()
        if d and d.is_dir():
            tools.open_terminal(d)

    def open_waves(self) -> None:
        """The waveform viewer on the selected step's runs."""
        step = self._sel_step()
        d = Path(self.results[step.name].rs.run_dir) if step and step.name in self.results else self._run_dir()
        if not d or not d.is_dir() or d == (pj.run_root(self.ws, self.project.name) if self.project else None):
            messagebox.showinfo("FOSSEDAlab", "Select a step that has run first (in Steps or in Results).",
                                parent=self)
            return
        from .waveviewer import open_viewer
        open_viewer(self, d, f"Waveforms: {self.project.name if self.project else ''}"
                    + (f", step {step.name}" if step else ""))


def _rename_ref(expr: str, old: str, new: str) -> str:
    import re
    return re.sub(r"(?<![\w.])" + re.escape(old) + r"(?=\.)", new, expr)


def simenv_time(t: float) -> str:
    from ..workspace import fmt_time
    return fmt_time(t) if t else ""
