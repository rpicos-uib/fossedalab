"""Simulation Environment window: analyses, design variables, the view
simulated for each cell, outputs with specifications, corners, parametric
sweeps and Monte Carlo for one testbench.

Everything shown here is saved in <tb>.simenv.json next to the testbench (or
<tb>.<name>.simenv.json for a named setup), so a setup made once is there the
next time (and the supervisor sees it).
"""

from __future__ import annotations

import gc
import hashlib
import json
import queue
import re
import threading
import tkinter as tk
from dataclasses import fields
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from .. import analyses as an, calculator as calc, simenv, flows, tools, views
from ..workspace import Workspace
from . import style
from .fitimage import FitImage


class RowDialog(tk.Toplevel):
    """Edit one row: a list of (key, label, kind, choices)."""

    def __init__(self, master, title: str, spec: list[tuple], values: dict):
        super().__init__(master)
        self.title(title)
        self.transient(master)
        self.result = None
        self.vars: dict[str, tk.Variable] = {}
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        for i, (key, label, kind, choices) in enumerate(spec):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 8))
            v = values.get(key, "")
            if kind == "bool":
                var = tk.BooleanVar(value=bool(v))
                ttk.Checkbutton(body, variable=var).grid(row=i, column=1, sticky="w")
            elif kind == "choice":
                var = tk.StringVar(value="" if v is None else str(v))
                ttk.Combobox(body, textvariable=var, values=choices, width=28).grid(row=i, column=1, sticky="ew")
            else:
                var = tk.StringVar(value="" if v is None else str(v))
                ttk.Entry(body, textvariable=var, width=30).grid(row=i, column=1, sticky="ew")
            self.vars[key] = var
        btn = ttk.Frame(self, padding=(12, 0, 12, 12))
        btn.pack(fill="x")
        ttk.Button(btn, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btn, text="OK", style="Accent.TButton", command=self._ok).pack(side="right", padx=6)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.wait_window()

    def _ok(self) -> None:
        self.result = {k: v.get() for k, v in self.vars.items()}
        self.destroy()


def _num(s: str) -> float | None:
    s = str(s).strip()
    return float(s) if s not in ("", "-", "None") else None


def _vars_to_text(d: dict[str, str]) -> str:
    return " ".join(f"{k}={v}" for k, v in d.items())


def _text_to_vars(s: str) -> dict[str, str]:
    out = {}
    for item in s.split():
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class ViewDialog(tk.Toplevel):
    """Choose the view of one cell, and the parameters of a Verilog-A model."""

    def __init__(self, master, ws: Workspace, lib: str, cell: str, current: views.Binding):
        super().__init__(master)
        self.title(f"View of {lib}/{cell}")
        self.transient(master)
        self.ws, self.lib, self.cell = ws, lib, cell
        self.result: views.Binding | None = None
        self.choices = views.choices(ws, lib, cell)
        self.params = dict(current.params)
        self.pvars: dict[str, tk.StringVar] = {}
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Simulate").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.view_var = tk.StringVar(value=dict(self.choices).get(current.view, self.choices[0][1]))
        box = ttk.Combobox(body, textvariable=self.view_var, values=[lbl for _, lbl in self.choices],
                           width=44, state="readonly")
        box.grid(row=0, column=1, sticky="w")
        box.bind("<<ComboboxSelected>>", lambda e: self._fill_params())
        self.pframe = ttk.Frame(body, padding=(0, 10, 0, 0))
        self.pframe.grid(row=1, column=0, columnspan=2, sticky="nsew")
        btn = ttk.Frame(self, padding=(12, 0, 12, 12))
        btn.pack(fill="x")
        ttk.Button(btn, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btn, text="OK", style="Accent.TButton", command=self._ok).pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self._fill_params()
        self.grab_set()
        self.wait_window()

    def _view(self) -> str:
        lbl = self.view_var.get()
        return next((v for v, label in self.choices if label == lbl), views.SCHEMATIC)

    def _fill_params(self) -> None:
        self.params.update({k: v.get() for k, v in self.pvars.items()})
        for w in self.pframe.winfo_children():
            w.destroy()
        self.pvars = {}
        view = self._view()
        if not view.startswith(views.VERILOGA):
            ttk.Label(self.pframe, style="Muted.TLabel", text={
                views.SCHEMATIC: "The cell's schematic, as drawn.",
                views.EXTRACTED: "The netlist extracted from the layout by PEX, with its parasitic "
                                 "capacitors: post-layout simulation."}.get(view, "")).grid(sticky="w")
            return
        try:
            mod = views.read_va(views.va_path(self.ws, self.lib, self.cell, view))
        except (OSError, ValueError) as e:
            ttk.Label(self.pframe, text=str(e), style="Fail.TLabel").grid(sticky="w")
            return
        ttk.Label(self.pframe, style="Muted.TLabel", text=(
            f"Module {mod.name}. Empty value: the model's default. Values may use the design variables "
            "and agauss(mean, sigma, 1) / aunif(mean, delta) for Monte Carlo.")).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        for i, h in enumerate(("Parameter", "Value", "Default", "")):
            ttk.Label(self.pframe, text=h, style="Head.TLabel").grid(row=1, column=i, sticky="w", padx=(0, 10))
        for r, (p, default) in enumerate(mod.params.items(), start=2):
            ttk.Label(self.pframe, text=p).grid(row=r, column=0, sticky="w", padx=(0, 10), pady=2)
            var = tk.StringVar(value=self.params.get(p, ""))
            ttk.Entry(self.pframe, textvariable=var, width=34).grid(row=r, column=1, sticky="w", padx=(0, 10))
            ttk.Label(self.pframe, text=default).grid(row=r, column=2, sticky="w", padx=(0, 10))
            ttk.Label(self.pframe, text=mod.comments.get(p, ""), style="Muted.TLabel").grid(
                row=r, column=3, sticky="w")
            self.pvars[p] = var

    def _ok(self) -> None:
        view = self._view()
        params = {k: v.get().strip() for k, v in self.pvars.items() if v.get().strip()}
        self.result = views.Binding(view, params if view.startswith(views.VERILOGA) else {})
        self.destroy()


