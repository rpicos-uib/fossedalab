"""The calculator window: pick a measurement, its signal and numbers; see the
ngspice code it makes, try it on the testbench, and add it as an output of
the Simulation Environment. See calculator.py."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .. import calculator as calc
from .. import flows, simenv
from . import style


def _float(s: str) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


class CalculatorWindow(tk.Toplevel):
    def __init__(self, master, ws, lib: str, cell: str, setup: simenv.Setup, on_add=None):
        super().__init__(master)
        self.ws, self.lib, self.cell, self.setup = ws, lib, cell, setup
        self.on_add = on_add
        self.title(f"Calculator: {lib}/{cell}")
        self.geometry("1180x800")
        self.transient(master)
        self.plots, self.volts, self.amps = calc.testbench_info(ws.view_path(lib, cell, "schematic"))
        if setup.analyses:      # with the changes made in the Simulation Environment
            self.plots = setup.plots(setup.schematic_text(ws, lib, cell))
        # what a formula can use: the testbench's own measurements, the setup's outputs
        self.results = calc.earlier_results(setup.schematic_text(ws, lib, cell), setup.outputs, self.plots)
        self.measure: calc.Measure | None = None
        self.vars: dict[str, tk.StringVar] = {}
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.added: simenv.Output | None = None
        style.apply(self)
        self._build()
        self._fill_list()
        self.after(150, self._poll)

    # --- layout ----------------------------------------------------------------------

    def _build(self) -> None:
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="What do you want to measure?", style="Banner.TLabel").pack(side="left")
        have = [calc.ANALYSES[a] for a in dict.fromkeys(p.rstrip("0123456789") for p in self.plots)]
        ttk.Label(top, style="Muted.TLabel", text=(
            "  Analyses in this testbench: " + (", ".join(have) or "none found in its .control block"))).pack(
            side="left", padx=8)

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=10)
        left = ttk.Frame(pw)
        pw.add(left, weight=0)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.tree.column("#0", width=290)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._pick())

        right = ttk.Frame(pw, padding=(12, 0, 0, 0))
        pw.add(right, weight=1)
        self.m_title = ttk.Label(right, text="", style="Head.TLabel")
        self.m_title.pack(anchor="w")
        self.m_help = ttk.Label(right, text="Choose a measurement on the left.", style="Muted.TLabel",
                                wraplength=780, justify="left")
        self.m_help.pack(anchor="w", pady=(2, 8))
        self.form = ttk.Frame(right)
        self.form.pack(fill="x")

        of = ttk.LabelFrame(right, text="The output", padding=8)
        of.pack(fill="x", pady=(10, 0))
        self.o = {k: tk.StringVar() for k in ("name", "label", "unit", "scale", "min", "max")}
        for i, (k, label, w) in enumerate((("name", "Name", 14), ("label", "Label", 26),
                                           ("unit", "Unit", 10), ("scale", "Scale", 10),
                                           ("min", "Lower limit", 10), ("max", "Upper limit", 10))):
            r, c = divmod(i, 2)
            ttk.Label(of, text=label).grid(row=r, column=2 * c, sticky="w", padx=(0 if c == 0 else 24, 6), pady=2)
            ttk.Entry(of, textvariable=self.o[k], width=w).grid(row=r, column=2 * c + 1, sticky="w")
        self.o["name"].trace_add("write", lambda *a: self._update_code())
        ttk.Label(of, style="Muted.TLabel", text=(
            "Shown value = ngspice's value × Scale (e.g. 1e-6 to show Hz as MHz). The limits are the "
            "specification, in shown units (empty: none)."), wraplength=760, justify="left").grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))

        ttk.Label(right, text="The ngspice code (added at the end of the testbench's .control block):",
                  style="Head.TLabel").pack(anchor="w", pady=(12, 2))
        self.code = tk.Text(right, height=8, font=style.MONO, wrap="none")
        self.code.pack(fill="x")
        self.result = ttk.Label(right, text="", wraplength=700, justify="left")
        self.result.pack(anchor="w", pady=(8, 0))

        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        self.add_btn = ttk.Button(bar, text="Add output", style="Accent.TButton", command=self.add)
        self.add_btn.pack(side="right", padx=6)
        self.try_btn = ttk.Button(bar, text="Try it", command=self.try_it)
        self.try_btn.pack(side="right")
        ttk.Label(bar, style="Muted.TLabel", text=(
            "Try it runs the testbench once, with the setup's design variables, and shows the value.")).pack(
            side="left")

    def _fill_list(self) -> None:
        ms = calc.measures_for(self.plots, bool(self.results))
        for a, label in calc.ANALYSES.items():
            group = [m for m in ms if m.analysis == a]
            if not group:
                continue
            self.tree.insert("", "end", iid="@" + a, text=label, open=True)
            for m in group:
                self.tree.insert("@" + a, "end", iid=m.key, text=m.title)
        if not ms:
            self.m_help.configure(text="This testbench's .control block runs no analysis the calculator knows "
                                       "(op, dc, ac, tran, noise).")

    # --- choosing ----------------------------------------------------------------------

    def _pick(self) -> None:
        sel = self.tree.selection()
        if not sel or sel[0].startswith("@"):
            return
        m = calc.MEASURES[sel[0]]
        self.measure = m
        self.m_title.configure(text=m.title)
        self.m_help.configure(text=m.help)
        for w in self.form.winfo_children():
            w.destroy()
        self.vars = {}
        self.hint = ttk.Label(self.form, text="", style="Muted.TLabel", wraplength=760, justify="left")
        self.hint.grid(row=len(m.params), column=0, columnspan=2, sticky="w", pady=(2, 0))
        for i, p in enumerate(m.params):
            ttk.Label(self.form, text=p.label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
            var = tk.StringVar(value=p.default)
            if p.kind == "formula":
                w = self._formula(var)
            elif p.kind in ("signal", "source"):
                values = self.amps if p.kind == "source" else self.volts + self.amps
                if p.default not in values and values:
                    var.set(self._guess(p.default, values))
                w = ttk.Combobox(self.form, textvariable=var, values=values, width=34)
            elif p.kind == "choice":
                w = ttk.Combobox(self.form, textvariable=var, values=p.choices, width=12, state="readonly")
            else:
                w = ttk.Entry(self.form, textvariable=var, width=14)
            w.grid(row=i, column=1, sticky="w")
            if p.hint:
                self.hint.configure(text=p.hint)
            var.trace_add("write", lambda *a: self._update_code())
            self.vars[p.key] = var
        names = {o.name for o in self.setup.outputs}
        base = m.key
        name, k = base, 2
        while name in names:
            name, k = f"{base}{k}", k + 1
        self.o["name"].set(name)
        self.o["label"].set(m.label)
        self.o["unit"].set(m.unit)
        self.o["scale"].set(f"{m.scale:g}")
        self.o["min"].set("")
        self.o["max"].set("")
        self.result.configure(text="")
        self._update_code()

    def _formula(self, var: tk.StringVar) -> ttk.Frame:
        """A formula, and the earlier results to pick from (a pick adds the name)."""

        f = ttk.Frame(self.form)
        ttk.Entry(f, textvariable=var, width=44, font=style.MONO).pack(side="left")
        ttk.Label(f, text="  add:").pack(side="left")
        labels = {f"{r.name}   ({'testbench' if r.source == 'testbench' else 'output'}, {r.plot})": r.name
                  for r in self.results}
        pick = ttk.Combobox(f, values=list(labels), width=30, state="readonly")
        pick.pack(side="left")

        def add(_e=None):
            name = labels.get(pick.get())
            if name:
                cur = var.get().rstrip()
                var.set(f"{cur} {name}".strip() if cur else name)
                pick.set("")
        pick.bind("<<ComboboxSelected>>", add)
        if not var.get() and len(self.results) >= 2:
            var.set(f"{self.results[-2].name} / {self.results[-1].name}")
        return f

    @staticmethod
    def _guess(default: str, values: list[str]) -> str:
        """The testbench's net that looks like the default (v(out) -> v(vout)...)."""

        inner = default[2:-1] if default.startswith(("v(", "i(")) else default
        for v in values:
            if v[2:-1] == inner:
                return v
        for v in values:
            if inner in v:
                return v
        return values[0]

    def _values(self) -> dict[str, str]:
        return {k: v.get() for k, v in self.vars.items()}

    def _update_code(self) -> None:
        if not self.measure:
            return
        name = self.o["name"].get().strip() or self.measure.key
        values = self._values()
        if "expr" in values and self.measure.analysis == calc.RESULTS:
            values["expr"] = calc.qualify(values["expr"], self.results, self.plots[-1] if self.plots else "")
        lines = self.measure.code(name, values, self.plots)
        self.code.delete("1.0", "end")
        self.code.insert("1.0", "\n".join(lines))

    def _output(self) -> simenv.Output | None:
        name = self.o["name"].get().strip().lower()
        if not name or not name.replace("_", "a").isalnum() or not name[0].isalpha():
            messagebox.showerror("FOSSEDAlab", "Name: letters, digits and _, starting with a letter.", parent=self)
            return None
        code = [ln.strip() for ln in self.code.get("1.0", "end").splitlines() if ln.strip()]
        if not code:
            return None
        return simenv.Output(name, self.o["label"].get().strip(), _float(self.o["min"].get()),
                             _float(self.o["max"].get()), _float(self.o["scale"].get()) or 1.0,
                             self.o["unit"].get().strip(), "; ".join(code))

    # --- trying and adding ---------------------------------------------------------------

    def try_it(self) -> None:
        o = self._output()
        if not o or self.busy:
            return
        self.busy = True
        self.try_btn.configure(state="disabled")
        self.result.configure(text="running the testbench...", foreground="")

        def work():
            try:
                self.q.put(("done", (o, *calc.try_output(self.ws, self.lib, self.cell, self.setup, o))))
            except (flows.FlowError, OSError, ValueError) as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, val = self.q.get_nowait()
                self.busy = False
                self.try_btn.configure(state="normal")
                if kind == "error":
                    self.result.configure(text="Error: " + val, foreground=style.FAIL)
                    continue
                o, values, errors = val
                v = values.get(o.name)
                if v is None:
                    msg = "No value. " + (" ".join(errors[:3]) if errors else
                                          "ngspice printed nothing for it: is the signal right, and does the "
                                          "event happen in the simulated range?")
                    self.result.configure(text=msg, foreground=style.FAIL)
                else:
                    shown = o.show(v)
                    p = o.passes(v)
                    txt = f"{o.name} = {v:.6g}" + (f"   →   {shown:.4g} {o.unit}" if o.scale != 1 or o.unit else "")
                    if o.min is not None or o.max is not None:
                        txt += "   (meets the specification)" if p else "   (misses the specification)"
                    self.result.configure(text=txt, foreground=style.FAIL if (p is False and (
                        o.min is not None or o.max is not None)) else style.PASS)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(150, self._poll)

    def add(self) -> None:
        o = self._output()
        if not o:
            return
        if o.name in {x.name for x in self.setup.outputs} and not messagebox.askyesno(
                "FOSSEDAlab", f"There is already an output {o.name}. Replace it?", parent=self):
            return
        self.setup.outputs = [x for x in self.setup.outputs if x.name != o.name] + [o]
        self.added = o
        if self.on_add:
            self.on_add(o)
        self.result.configure(text=f"Output {o.name} added to the setup (remember Save setup).",
                              foreground=style.PASS)