class AnalysisDialog(tk.Toplevel):
    """The form of one analysis (op, dc, ac, tran, noise): its numbers instead
    of the ngspice command, which is shown below as it is filled in."""

    def __init__(self, master, a: an.Analysis, sources: list[str], signals: list[str]):
        super().__init__(master)
        title, what, params = an.SPEC[a.kind]
        self.title(f"Analysis: {title}")
        self.transient(master)
        self.kind, self.tb = a.kind, a.tb
        self.result: an.Analysis | None = None
        self.vars: dict[str, tk.Variable] = {}
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=what, style="Muted.TLabel", wraplength=520).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.enabled = tk.BooleanVar(value=a.enabled)
        ttk.Checkbutton(body, text="Enabled (runs)", variable=self.enabled).grid(row=1, column=0, sticky="w")
        for i, p in enumerate(params, start=2):
            ttk.Label(body, text=p.label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 8))
            v = a.get(p.key)
            if p.kind == "bool":
                var = tk.BooleanVar(value=v in ("1", "true", "True", "yes"))
                ttk.Checkbutton(body, variable=var).grid(row=i, column=1, sticky="w")
            else:
                var = tk.StringVar(value=v)
                if p.kind in ("choice", "source", "signal"):
                    vals = {"choice": list(p.choices), "signal": signals,
                            "source": sources + (["TEMP"] if self.kind == "dc" else [])}[p.kind]
                    if p.optional and p.kind == "source":
                        vals = [""] + vals
                    w = ttk.Combobox(body, textvariable=var, values=vals, width=22,
                                     state="readonly" if p.kind == "choice" else "normal")
                else:
                    w = ttk.Entry(body, textvariable=var, width=24)
                w.grid(row=i, column=1, sticky="w")
            var.trace_add("write", lambda *_: self._preview())
            self.vars[p.key] = var
            if p.hint:
                ttk.Label(body, text=p.hint, style="Muted.TLabel", wraplength=300).grid(
                    row=i, column=2, sticky="w", padx=(8, 0))
        r = len(params) + 2
        ttk.Label(body, text="ngspice command:").grid(row=r, column=0, sticky="w", pady=(10, 0))
        self.cmd = ttk.Label(body, font=style.MONO)
        self.cmd.grid(row=r, column=1, columnspan=2, sticky="w", pady=(10, 0))
        self.err = ttk.Label(body, style="Fail.TLabel", wraplength=520)
        self.err.grid(row=r + 1, column=0, columnspan=3, sticky="w")
        ttk.Label(body, style="Muted.TLabel", text="Numbers as in ngspice: 1.2, 10n, 1u, 1meg, 1G...").grid(
            row=r + 2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        btn = ttk.Frame(self, padding=(12, 0, 12, 12))
        btn.pack(fill="x")
        ttk.Button(btn, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btn, text="OK", style="Accent.TButton", command=self._ok).pack(side="right", padx=6)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self._preview()
        self.grab_set()
        self.wait_window()

    def _current(self) -> an.Analysis:
        params = {}
        for k, v in self.vars.items():
            val = v.get()
            params[k] = ("true" if val else "") if isinstance(val, bool) else str(val).strip()
        return an.Analysis(self.kind, bool(self.enabled.get()), {k: v for k, v in params.items() if v}, self.tb)

    def _preview(self) -> None:
        a = self._current()
        errs = a.errors()
        self.err.configure(text="\n".join(errs))
        self.cmd.configure(text="" if errs else a.command())

    def _ok(self) -> None:
        a = self._current()
        errs = a.errors()
        if errs:
            self.err.configure(text="\n".join(errs))
            return
        self.result = a
        self.destroy()


class SweepDialog(tk.Toplevel):
    """One swept variable: which, and its values (a list, or from/to by step,
    number of points, points per decade), with the values shown as typed."""

    N_LABEL = {"step": "Step", "lin": "Number of points", "dec": "Points per decade", "log": "Number of points"}

    def __init__(self, master, v: an.SweepVar, names: list[str]):
        super().__init__(master)
        self.title("Swept variable")
        self.transient(master)
        self.result: an.SweepVar | None = None
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        self.name = tk.StringVar(value=v.name)
        self.mode = tk.StringVar(value=an.MODES.get(v.mode, an.MODES["list"]))
        self.values, self.start = tk.StringVar(value=v.values), tk.StringVar(value=v.start)
        self.stop, self.n = tk.StringVar(value=v.stop), tk.StringVar(value=v.n)
        self.enabled = tk.BooleanVar(value=v.enabled)
        ttk.Label(body, text="Variable").grid(row=0, column=0, sticky="w", pady=3, padx=(0, 8))
        ttk.Combobox(body, textvariable=self.name, values=names, width=20).grid(row=0, column=1, sticky="w")
        ttk.Label(body, text="a design variable, or temp (°C)", style="Muted.TLabel").grid(
            row=0, column=2, sticky="w", padx=8)
        ttk.Label(body, text="Values").grid(row=1, column=0, sticky="w", pady=3, padx=(0, 8))
        ttk.Combobox(body, textvariable=self.mode, values=list(an.MODES.values()), width=38,
                     state="readonly").grid(row=1, column=1, columnspan=2, sticky="w")
        self.rows = {}
        for r, (key, label, var) in enumerate((("values", "List", self.values), ("start", "From", self.start),
                                               ("stop", "To", self.stop), ("n", "Step", self.n)), start=2):
            lw = ttk.Label(body, text=label)
            ew = ttk.Entry(body, textvariable=var, width=30 if key == "values" else 14)
            lw.grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            ew.grid(row=r, column=1, columnspan=2, sticky="w")
            self.rows[key] = (lw, ew)
        ttk.Checkbutton(body, text="Enabled", variable=self.enabled).grid(row=6, column=0, sticky="w", pady=(6, 0))
        self.preview = ttk.Label(body, style="Muted.TLabel", wraplength=480, justify="left")
        self.preview.grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 0))
        for var in (self.name, self.mode, self.values, self.start, self.stop, self.n):
            var.trace_add("write", lambda *_: self._update())
        btn = ttk.Frame(self, padding=(12, 0, 12, 12))
        btn.pack(fill="x")
        ttk.Button(btn, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btn, text="OK", style="Accent.TButton", command=self._ok).pack(side="right", padx=6)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self._update()
        self.grab_set()
        self.wait_window()

    def _mode(self) -> str:
        return next((k for k, lbl in an.MODES.items() if lbl == self.mode.get()), "list")

    def _current(self) -> an.SweepVar:
        return an.SweepVar(self.name.get().strip(), self._mode(), self.values.get().strip(),
                           self.start.get().strip(), self.stop.get().strip(), self.n.get().strip(),
                           bool(self.enabled.get()))

    def _update(self) -> None:
        m = self._mode()
        for key, (lw, ew) in self.rows.items():
            show = (key == "values") == (m == "list")
            for w in (lw, ew):
                (w.grid if show else w.grid_remove)()
        self.rows["n"][0].configure(text=self.N_LABEL.get(m, "Step"))
        try:
            pts = self._current().points()
            more = f" … ({len(pts)} values)" if len(pts) > 12 else f"  ({len(pts)} values)"
            self.preview.configure(text="Values: " + " ".join(pts[:12]) + more, style="Muted.TLabel")
        except ValueError as e:
            self.preview.configure(text=str(e), style="Fail.TLabel")

    def _ok(self) -> None:
        v = self._current()
        try:
            if not v.name:
                raise ValueError("choose the variable to sweep")
            v.points()
        except ValueError as e:
            self.preview.configure(text=str(e), style="Fail.TLabel")
            return
        self.result = v
        self.destroy()


class SimEnvWindow(tk.Toplevel):
    def __init__(self, master, ws: Workspace, lib: str, cell: str, setup: str = ""):
        super().__init__(master)
        self.ws, self.lib, self.cell = ws, lib, cell
        self.setup = simenv.Setup.load(ws, lib, cell, setup)
        self.candidates: list[tuple[str, str]] = []
        self.last: simenv.RunSet | None = None
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.images: list[tk.PhotoImage] = []
        self.title(f"Simulation Environment: {lib}/{cell}")
        self.geometry("1120x860")
        style.apply(self)
        self._build()
        self._fill_all()
        self._mark_clean()
        self.bind("<FocusIn>", lambda e: self.check_outside() if e.widget is self else None)
        self.after(100, self._poll)

    # --- layout -------------------------------------------------------------------------

    def _build(self) -> None:
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text=f"Testbench  {self.lib} / {self.cell}", style="Banner.TLabel").pack(side="left")
        ttk.Label(top, text="Setup:").pack(side="left", padx=(24, 4))
        self.setup_var = tk.StringVar()
        self.setup_box = ttk.Combobox(top, textvariable=self.setup_var, width=16, state="readonly")
        self.setup_box.pack(side="left")
        self.setup_box.bind("<<ComboboxSelected>>", lambda e: self.switch_setup(self._setup_name()))
        ttk.Button(top, text="Save as...", command=self.save_as).pack(side="left", padx=6)
        for text, cmd in (("Save setup", self.save), ("Open schematic", self.open_schematic),
                          ("Run nominal", lambda: self.run("nominal"))):
            ttk.Button(top, text=text, command=cmd).pack(side="right", padx=(6, 0))
        if self.ws.readonly:
            ttk.Label(top, text="READ ONLY: changes are not saved", style="RO.TLabel").pack(side="right", padx=8)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8)

        # Analyses: forms instead of ngspice commands
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Analyses")
        ttk.Label(f, style="Muted.TLabel", wraplength=1000, text=(
            "What to simulate, filled in as forms: operating point, DC sweep, AC, transient, noise. "
            "The list starts with the testbench's own analyses. Changing one changes only its numbers: "
            "everything the testbench measures with it (last column) still runs. The schematic is not "
            "modified. A disabled analysis does not run, and neither do its measurements. The ones you "
            "add run after the testbench's: measure them with Outputs (and the Calculator).")).pack(anchor="w")
        self.ana_state = ttk.Label(f, style="Head.TLabel")
        self.ana_state.pack(anchor="w", pady=(6, 0))
        self.ana_tree = self._tree(f, ("type", "settings", "from", "measures"),
                                   ("", "Analysis", "Settings", "Where from", "The testbench measures"),
                                   (40, 150, 330, 210, 330))
        self.ana_tree.column("#0", anchor="center")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        ttk.Label(bar, text="Add:").pack(side="left", padx=(0, 4))
        for k in an.KINDS:
            ttk.Button(bar, text=k, width=6, command=lambda k=k: self.ana_add(k)).pack(side="left", padx=(0, 4))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        for text, cmd in (("Edit", self.ana_edit), ("Enable / disable", self.ana_toggle),
                          ("Delete", self.ana_del),
                          ("Up", lambda: self.ana_move(-1)),
                          ("Down", lambda: self.ana_move(1))):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 6))
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="Undo changes to the testbench's", command=self.ana_restore).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Show ngspice commands", command=self.ana_show).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Waveforms of last run", command=self.open_raw).pack(side="left", padx=(0, 6))
        self.ana_tree.bind("<Double-1>", lambda e: self.ana_edit())
        self.ana_tree.bind("<space>", lambda e: self.ana_toggle())

        # Design variables
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Design variables")
        ttk.Label(f, style="Muted.TLabel", wraplength=900, text=(
            "The testbench's .param values, and any variable added here (FOSSEDAlab defines it in the "
            "netlist: the schematic can use {name} with no .param of its own). Change a value here to "
            "simulate with it, without editing the schematic. Corners can override any of them.")).pack(anchor="w")
        self.var_tree = self._tree(f, ("value",), ("Variable", "Value"), (200, 200))
        self._buttons(f, (("Add", self.var_add), ("Edit", self.var_edit), ("Delete", self.var_del),
                          ("Read from schematic", self.var_scan)))
        self.var_tree.bind("<Double-1>", lambda e: self.var_edit())

        # Views: which view of each cell to simulate
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Views")
        ttk.Label(f, style="Muted.TLabel", wraplength=1000, text=(
            "The testbench always places each cell's symbol; here you choose what is simulated inside it: "
            "its schematic (transistors), its extracted netlist (post-layout, after PEX) or one of its "
            "Verilog-A models. Only cells with more than one view are listed. A model's parameters can be "
            "numbers or expressions of the design variables, e.g. agauss(A0dB_mean, A0dB_sd, 1) for "
            "Monte Carlo; empty: the default written in the model.")).pack(anchor="w")
        self.view_tree = self._tree(f, ("view", "params"), ("Cell", "Simulated view", "Model parameters"),
                                    (200, 260, 520))
        self._buttons(f, (("Choose view...", self.view_edit), ("Open view", self.view_open),
                          ("Back to schematic", self.view_reset), ("Refresh", self._fill_views)))
        self.view_tree.bind("<Double-1>", lambda e: self.view_edit())

        # Outputs
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Outputs")
        ttk.Label(f, style="Muted.TLabel", wraplength=900, text=(
            "Performance measurements. Name: a result the testbench prints (with meas or print), or a new "
            "one computed by Expression, in ngspice's language: a full 'meas' statement or an expression "
            "such as vdb(out)[0]. Lower/Upper: the specification (empty: none). Scale and Unit: how to "
            "show it, e.g. 1e-6 and MHz.")).pack(anchor="w")
        self.out_tree = self._tree(f, ("expr", "label", "min", "max", "scale", "unit"),
                                   ("Name", "Expression (ngspice)", "Label", "Lower", "Upper", "Scale", "Unit"),
                                   (90, 300, 170, 60, 60, 60, 60))
        self._buttons(f, (("Add", self.out_add), ("Edit", self.out_edit), ("Delete", self.out_del),
                          ("Up", lambda: self._move(self.setup.outputs, self.out_tree, -1, self._fill_outputs)),
                          ("Down", lambda: self._move(self.setup.outputs, self.out_tree, 1, self._fill_outputs)),
                          ("Add all from last run", self.out_from_last),
                          ("Calculator...", self.open_calculator)))
        self.out_tree.bind("<Double-1>", lambda e: self.out_edit())
        wf = ttk.Frame(f)
        wf.pack(fill="x", pady=(10, 0))
        ttk.Label(wf, text="Waveform to plot for every run:").pack(side="left")
        self.wave_var = tk.StringVar()
        ttk.Entry(wf, textvariable=self.wave_var, width=30).pack(side="left", padx=6)
        self.wave_log = tk.BooleanVar()
        ttk.Checkbutton(wf, text="log x axis", variable=self.wave_log).pack(side="left")
        self.wave_logy = tk.BooleanVar()
        ttk.Checkbutton(wf, text="log y", variable=self.wave_logy).pack(side="left", padx=(6, 0))
        ttk.Label(wf, text="  from").pack(side="left")
        self.wave_plot = tk.StringVar()
        self.wave_plot_box = ttk.Combobox(wf, textvariable=self.wave_plot, width=8)
        self.wave_plot_box.pack(side="left", padx=4)
        ttk.Label(wf, style="Muted.TLabel", text="  e.g. vdb(out) after an ac analysis, v(out) after tran").pack(side="left")

        # Corners: a grid with one column per corner
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Corners")
        fams = ", ".join(x.label for x in simenv.families(self.ws.pdk)) or "none"
        ttk.Label(f, style="Muted.TLabel", wraplength=1000, text=(
            f"One column per corner. Rows: the section of each of {self.ws.pdk_name}'s model libraries "
            f"({fams}), the temperature, and every design variable (empty: the nominal value from "
            "Design variables). Click a corner's name to select its column. Only ticked corners run.")).pack(anchor="w")
        holder = ttk.Frame(f)
        holder.pack(fill="both", expand=True, pady=6)
        self.grid_canvas = tk.Canvas(holder, height=300, highlightthickness=0)
        xs = ttk.Scrollbar(holder, orient="horizontal", command=self.grid_canvas.xview)
        self.grid_canvas.configure(xscrollcommand=xs.set)
        self.grid_canvas.pack(fill="both", expand=True)
        xs.pack(fill="x")
        self.grid_frame = ttk.Frame(self.grid_canvas)
        self.grid_canvas.create_window(0, 0, window=self.grid_frame, anchor="nw")
        self.grid_frame.bind("<Configure>", lambda e: self.grid_canvas.configure(
            scrollregion=self.grid_canvas.bbox("all")))
        self.sel_corner = None
        self._buttons(f, (("Add corner", self.cor_add), ("Copy corner", self.cor_dup),
                          ("Delete corner", self.cor_del), ("Standard set...", self.cor_standard)))
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="Run corners", style="Accent.TButton",
                   command=lambda: self.run("corners")).pack(side="right")

        # Parametric sweep
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Parametric sweep")
        ttk.Label(f, style="Muted.TLabel", wraplength=1000, text=(
            "Run the testbench for many values of design variables (or of the temperature, 'temp'): "
            "each output is plotted against the first variable, one curve for every value of the "
            "others. With several variables every combination runs. Optionally at every enabled "
            "corner too.")).pack(anchor="w")
        self.sw_tree = self._tree(f, ("mode", "values", "n"), ("Variable", "Values", "Setting", "Count"),
                                  (140, 260, 420, 70))
        self._buttons(f, (("Add", self.sw_add), ("Edit", self.sw_edit), ("Delete", self.sw_del),
                          ("Up", lambda: self._move(self.setup.sweep.vars, self.sw_tree, -1, self._fill_sweep)),
                          ("Down", lambda: self._move(self.setup.sweep.vars, self.sw_tree, 1, self._fill_sweep))))
        self.sw_tree.bind("<Double-1>", lambda e: self.sw_edit())
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 0))
        self.sw_corners = tk.BooleanVar()
        ttk.Checkbutton(bar, text="at every enabled corner (tab Corners)", variable=self.sw_corners,
                        command=self._sweep_count).pack(side="left")
        self.sw_count = ttk.Label(bar, style="Head.TLabel")
        self.sw_count.pack(side="left", padx=16)
        ttk.Button(bar, text="Run sweep", style="Accent.TButton",
                   command=lambda: self.run("sweep")).pack(side="right")

        # Monte Carlo
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Monte Carlo")
        ttk.Label(f, style="Muted.TLabel", wraplength=900, text=(
            f"Each run draws new random device parameters from {self.ws.pdk_name}'s statistical models. "
            "'mismatch': device-to-device differences on one chip (offset, matching). "
            "'process': chip-to-chip shifts of the whole process (Vth, mobility, oxide...).")).pack(anchor="w")
        form = ttk.Frame(f, padding=(0, 10))
        form.pack(anchor="w")
        self.mc_runs = tk.StringVar()
        self.mc_var = tk.StringVar()
        self.mc_seed = tk.StringVar()
        self.mc_jobs = tk.StringVar()
        for i, (label, var, widget) in enumerate((
                ("Number of runs", self.mc_runs, "entry"),
                ("Analysis variation", self.mc_var, simenv.variations(self.ws.pdk)),
                ("Starting run # (seed)", self.mc_seed, "entry"),
                ("Parallel jobs", self.mc_jobs, "entry"))):
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
            if widget == "entry":
                ttk.Entry(form, textvariable=var, width=10).grid(row=i, column=1, sticky="w")
            else:
                ttk.Combobox(form, textvariable=var, values=widget, width=12, state="readonly").grid(
                    row=i, column=1, sticky="w")
        ttk.Label(f, style="Muted.TLabel", text=(
            "The same first seed gives the same samples: change it to draw a new set.")).pack(anchor="w")
        kf = ttk.Frame(f, padding=(0, 8, 0, 0))
        kf.pack(anchor="w")
        self.mc_keep = tk.BooleanVar()
        self.mc_keep_runs = tk.StringVar()
        ttk.Checkbutton(kf, text="Keep the waveforms of the first", variable=self.mc_keep).pack(side="left")
        ttk.Spinbox(kf, from_=1, to=100000, textvariable=self.mc_keep_runs, width=6).pack(side="left", padx=4)
        ttk.Label(kf, text="runs, for the waveform viewer (about 0.3 MB each; the others are deleted)",
                  style="Muted.TLabel").pack(side="left")
        ttk.Button(f, text="Run Monte Carlo", style="Accent.TButton",
                   command=lambda: self.run("montecarlo")).pack(anchor="w", pady=10)

        # Results
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Results")
        self.res_title = ttk.Label(f, text="No run yet.", style="Head.TLabel")
        self.res_title.pack(anchor="w")
        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True, pady=4)
        left = ttk.Frame(pw)
        self.res_tree = ttk.Treeview(left, show="headings", height=8)
        rx = ttk.Scrollbar(left, orient="horizontal", command=self.res_tree.xview)
        self.res_tree.configure(xscrollcommand=rx.set)
        self.res_tree.pack(fill="both", expand=True)
        rx.pack(fill="x")
        self.res_tree.tag_configure("fail", foreground=style.FAIL)
        self.res_tree.tag_configure("pass", foreground=style.PASS)
        self.res_tree.bind("<<TreeviewSelect>>", lambda e: self._show_hist())
        pw.add(left, weight=1)
        self.hist = FitImage(pw)                # follows the window and the divider
        pw.add(self.hist, weight=3)
        rb = ttk.Frame(f)
        rb.pack(fill="x")
        ttk.Button(rb, text="Waveforms...", style="Accent.TButton", command=self.open_waves).pack(side="left")
        ttk.Button(rb, text="Open results.csv", command=self.open_csv).pack(side="left", padx=6)
        ttk.Button(rb, text="Terminal in run folder", command=self.open_folder).pack(side="left")

        # Log + progress
        lf = ttk.Frame(self, padding=8)
        lf.pack(fill="x")
        self.progress = ttk.Progressbar(lf, mode="determinate")
        self.progress.pack(fill="x")
        self.log = tk.Text(lf, height=3, font=style.MONO, wrap="none")
        self.log.pack(fill="x", pady=(4, 0))

    def select_tab(self, text: str) -> None:
        """Show the tab with this title ("Outputs", "Corners"...)."""
        self.nb.select(next(t for t in self.nb.tabs() if self.nb.tab(t, "text") == text))

    def _tree(self, parent, cols, heads, widths) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True, pady=6)
        t = ttk.Treeview(frame, columns=cols, selectmode="browse", height=10)
        t.heading("#0", text=heads[0])
        t.column("#0", width=widths[0])
        for c, h, w in zip(cols, heads[1:], widths[1:]):
            t.heading(c, text=h)
            t.column(c, width=w, anchor="w")
        ys = ttk.Scrollbar(frame, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=ys.set)
        t.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")
        return t

    def _buttons(self, parent, items) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        for text, cmd in items:
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 6))

    # --- filling ------------------------------------------------------------------------

    def _fill_all(self) -> None:
        names = simenv.Setup.names(self.ws, self.lib, self.cell)
        if self.setup.name not in names:
            names.append(self.setup.name)
        self.setup_box.configure(values=[n or "default" for n in names])
        self.setup_var.set(self.setup.name or "default")
        self._fill_analyses()
        self._fill_vars()
        self._fill_views()
        self._fill_outputs()
        self._fill_corners()
        self.sw_corners.set(self.setup.sweep.corners)
        self._fill_sweep()
        self.wave_var.set(self.setup.wave)
        self.wave_plot.set(self.setup.wave_plot)
        self.wave_log.set(self.setup.wave_logx)
        self.wave_logy.set(self.setup.wave_logy)
        mc = self.setup.montecarlo
        self.mc_runs.set(str(mc.runs))
        self.mc_var.set(mc.variation)
        self.mc_seed.set(str(mc.seed))
        self.mc_jobs.set(str(mc.jobs))
        self.mc_keep.set(mc.keep_waves)
        self.mc_keep_runs.set(str(mc.keep_runs))

    def _fill_views(self) -> None:
        sch = self.ws.view_path(self.lib, self.cell, "schematic")
        if self.setup.schematic:
            sch = self.ws.cell_dir(self.lib, self.cell) / self.setup.schematic
        self.candidates = views.candidates(self.ws, sch)
        bound = self.setup.bindings()
        # cells chosen earlier but no longer below the testbench stay visible
        keys = [views.key(lib, c) for lib, c in self.candidates] + [k for k in bound if "/" in k]
        self.view_tree.delete(*self.view_tree.get_children())
        for k in dict.fromkeys(keys):
            lib, cell = k.split("/", 1)
            b = bound.get(k, views.Binding())
            label = dict(views.choices(self.ws, lib, cell)).get(b.view, b.view + " (missing)")
            params = ", ".join(f"{p} = {v}" for p, v in b.params.items())
            self.view_tree.insert("", "end", iid=k, text=f"{lib} / {cell}", values=(label, params),
                                  tags=("changed",) if b.view != views.SCHEMATIC else ())
        self.view_tree.tag_configure("changed", foreground=style.ACCENT)
        if not keys:
            self.view_tree.insert("", "end", iid="none", text="(no cell with more than one view)",
                                  values=("", ""))

    def _sel_view(self) -> str | None:
        sel = self.view_tree.selection()
        return sel[0] if sel and "/" in sel[0] else None

    def view_edit(self) -> None:
        k = self._sel_view()
        if not k:
            return
        lib, cell = k.split("/", 1)
        dlg = ViewDialog(self, self.ws, lib, cell, self.setup.bindings().get(k, views.Binding()))
        if dlg.result is not None:
            self.setup.set_binding(k, dlg.result)
            self._fill_views()
            self.view_tree.selection_set(k)

    def view_reset(self) -> None:
        k = self._sel_view()
        if k:
            self.setup.set_binding(k, views.Binding())
            self._fill_views()

    def view_open(self) -> None:
        k = self._sel_view()
        if not k:
            return
        lib, cell = k.split("/", 1)
        b = self.setup.bindings().get(k, views.Binding())
        if b.view.startswith(views.VERILOGA):
            tools.open_editor(views.va_path(self.ws, lib, cell, b.view))
        elif b.view == views.EXTRACTED:
            tools.open_editor(views.pex_netlist(self.ws, lib, cell))
        else:
            tools.open_xschem(self.ws, self.ws.view_path(lib, cell, "schematic"))

    def _setup_name(self) -> str:
        n = self.setup_var.get()
        return "" if n == "default" else n

    def switch_setup(self, name: str) -> None:
        if name == self.setup.name:
            return
        self.save(quiet=True)
        try:
            self.setup = simenv.Setup.load(self.ws, self.lib, self.cell, name)
        except flows.FlowError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        self._fill_all()
        self._mark_clean()
        self._say(f"setup '{name or 'default'}'")

    def save_as(self) -> None:
        if not self._read_mc():
            return
        name = simpledialog.askstring("Save setup as", "Name of the new setup (letters, digits, _ and -):",
                                      parent=self)
        if not name or not name.strip():
            return
        try:
            name = simenv.views_name(name)
        except ValueError as e:
            messagebox.showerror("FOSSEDAlab", str(e), parent=self)
            return
        if not name:
            return
        if simenv.Setup.path(self.ws, self.lib, self.cell, name).is_file() and not messagebox.askyesno(
                "FOSSEDAlab", f"Setup '{name}' exists. Replace it?", parent=self):
            return
        self.setup.name = name
        if not self.ws.readonly:
            self._say(f"setup saved: {self.setup.save(self.ws, self.lib, self.cell)}")
        self._fill_all()
        self._mark_clean()

    def _fill_vars(self) -> None:
        self.var_tree.delete(*self.var_tree.get_children())
        for k, v in self.setup.variables.items():
            self.var_tree.insert("", "end", iid=k, text=k, values=(v,))

    def _fill_outputs(self) -> None:
        self.out_tree.delete(*self.out_tree.get_children())
        try:
            tb = self._schematic_text()
        except (OSError, KeyError, ValueError):
            tb = ""
        for i, o in enumerate(self.setup.outputs):
            own = simenv.testbench_statement(tb, o.name) if not o.expr else ""
            self.out_tree.insert("", "end", iid=str(i), text=o.name,
                                 values=(("calculator: " + o.statements()[-1] if len(o.statements()) > 2
                                          else o.expr) or (f"testbench: {own}" if own else "(from the testbench)"),
                                         o.label, simenv.fmt(o.min),
                                         simenv.fmt(o.max), f"{o.scale:g}", o.unit))

    def _row_labels(self) -> list[tuple[str, str]]:
        """Name, run, one row per model family of the PDK (IHP: MOS, CAP, RES), temperature."""
        fams = simenv.families(self.ws.pdk)
        return ([("name", "Corner"), ("enabled", "Run")]
                + [(f"sec:{f.name}", f"{f.label} models") for f in fams] + [("temp", "temp (°C)")])

    def _fill_corners(self) -> None:
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.cell_vars: list[dict[str, tk.Variable]] = []
        fams = simenv.families(self.ws.pdk)
        rows = self._row_labels() + [(f"var:{v}", v) for v in self.setup.variables]
        corner_label = ttk.Label(self.grid_frame, text="Variables ↓  /  Corners →", style="Head.TLabel")
        corner_label.grid(row=0, column=0, sticky="w", padx=(0, 10))
        for r, (_, label) in enumerate(rows[1:], start=1):
            ttk.Label(self.grid_frame, text=label).grid(row=r, column=0, sticky="w", padx=(0, 10), pady=1)
        for c, corner in enumerate(self.setup.corners, start=1):
            vars_: dict[str, tk.Variable] = {}
            name = tk.StringVar(value=corner.name)
            vars_["name"] = name
            head = ttk.Entry(self.grid_frame, textvariable=name, width=11,
                             font=("TkDefaultFont", 9, "bold"))
            head.grid(row=0, column=c, padx=1, pady=1)
            head.bind("<FocusIn>", lambda e, i=c - 1: self._select_corner(i))
            en = tk.BooleanVar(value=corner.enabled)
            vars_["enabled"] = en
            ttk.Checkbutton(self.grid_frame, variable=en).grid(row=1, column=c)
            for r, f in enumerate(fams, start=2):
                v = tk.StringVar(value=corner.section(f))
                vars_[f"sec:{f.name}"] = v
                ttk.Combobox(self.grid_frame, textvariable=v, values=f.sections, width=9).grid(
                    row=r, column=c, padx=1, pady=1)
            t = tk.StringVar(value=f"{corner.temp:g}")
            vars_["temp"] = t
            t_row = 2 + len(fams)
            ttk.Entry(self.grid_frame, textvariable=t, width=11).grid(row=t_row, column=c, padx=1, pady=1)
            for r, var in enumerate(self.setup.variables, start=t_row + 1):
                v = tk.StringVar(value=corner.vars.get(var, ""))
                vars_[f"var:{var}"] = v
                ttk.Entry(self.grid_frame, textvariable=v, width=11).grid(row=r, column=c, padx=1, pady=1)
            self.cell_vars.append(vars_)
        self._select_corner(self.sel_corner if self.sel_corner is not None else None)

    def _select_corner(self, i: int | None) -> None:
        self.sel_corner = i if i is not None and i < len(self.setup.corners) else None

    def _read_corners(self) -> None:
        """Grid widgets -> setup.corners."""
        corners = []
        for vars_ in getattr(self, "cell_vars", []):
            overrides = {k[4:]: v.get().strip() for k, v in vars_.items()
                         if k.startswith("var:") and v.get().strip()}
            sections = {k[4:]: v.get().strip() for k, v in vars_.items() if k.startswith("sec:")}
            corners.append(simenv.Corner(vars_["name"].get().strip() or "corner", bool(vars_["enabled"].get()),
                                      sections,
                                      _num(vars_["temp"].get()) if _num(vars_["temp"].get()) is not None else 27.0,
                                      overrides))
        self.setup.corners = corners

    def _sel_index(self, tree: ttk.Treeview) -> int | None:
        sel = tree.selection()
        return int(sel[0]) if sel and sel[0].isdigit() else None

    def _move(self, items: list, tree: ttk.Treeview, step: int, refill) -> None:
        i = self._sel_index(tree)
        if i is None or not 0 <= i + step < len(items):
            return
        items[i], items[i + step] = items[i + step], items[i]
        refill()
        tree.selection_set(str(i + step))

    # --- analyses -----------------------------------------------------------------------

    def _schematic_text(self) -> str:
        return self.setup.schematic_text(self.ws, self.lib, self.cell)

    def _fill_analyses(self) -> None:
        """The testbench's analyses (read again: the schematic may have
        changed) with this setup's changes, and the added ones."""

        tb = self._schematic_text()
        self.setup.analyses = an.sync(self.setup.analyses, tb)
        measures = [", ".join(s.measures) for s in an.sites(tb)]
        t = self.ana_tree
        t.delete(*t.get_children())
        for i, a in enumerate(self.setup.analyses):
            t.insert("", "end", iid=str(i), text="✔" if a.enabled else "–",
                     values=(an.SPEC[a.kind][0], a.summary(),
                             "added here" if not a.tb else f"changed; was {a.tb}" if a.edited() else "testbench",
                             measures[i] if a.tb else ""), tags=() if a.enabled else ("off",))
        t.tag_configure("off", foreground=style.MUTED)
        plots = self.setup.plots(tb)
        if not self.setup.analyses:
            state = "The testbench has no analyses: add one below."
        elif not an.changed(self.setup.analyses):
            state = f"As in the testbench ({', '.join(plots)})."
        else:
            state = f"Changed from the testbench: runs {', '.join(plots) or 'nothing'}."
        self.ana_state.configure(text=state)
        if hasattr(self, "wave_plot_box"):
            self.wave_plot_box.configure(values=[""] + plots)

    def _signals(self) -> tuple[list[str], list[str]]:
        volts, amps = calc.signals(self._schematic_text())
        return [a[2:-1] for a in amps], volts

    def ana_add(self, kind: str) -> None:
        srcs, sigs = self._signals()
        a = an.Analysis.new(kind)
        if kind in ("dc", "noise") and srcs:
            a.params.setdefault("src", next((s for s in srcs if "in" in s), srcs[0]))
        d = AnalysisDialog(self, a, srcs, sigs)
        if d.result:
            self.setup.analyses.append(d.result)
            self._fill_analyses()
            self.ana_tree.selection_set(str(len(self.setup.analyses) - 1))

    def ana_edit(self) -> None:
        i = self._sel_index(self.ana_tree)
        if i is None:
            return
        srcs, sigs = self._signals()
        d = AnalysisDialog(self, self.setup.analyses[i], srcs, sigs)
        if d.result:
            self.setup.analyses[i] = d.result
            self._fill_analyses()
            self.ana_tree.selection_set(str(i))

    def ana_toggle(self) -> None:
        i = self._sel_index(self.ana_tree)
        if i is not None:
            self.setup.analyses[i].enabled = not self.setup.analyses[i].enabled
            self._fill_analyses()
            self.ana_tree.selection_set(str(i))

    def ana_del(self) -> None:
        i = self._sel_index(self.ana_tree)
        if i is None:
            return
        if self.setup.analyses[i].tb:       # it is in the schematic: it can only be left out
            self.setup.analyses[i].enabled = False
            self._say("this analysis is written in the testbench: disabled instead of deleted")
        else:
            del self.setup.analyses[i]
        self._fill_analyses()

    def ana_move(self, step: int) -> None:
        """Up / Down, among the added analyses (the testbench's keep its order)."""

        items, i = self.setup.analyses, self._sel_index(self.ana_tree)
        if i is None or not 0 <= i + step < len(items):
            return
        if items[i].tb or items[i + step].tb:
            self._say("the testbench's analyses run first, in the order it has them")
            return
        self._move(items, self.ana_tree, step, self._fill_analyses)

    def ana_restore(self) -> None:
        """The testbench's analyses as it has them; the added ones stay."""

        self.setup.analyses = (an.from_testbench(self._schematic_text())
                               + [a for a in self.setup.analyses if not a.tb])
        self._fill_analyses()

    def ana_show(self) -> None:
        """The .control block that runs, read only."""

        self._read_mc()
        text = an.apply(an.control_text(self._schematic_text()), self.setup.analyses, f"{self.cell}.raw")
        text = simenv.add_measurements(text, self.setup.outputs, self.setup.wave, self.setup.wave_plot)
        w = tk.Toplevel(self)
        w.title(f"ngspice commands: {self.lib}/{self.cell}")
        txt = tk.Text(w, width=90, height=24, font=style.MONO, wrap="none")
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", text)
        txt.configure(state="disabled")

    def open_raw(self) -> None:
        """The waveforms of the last nominal run (its .raw file) in the viewer."""

        d = self.ws.sim_dir(self.lib, self.cell) / (f"nominal.{self.setup.name}" if self.setup.name else "nominal")
        raws = sorted(d.glob("*/*.raw"))
        if not raws:
            messagebox.showinfo("FOSSEDAlab", "Run nominal first: its waveforms are kept for viewing.", parent=self)
            return
        from .waveviewer import open_viewer
        open_viewer(self, d, f"Waveforms: {self.lib}/{self.cell}, nominal",
                    [self.setup.wave] if self.setup.wave else None)

    # --- parametric sweep -----------------------------------------------------------------

    def _fill_sweep(self) -> None:
        t = self.sw_tree
        t.delete(*t.get_children())
        for i, v in enumerate(self.setup.sweep.vars):
            try:
                n = str(len(v.points()))
            except ValueError:
                n = "error"
            t.insert("", "end", iid=str(i), text=v.name + ("" if v.enabled else "  (off)"),
                     values=(an.MODES.get(v.mode, v.mode), v.summary(), n))
        self._sweep_count()

    def _sweep_count(self) -> None:
        self.setup.sweep.corners = bool(self.sw_corners.get())
        self._read_corners()
        try:
            n = len(simenv.sweep_jobs(self.setup))
            self.sw_count.configure(text=f"{n} runs", style="Head.TLabel")
        except ValueError as e:
            self.sw_count.configure(text=str(e) if self.setup.sweep.vars else "", style="Fail.TLabel")

    def _sweep_names(self) -> list[str]:
        return list(self.setup.variables) + [an.TEMP]

    def sw_add(self) -> None:
        d = SweepDialog(self, an.SweepVar(""), self._sweep_names())
        if d.result:
            self.setup.sweep.vars.append(d.result)
            self._fill_sweep()

    def sw_edit(self) -> None:
        i = self._sel_index(self.sw_tree)
        if i is None:
            return
        d = SweepDialog(self, self.setup.sweep.vars[i], self._sweep_names())
        if d.result:
            self.setup.sweep.vars[i] = d.result
            self._fill_sweep()
            self.sw_tree.selection_set(str(i))

    def sw_del(self) -> None:
        i = self._sel_index(self.sw_tree)
        if i is not None:
            del self.setup.sweep.vars[i]
            self._fill_sweep()

    # --- variables ----------------------------------------------------------------------

    def var_add(self) -> None:
        d = RowDialog(self, "Design variable", [("name", "Name", "text", None),
                                                 ("value", "Value", "text", None)], {})
        if d.result and d.result["name"].strip():
            self._read_corners()
            self.setup.variables[d.result["name"].strip()] = d.result["value"].strip()
            self._fill_vars()
            self._fill_corners()

    def var_edit(self) -> None:
        sel = self.var_tree.selection()
        if not sel:
            return
        k = sel[0]
        d = RowDialog(self, f"Design variable {k}", [("value", "Value", "text", None)],
                      {"value": self.setup.variables[k]})
        if d.result:
            self.setup.variables[k] = d.result["value"].strip()
            self._fill_vars()

    def var_del(self) -> None:
        sel = self.var_tree.selection()
        if sel:
            self._read_corners()
            self.setup.variables.pop(sel[0], None)
            self._fill_vars()
            self._fill_corners()

    def var_scan(self) -> None:
        sch = self.ws.view_path(self.lib, self.cell, "schematic")
        found = simenv.scan_variables(sch.read_text(errors="replace")) if sch.is_file() else {}
        for k, v in found.items():
            self.setup.variables.setdefault(k, v)
        self._fill_vars()
        self._say(f"{len(found)} variables found in the schematic: {', '.join(found) or 'none'}")

    # --- outputs ------------------------------------------------------------------------

    OUT_SPEC = [("name", "Name", "text", None),
                ("expr", "Expression (empty: printed by the testbench)", "text", None),
                ("label", "Label", "text", None),
                ("min", "Lower limit (spec)", "text", None), ("max", "Upper limit (spec)", "text", None),
                ("scale", "Scale (shown = value × scale)", "text", None), ("unit", "Unit", "text", None)]

    def _out_from(self, r: dict) -> simenv.Output:
        return simenv.Output(r["name"].strip().lower(), r["label"].strip(), _num(r["min"]), _num(r["max"]),
                          _num(r["scale"]) or 1.0, r["unit"].strip(), r["expr"].strip())

    def out_add(self) -> None:
        d = RowDialog(self, "Output", self.OUT_SPEC, {"scale": 1})
        if d.result and d.result["name"].strip():
            self.setup.outputs.append(self._out_from(d.result))
            self._fill_outputs()

    def out_edit(self) -> None:
        i = self._sel_index(self.out_tree)
        if i is None:
            return
        o = self.setup.outputs[i]
        vals = {f.name: getattr(o, f.name) for f in fields(o)}
        vals["scale"] = f"{o.scale:g}".replace("e+0", "e").replace("e+", "e").replace("e-0", "e-")   # 1e6, not 1000000.0
        for k in ("min", "max"):
            vals[k] = "" if vals[k] is None else f"{vals[k]:g}"
        d = RowDialog(self, f"Output {o.name}", self.OUT_SPEC, vals)
        if d.result:
            self.setup.outputs[i] = self._out_from(d.result)
            self._fill_outputs()

    def open_calculator(self) -> None:
        """Measurements without writing ngspice: see calculator_window.py."""

        from .calculator_window import CalculatorWindow

        def added(o):
            self._fill_outputs()
            self._say(f"output {o.name} added by the calculator")

        return CalculatorWindow(self, self.ws, self.lib, self.cell, self.setup, on_add=added)

    def out_del(self) -> None:
        i = self._sel_index(self.out_tree)
        if i is not None:
            del self.setup.outputs[i]
            self._fill_outputs()

    def out_from_last(self) -> None:
        if not self.last or not self.last.results:
            messagebox.showinfo("FOSSEDAlab", "Run the testbench once (Run nominal) first.", parent=self)
            return
        have = {o.name for o in self.setup.outputs}
        names = sorted({k for r in self.last.results for k in r.values} - have)
        for n in names:
            self.setup.outputs.append(simenv.Output(n))
        self._fill_outputs()
        self._say(f"added {len(names)} outputs: {', '.join(names)}")

    # --- corners ------------------------------------------------------------------------

    def cor_add(self) -> None:
        self._read_corners()
        self.setup.corners.append(simenv.Corner(f"corner{len(self.setup.corners) + 1}"))
        self._fill_corners()

    def cor_dup(self) -> None:
        self._read_corners()
        i = self.sel_corner if self.sel_corner is not None else len(self.setup.corners) - 1
        if i < 0:
            return
        c = self.setup.corners[i]
        self.setup.corners.insert(i + 1, c.copy(name=c.name + "_copy"))
        self._fill_corners()

    def cor_del(self) -> None:
        self._read_corners()
        if self.sel_corner is None:
            messagebox.showinfo("FOSSEDAlab", "Click the name of the corner to delete first.", parent=self)
            return
        del self.setup.corners[self.sel_corner]
        self.sel_corner = None
        self._fill_corners()

    def cor_standard(self) -> None:
        d = RowDialog(self, "Standard corner set", [
            ("temps", "Temperatures (°C)", "text", None),
            ("var", "Supply variable", "text", None),
            ("values", "Supply values", "text", None)],
            {"temps": "-40 27 125", "var": "vdd", "values": "1.08 1.2 1.32"})
        if not d.result:
            return
        temps = [float(t) for t in d.result["temps"].split()]
        var = d.result["var"].strip()
        vals = d.result["values"].split() or [""]
        rows = []
        fams = simenv.families(self.ws.pdk)
        for m in fams[0].sections:
            for t in temps:
                for v in vals:
                    name = f"{fams[0].short(m)}_{t:g}C" + (f"_{v}V" if var and v else "")
                    rows.append(simenv.Corner(
                        name, True, {f.name: m if f is fams[0] else f.with_.get(m, f.typical) for f in fams},
                        t, {var: v} if var and v else {}))
        if messagebox.askyesno("FOSSEDAlab", f"Replace the corner table with {len(rows)} corners?", parent=self):
            if var and var not in self.setup.variables:
                self.setup.variables[var] = vals[len(vals) // 2]
                self._fill_vars()
            self.setup.corners = rows
            self._fill_corners()

    # --- running ------------------------------------------------------------------------

    def _read_mc(self, quiet: bool = False) -> bool:
        self._read_corners()
        self.setup.wave = self.wave_var.get().strip()
        self.setup.wave_logx = bool(self.wave_log.get())
        self.setup.wave_logy = bool(self.wave_logy.get())
        self.setup.wave_plot = self.wave_plot.get().strip()
        self.setup.sweep.corners = bool(self.sw_corners.get())
        try:
            self.setup.montecarlo = simenv.MonteCarlo(int(self.mc_runs.get()), self.mc_var.get(),
                                                   int(self.mc_seed.get()), int(self.mc_jobs.get()),
                                                   bool(self.mc_keep.get()), int(self.mc_keep_runs.get() or 20))
            return True
        except ValueError:
            if not quiet:
                messagebox.showerror("FOSSEDAlab", "Monte Carlo: runs, seed and jobs must be integers.", parent=self)
            return False

    # --- the setup changed outside this window (the AI assistant, another window) -----------

    def _disk_digest(self) -> str:
        try:
            return hashlib.sha1(simenv.Setup.path(self.ws, self.lib, self.cell, self.setup.name).read_bytes()).hexdigest()
        except OSError:
            return ""

    def _mark_clean(self) -> None:
        """What is on disk and in this window now agree."""
        self._disk = self._disk_digest()
        self._mem = json.dumps(self.setup.to_json(), sort_keys=True)

    def _dirty(self) -> bool:
        """Edits in this window that are not saved yet."""
        if not self._read_mc(quiet=True):
            return True
        return json.dumps(self.setup.to_json(), sort_keys=True) != getattr(self, "_mem", "")

    def check_outside(self) -> bool:
        """If the setup's file changed since this window loaded or saved it, load it
        again; with unsaved edits here, ask first. True if it was reloaded."""

        if self.busy or not hasattr(self, "_disk"):
            return False
        now = self._disk_digest()
        if now == self._disk or not now:
            return False
        name = self.setup.name or "default"
        if self._dirty() and not messagebox.askyesno(
                "FOSSEDAlab", f"The setup '{name}' was changed outside this window (by the AI assistant, "
                "or in another window).\n\nLoad the new version? Your changes here since the last save are lost.\n"
                "(No: keep yours; saving replaces the other version.)", parent=self):
            self._disk = now                # asked once per outside change
            return False
        try:
            self.setup = simenv.Setup.load(self.ws, self.lib, self.cell, self.setup.name)
        except flows.FlowError as e:
            self._say(str(e))
            return False
        self._fill_all()
        self._mark_clean()
        self._say(f"setup '{name}' reloaded: it was changed outside this window")
        return True

    def save(self, quiet: bool = False) -> None:
        if not self._read_mc():
            return
        self.check_outside()                # never overwrite a newer version unasked
        if self.ws.readonly:
            if not quiet:
                messagebox.showinfo("FOSSEDAlab", "Read-only workspace: the setup is used but not saved.",
                                    parent=self)
            return
        p = self.setup.save(self.ws, self.lib, self.cell)
        self._mark_clean()
        self._say(f"setup saved: {p}")

    def run(self, kind: str) -> None:
        if self.busy:
            return
        if not self._read_mc():
            return
        self._fill_analyses()       # the schematic may have been edited meanwhile
        self.save(quiet=True)
        # closed dialogs leave Tk variables in reference cycles: free them here, not
        # in the worker thread (Tk objects must die in the main thread)
        gc.collect()
        self.busy = True
        self.progress.configure(value=0, maximum=1)
        self._say(f"--- {kind} ---")
        setup = self.setup

        def work():
            echo = lambda s: self.q.put(("log", s))  # noqa: E731
            prog = lambda a, b: self.q.put(("prog", (a, b)))  # noqa: E731
            try:
                if kind == "corners":
                    rs = simenv.run_corners(self.ws, self.lib, self.cell, setup, echo, prog)
                elif kind == "montecarlo":
                    rs = simenv.run_montecarlo(self.ws, self.lib, self.cell, setup, echo, prog)
                elif kind == "sweep":
                    rs = simenv.run_sweep(self.ws, self.lib, self.cell, setup, echo, prog)
                else:
                    rs = simenv.run_nominal(self.ws, self.lib, self.cell, setup, echo)
                self.q.put(("done", rs))
            except (flows.FlowError, OSError, ValueError) as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self._say(val)
                elif kind == "prog":
                    self.progress.configure(value=val[0], maximum=val[1])
                elif kind == "done":
                    self.busy = False
                    self.show_results(val)
                elif kind == "error":
                    self.busy = False
                    self._say("ERROR: " + val)
                    messagebox.showerror("FOSSEDAlab", val, parent=self)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(150, self._poll)

    def _say(self, s: str) -> None:
        self.log.insert("end", s + "\n")
        self.log.see("end")

    # --- results ------------------------------------------------------------------------

    def show_results(self, rs: simenv.RunSet) -> None:
        self.last = rs
        self.nb.select(len(self.nb.tabs()) - 1)
        t = self.res_tree
        t.delete(*t.get_children())
        outs = rs.outputs or [simenv.Output(n) for n in sorted({k for r in rs.results for k in r.values})]
        failed = sum(1 for r in rs.results if not r.ok)
        if rs.kind == "montecarlo":
            y = rs.yield_()
            self.res_title.configure(text=(
                f"Monte Carlo ({rs.variation}), {len(rs.results)} runs"
                + (f", {failed} failed" if failed else "")
                + (f".  Yield (all specs met): {y * 100:.1f} %" if y is not None else "")))
            cols = ("output", "mean", "std", "min", "max", "spec", "pass")
            heads = ("Output", "Mean", "σ", "Min", "Max", "Spec", "Pass %")
            self._columns(cols, heads)
            for o in outs:
                st = rs.stats(o.name)
                if not st:
                    t.insert("", "end", iid=o.name, values=(o.label or o.name, "no data", "", "", "", "", ""))
                    continue
                xs = rs.column(o.name)
                npass = sum(1 for x in xs if o.passes(x))
                spec = self._spec(o)
                tag = () if spec == "" else (("pass",) if npass == len(xs) else ("fail",))
                sh = o.shown_stats(st)
                t.insert("", "end", iid=o.name, tags=tag, values=(
                    self._label(o), simenv.fmt(sh["mean"]), simenv.fmt(sh["std"]),
                    simenv.fmt(sh["min"]), simenv.fmt(sh["max"]), spec,
                    f"{100 * npass / len(xs):.1f}" if spec else ""))
            if outs:
                t.selection_set(outs[0].name)
            if (Path(rs.run_dir) / "waves.png").is_file():
                t.insert("", "end", iid="__waves", values=("Waveforms: all runs (click)",))
            self._show_hist()
            return
        else:
            what = {"corners": "Corners", "sweep": "Parametric sweep, columns: "
                    + " / ".join((["corner"] if rs.corners else []) + rs.swept())}.get(rs.kind, "Nominal run")
            self.res_title.configure(text=f"{what}: {len(rs.results)} run(s)" + (f", {failed} failed" if failed else "")
                                     + ("   (click an output to plot it)" if rs.kind == "sweep" else ""))
            cols = ("output", "spec", *[r.name for r in rs.results])
            heads = ("Output", "Spec", *[self._head(rs, r.name) for r in rs.results])
            self._columns(cols, heads)
            for o in outs:
                vals = [r.values.get(o.name) for r in rs.results]
                cells = []
                worst = True
                for v in vals:
                    p = o.passes(v)
                    worst = worst and (p is not False)
                    cells.append(simenv.fmt(o.show(v)) + (" ✘" if p is False else ""))
                spec = self._spec(o)
                t.insert("", "end", iid=o.name, values=(self._label(o), spec, *cells),
                         tags=(() if not spec else (("pass",) if worst else ("fail",))))
            if outs:
                t.selection_set(outs[0].name)
        if (Path(rs.run_dir) / "waves.png").is_file():
            t.insert("", "end", iid="__waves", values=("Waveforms: all runs (click)",))
        self._show_hist()

    @staticmethod
    def _head(rs: simenv.RunSet, name: str) -> str:
        """A result column's title: the job's name, or for a sweep only its values ("1u / -40")."""
        if name not in rs.points:
            return name
        return " / ".join(([rs.corners[name]] if name in rs.corners else []) + list(rs.points[name].values()))

    def _columns(self, cols, heads) -> None:
        t = self.res_tree
        t.configure(columns=cols)
        for c, h in zip(cols, heads):
            t.heading(c, text=h)
            t.column(c, width=220 if c == "output" else max(80, 8 * len(h) + 16),
                     anchor="w" if c == "output" else "e", stretch=c == "output")

    @staticmethod
    def _label(o: simenv.Output) -> str:
        return (o.label or o.name) + (f" ({o.unit})" if o.unit else "")

    @staticmethod
    def _spec(o: simenv.Output) -> str:
        if o.min is not None and o.max is not None:
            return f"{o.min:g} .. {o.max:g}"
        if o.min is not None:
            return f">= {o.min:g}"
        if o.max is not None:
            return f"<= {o.max:g}"
        return ""

    def _show_hist(self) -> None:
        """The picture of the selected output: histogram (Monte Carlo) or bars (corners)."""
        if not self.last or self.last.kind == "nominal":
            return
        sel = self.res_tree.selection()
        if not sel:
            return
        prefix = {"montecarlo": "hist", "sweep": "sweep"}.get(self.last.kind, "bars")
        name = "waves" if sel[0] == "__waves" else f"{prefix}_{sel[0]}"
        png = Path(self.last.run_dir) / f"{name}.png"
        if png.is_file():
            self.hist.show(png)

    def open_csv(self) -> None:
        if self.last:
            tools.open_editor(Path(self.last.run_dir) / "results.csv")

    def open_folder(self) -> None:
        if self.last:
            tools.open_terminal(Path(self.last.run_dir))

    def open_waves(self) -> None:
        """The waveform viewer on the runs shown in Results (every run of them)."""
        if not self.last:
            messagebox.showinfo("FOSSEDAlab", "Run something first (Run nominal, corners...).", parent=self)
            return
        from .waveviewer import open_viewer
        what = {"corners": "corners", "montecarlo": "Monte Carlo", "sweep": "sweep"}.get(self.last.kind, "nominal")
        sel = [self.setup.wave] if self.setup.wave else None
        open_viewer(self, Path(self.last.run_dir), f"Waveforms: {self.lib}/{self.cell}, {what}", sel)

    def open_schematic(self) -> None:
        tools.open_xschem(self.ws, self.ws.view_path(self.lib, self.cell, "schematic"))
