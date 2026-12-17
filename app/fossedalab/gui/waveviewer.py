"""The waveform viewer: the signals of one run or of many (corners, Monte Carlo,
sweeps), from their ngspice .raw files.

Left: the runs (several can be chosen: their curves are drawn on top of each
other), the analysis (ac, tran, ...), and its signals with a search box. Click
a signal to plot it, Ctrl-click to add more. AC signals are complex: dB and
phase on two panels that share the frequency axis. Right: the plot, with
matplotlib's toolbar (zoom, pan, back, save as PNG), and two cursors (A: left
click, B: right click) whose values and difference are shown under it.
"""
from __future__ import annotations

import csv
import tkinter as tk
import warnings
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import numpy as np

from .. import rawfile, tools
from . import style

# clearing log axes that share x warns about limits: harmless
warnings.filterwarnings("ignore", message="Attempt to set non-positive")
MANY = 12              # more curves than this: one colour per signal, thin, no legend per run


class WaveViewer(tk.Toplevel):
    def __init__(self, master, sources: list[tuple[str, Path]], title: str = "Waveforms",
                 select: list[str] | None = None):
        super().__init__(master)
        self.title(title)
        self.geometry("1350x820")
        style.apply(self)
        self.sources = sources
        self._cache: dict[Path, list[rawfile.Plot]] = {}
        self.signals: list[str] = []            # plotted
        self.cursors: dict[str, float | None] = {"A": None, "B": None}
        self._build()
        self._fill_runs()
        if select:
            self.after(50, lambda: self._preselect(select))

    # --- layout ------------------------------------------------------------------------

    def _build(self) -> None:
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
        from matplotlib.figure import Figure

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=6, pady=6)
        left = ttk.Frame(pw)
        pw.add(left, weight=0)
        right = ttk.Frame(pw)
        pw.add(right, weight=1)

        # runs (bottom buttons packed first: they keep their room)
        self.runs_frame = ttk.Frame(left)
        self.runs_frame.pack(fill="x")
        ttk.Label(self.runs_frame, text="Runs", style="Head.TLabel").pack(anchor="w")
        rb = ttk.Frame(self.runs_frame)
        rb.pack(fill="x", side="bottom")
        ttk.Button(rb, text="All", command=lambda: self._runs_all(True)).pack(side="left")
        ttk.Button(rb, text="First", command=lambda: self._runs_all(False)).pack(side="left", padx=4)
        box = ttk.Frame(self.runs_frame)
        box.pack(fill="x")
        self.run_list = tk.Listbox(box, selectmode="extended", height=7, exportselection=False)
        ys = ttk.Scrollbar(box, orient="vertical", command=self.run_list.yview)
        self.run_list.configure(yscrollcommand=ys.set)
        self.run_list.pack(side="left", fill="x", expand=True)
        ys.pack(side="right", fill="y")
        self.run_list.bind("<<ListboxSelect>>", lambda e: self._runs_changed())

        ttk.Label(left, text="Analysis", style="Head.TLabel").pack(anchor="w", pady=(8, 0))
        self.plot_var = tk.StringVar()
        self.plot_box = ttk.Combobox(left, textvariable=self.plot_var, state="readonly", width=38)
        self.plot_box.pack(fill="x")
        self.plot_box.bind("<<ComboboxSelected>>", lambda e: self._plot_changed())

        ttk.Label(left, text="Signals (click: plot; Ctrl-click: add)", style="Head.TLabel").pack(
            anchor="w", pady=(8, 0))
        self.search = tk.StringVar()
        e = ttk.Entry(left, textvariable=self.search)
        e.pack(fill="x")
        self.search.trace_add("write", lambda *a: self._fill_signals())
        bar = ttk.Frame(left)
        bar.pack(fill="x", side="bottom", pady=(6, 0))
        ttk.Button(bar, text="Clear plot", command=self.clear).pack(side="left")
        ttk.Button(bar, text="Export CSV...", command=self.export_csv).pack(side="left", padx=4)
        ttk.Button(bar, text="Open in gaw", command=self.open_gaw).pack(side="left")
        opts = ttk.Frame(left)
        opts.pack(fill="x", side="bottom", pady=(6, 0))
        self.logx = tk.BooleanVar()
        self.logy = tk.BooleanVar()
        self.cplx = tk.StringVar(value="dB + phase")
        ttk.Checkbutton(opts, text="log x", variable=self.logx, command=self.redraw).pack(side="left")
        ttk.Checkbutton(opts, text="log y", variable=self.logy, command=self.redraw).pack(side="left", padx=4)
        ttk.Label(opts, text="complex:").pack(side="left", padx=(8, 2))
        cb = ttk.Combobox(opts, textvariable=self.cplx, state="readonly", width=12,
                          values=["dB + phase", "magnitude", "real + imag"])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.redraw())
        sbox = ttk.Frame(left)
        sbox.pack(fill="both", expand=True)
        self.sig_tree = ttk.Treeview(sbox, columns=("unit",), selectmode="extended", height=18)
        self.sig_tree.heading("#0", text="Signal")
        self.sig_tree.heading("unit", text="Unit")
        self.sig_tree.column("#0", width=250)
        self.sig_tree.column("unit", width=60, stretch=False)
        ys = ttk.Scrollbar(sbox, orient="vertical", command=self.sig_tree.yview)
        xs = ttk.Scrollbar(sbox, orient="horizontal", command=self.sig_tree.xview)
        self.sig_tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.sig_tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="we")
        sbox.rowconfigure(0, weight=1)
        sbox.columnconfigure(0, weight=1)
        self.sig_tree.bind("<<TreeviewSelect>>", lambda e: self._signals_chosen())

        # plot, toolbar, cursors
        self.readout = tk.Text(right, height=6, font=style.MONO, wrap="none", state="disabled")
        self.readout.pack(fill="x", side="bottom")
        cur = ttk.Frame(right)
        cur.pack(fill="x", side="bottom")
        self.use_cursors = tk.BooleanVar(value=True)
        ttk.Checkbutton(cur, text="Cursors (A: left click, B: right click, on the plot)",
                        variable=self.use_cursors, command=self._cursors_toggled).pack(side="left")
        ttk.Button(cur, text="Remove cursors", command=self._cursors_clear).pack(side="left", padx=8)
        self.fig = Figure(figsize=(8, 5), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        tb_frame = ttk.Frame(right)
        tb_frame.pack(fill="x", side="top")
        self.toolbar = NavigationToolbar2Tk(self.canvas, tb_frame, pack_toolbar=False)
        self.toolbar.update()
        self.toolbar.pack(side="left", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.mpl_connect("button_press_event", self._click)
        self.minsize(900, 560)

    # --- data --------------------------------------------------------------------------

    def plots_of(self, raw: Path) -> list[rawfile.Plot]:
        if raw not in self._cache:
            try:
                self._cache[raw] = rawfile.read(raw)
            except (OSError, ValueError) as e:
                self._cache[raw] = []
                self._say(f"could not read {raw.name}: {e}")
        return self._cache[raw]

    def chosen_runs(self) -> list[tuple[str, Path]]:
        sel = [int(i) for i in self.run_list.curselection()]
        return [self.sources[i] for i in sel] or self.sources[:1]

    def _plot_index(self) -> int:
        try:
            return self.plot_box.current()
        except tk.TclError:
            return -1

    def plot_for(self, raw: Path) -> rawfile.Plot | None:
        """The chosen analysis in this run's file (same position, else same name)."""
        plots = self.plots_of(raw)
        i = self._plot_index()
        if 0 <= i < len(plots):
            return plots[i]
        name = self.plot_var.get().split(" (")[0]
        return next((p for p in plots if p.name == name), None)

    # --- filling -----------------------------------------------------------------------

    def _fill_runs(self) -> None:
        self.run_list.delete(0, "end")
        for name, _ in self.sources:
            self.run_list.insert("end", name)
        if self.sources:
            self.run_list.selection_set(0)
        if len(self.sources) <= 1:
            self.runs_frame.pack_forget()
        self._runs_changed()

    def _runs_all(self, every: bool) -> None:
        self.run_list.selection_clear(0, "end")
        if every:
            self.run_list.selection_set(0, "end")
        elif self.sources:
            self.run_list.selection_set(0)
        self._runs_changed()

    def _runs_changed(self) -> None:
        runs = self.chosen_runs()
        if not runs:
            self._say("no waveforms in this run (no .raw file)")
            return
        plots = self.plots_of(runs[0][1])
        labels = [f"{p.name} ({len(p.x())} point{'s' if len(p.x()) != 1 else ''})" for p in plots]
        keep = self._plot_index()
        self.plot_box.configure(values=labels)
        if plots:
            # the first analysis with more than one point (an op has one: nothing to draw)
            first = next((i for i, p in enumerate(plots) if len(p.x()) > 1), 0)
            self.plot_box.current(keep if 0 <= keep < len(plots) else first)
            self._plot_changed(redraw=bool(self.signals))
        self._say(f"{len(runs)} run(s) shown" if len(self.sources) > 1 else "")

    def _plot_changed(self, redraw: bool = False) -> None:
        p = self.plot_for(self.chosen_runs()[0][1]) if self.sources else None
        if p is not None and not redraw:
            self.logx.set(p.kind in ("ac", "noise") and len(p.x()) > 1 and bool(np.all(p.x() > 0)))
            self.logy.set(False)
            self.signals = [s for s in self.signals if s in p.vectors]
        self._fill_signals()
        self.redraw()

    def _fill_signals(self) -> None:
        t = self.sig_tree
        t.delete(*t.get_children())
        if not self.sources:
            return
        p = self.plot_for(self.chosen_runs()[0][1])
        if p is None:
            return
        pat = self.search.get().strip().lower()
        self._filling = True
        for n in p.signals():
            if pat and pat not in n.lower():
                continue
            t.insert("", "end", iid=n, text=n, values=(p.unit(n),))
        keep = [s for s in self.signals if t.exists(s)]
        if keep:
            t.selection_set(keep)
        self._filling = False

    def _preselect(self, names: list[str]) -> None:
        p = self.plot_for(self.chosen_runs()[0][1]) if self.sources else None
        if p is None:
            return
        import re
        # an expression of the setup ("vdb(out)", "vp(out)"): its signal, v(out)
        wanted = [re.sub(r"^v(?:db|m|p|r|i)\((.*)\)$", r"v(\1)", n.strip()) for n in names]
        found = list(dict.fromkeys(n for n in wanted if n in p.vectors))
        if found:
            self.signals = found
            self._fill_signals()
            self.redraw()

    def _signals_chosen(self) -> None:
        if getattr(self, "_filling", False):
            return
        shown = set(self.sig_tree.get_children())
        chosen = list(self.sig_tree.selection())
        # signals hidden by the search stay plotted
        self.signals = [s for s in self.signals if s not in shown] + chosen
        self.redraw()

    def clear(self) -> None:
        self.signals = []
        self.sig_tree.selection_remove(*self.sig_tree.selection())
        self.redraw()

    # --- drawing -----------------------------------------------------------------------

    def curves(self) -> list[tuple[str, str, np.ndarray, np.ndarray, str]]:
        """(run, signal, x, y, unit) of everything plotted (y may be complex)."""
        out = []
        for run, raw in self.chosen_runs():
            p = self.plot_for(raw)
            if p is None:
                continue
            for s in self.signals:
                if s in p.vectors:
                    out.append((run, s, p.x(), p.vectors[s], p.unit(s)))
        return out

    def redraw(self) -> None:
        self.fig.clear()
        curves = self.curves()
        p0 = self.plot_for(self.chosen_runs()[0][1]) if self.sources else None
        if not curves or p0 is None:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "Choose a signal on the left", ha="center", va="center",
                    transform=ax.transAxes, color="#777")
            ax.set_xticks([])
            ax.set_yticks([])
            self.axes = [ax]
            self.canvas.draw_idle()
            self._update_readout()
            return
        cplx = any(np.iscomplexobj(y) for _, _, _, y, _ in curves)
        mode = self.cplx.get()
        two = cplx and mode != "magnitude"
        if two:
            ax1 = self.fig.add_subplot(211)
            ax2 = self.fig.add_subplot(212, sharex=ax1)
            self.axes = [ax1, ax2]
        else:
            self.axes = [self.fig.add_subplot(111)]
        runs = {c[0] for c in curves}
        many = len(curves) > MANY
        colours = {}
        cycle = [c["color"] for c in __import__("matplotlib").rcParams["axes.prop_cycle"]]
        for i, s in enumerate(dict.fromkeys(c[1] for c in curves)):
            colours[s] = cycle[i % len(cycle)]
        for k, (run, s, x, y, unit) in enumerate(curves):
            label = None if many else (s if len(runs) == 1 else f"{s} ({run})" if len(self.signals) > 1 else run)
            kw = dict(linewidth=0.6 if many else 1.3, alpha=0.35 if many else 1.0)
            if many:
                kw["color"] = colours[s]
            parts = self._parts(y, mode)
            for ax, (vals, _) in zip(self.axes, parts):
                ax.plot(x, vals, label=label, **kw)
        # labels
        unit0 = curves[0][4]
        names = list(dict.fromkeys(c[1] for c in curves))
        for ax, (_, what) in zip(self.axes, self._parts(curves[0][3], mode)):
            ylab = what.format(unit=unit0 or "")
            ax.set_ylabel(ylab)
            ax.grid(True, which="both", alpha=0.3)
            if self.logx.get():
                ax.set_xscale("log")
            if self.logy.get() and "dB" not in ylab and "°" not in ylab:
                ax.set_yscale("log")
        xunit = p0.unit(p0.scale)
        from matplotlib.ticker import EngFormatter
        if not self.logx.get():                        # 1 µs, 500 mV rather than 1e-6 x
            for ax in self.axes:
                ax.xaxis.set_major_formatter(EngFormatter(unit=xunit))
        for ax, (_, what) in zip(self.axes, self._parts(curves[0][3], mode)):
            if what == "{unit}" and not self.logy.get():
                ax.yaxis.set_major_formatter(EngFormatter(unit=unit0))
        self.axes[-1].set_xlabel(f"{p0.scale}" + (f" ({xunit})" if xunit else ""))
        title = ", ".join(names[:4]) + (f" (+{len(names) - 4})" if len(names) > 4 else "")
        if len(runs) > 1:
            title += f"   [{len(runs)} runs]"
        self.axes[0].set_title(title, fontsize=10)
        if not many and len(curves) > 1:
            self.axes[0].legend(fontsize=8, loc="best")
        elif many:
            from matplotlib.lines import Line2D
            self.axes[0].legend([Line2D([0], [0], color=colours[s]) for s in names], names, fontsize=8)
        self._draw_cursors()
        self.fig.tight_layout()
        self.canvas.draw_idle()
        self._update_readout()

    @staticmethod
    def _parts(y: np.ndarray, mode: str) -> list[tuple[np.ndarray, str]]:
        """What to draw of y: one or two (values, y label) pairs."""
        if not np.iscomplexobj(y):
            return [(y, "{unit}")]
        if mode == "magnitude":
            return [(np.abs(y), "|·| {unit}")]
        if mode == "real + imag":
            return [(y.real, "real {unit}"), (y.imag, "imag {unit}")]
        with np.errstate(divide="ignore"):
            db = 20 * np.log10(np.abs(y))
        return [(db, "dB"), (np.degrees(np.unwrap(np.angle(y))), "phase (°)")]

    # --- cursors -----------------------------------------------------------------------

    def _click(self, event) -> None:
        if not self.use_cursors.get() or event.inaxes is None or event.xdata is None:
            return
        if getattr(self.toolbar, "mode", "") not in ("", None) and str(self.toolbar.mode):
            return                                   # zoom or pan is on
        which = "A" if event.button == 1 else "B" if event.button == 3 else None
        if which:
            self.cursors[which] = float(event.xdata)
            self.redraw()

    def _cursors_toggled(self) -> None:
        self.redraw()

    def _cursors_clear(self) -> None:
        self.cursors = {"A": None, "B": None}
        self.redraw()

    def _draw_cursors(self) -> None:
        if not self.use_cursors.get():
            return
        for name, x in self.cursors.items():
            if x is None:
                continue
            for ax in self.axes:
                ax.axvline(x, color="#b3261e" if name == "A" else "#1b6e3a", linestyle="--", linewidth=1)
            self.axes[0].annotate(name, (x, 1), xycoords=("data", "axes fraction"), ha="center", va="bottom",
                                  fontsize=9, color="#b3261e" if name == "A" else "#1b6e3a")

    @staticmethod
    def _at(x: np.ndarray, y: np.ndarray, x0: float):
        order = np.argsort(x)
        xs = x[order]
        ys = y[order]
        if np.iscomplexobj(ys):
            return np.interp(x0, xs, ys.real) + 1j * np.interp(x0, xs, ys.imag)
        return np.interp(x0, xs, ys)

    def _fmt(self, v) -> str:
        if np.iscomplexobj(v) or isinstance(v, complex):
            mode = self.cplx.get()
            if mode == "magnitude":
                return f"{abs(v):.5g}"
            if mode == "real + imag":
                return f"{v.real:.5g}{v.imag:+.5g}j"
            with np.errstate(divide="ignore"):
                return f"{20 * np.log10(abs(v)):.4g} dB {np.degrees(np.angle(v)):.4g}°"
        return f"{v:.5g}"

    def _update_readout(self) -> None:
        lines = []
        a, b = self.cursors["A"], self.cursors["B"]
        if self.use_cursors.get() and (a is not None or b is not None):
            head = []
            if a is not None:
                head.append(f"A: x = {a:.5g}")
            if b is not None:
                head.append(f"B: x = {b:.5g}")
            if a is not None and b is not None:
                dx = b - a
                head.append(f"Δx = {dx:.5g}" + (f"   1/Δx = {1 / dx:.5g}" if dx else ""))
            lines.append("   ".join(head))
            for run, s, x, y, unit in self.curves()[:8]:
                row = f"{s}" + (f" ({run})" if len(self.chosen_runs()) > 1 else "")
                va = self._at(x, y, a) if a is not None else None
                vb = self._at(x, y, b) if b is not None else None
                if va is not None:
                    row += f"   A: {self._fmt(va)}"
                if vb is not None:
                    row += f"   B: {self._fmt(vb)}"
                if va is not None and vb is not None and not np.iscomplexobj(y):
                    row += f"   Δ = {vb - va:.5g} {unit}"
                lines.append(row)
            if len(self.curves()) > 8:
                lines.append(f"... and {len(self.curves()) - 8} more curves")
        elif self.use_cursors.get():
            lines.append("Cursors: left click on the plot for A, right click for B (with zoom and pan off).")
        self.readout.configure(state="normal")
        self.readout.delete("1.0", "end")
        self.readout.insert("1.0", "\n".join(lines))
        self.readout.configure(state="disabled")

    # --- export ------------------------------------------------------------------------

    def export_csv(self) -> None:
        curves = self.curves()
        if not curves:
            messagebox.showinfo("FOSSEDAlab", "Plot a signal first.", parent=self)
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv",
                                            filetypes=[("CSV", "*.csv")], initialfile="waveforms.csv")
        if path:
            self.write_csv(Path(path))
            self._say(f"wrote {path}")

    def write_csv(self, path: Path) -> None:
        """One row per point: run, signal, x, value (complex: real and imaginary parts)."""
        curves = self.curves()
        p0 = self.plot_for(self.chosen_runs()[0][1])
        cplx = any(np.iscomplexobj(y) for _, _, _, y, _ in curves)
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["run", "signal", p0.scale if p0 else "x"] + (["real", "imag"] if cplx else ["value"]))
            for run, s, x, y, _ in curves:
                for xi, yi in zip(x, y):
                    w.writerow([run, s, f"{xi:.9g}"] + ([f"{yi.real:.9g}", f"{yi.imag:.9g}"] if cplx
                                                         else [f"{yi:.9g}"]))

    def open_gaw(self) -> None:
        runs = self.chosen_runs()
        if runs:
            tools.open_waveforms(runs[0][1])

    def _say(self, text: str) -> None:
        if text:
            self.title(self.title().split("  —")[0] + f"  —  {text}")


def open_viewer(master, path: Path, title: str = "", select: list[str] | None = None) -> WaveViewer | None:
    """The viewer on a .raw file or a run folder (every job's .raw file)."""

    path = Path(path)
    sources = [(path.stem, path)] if path.is_file() else rawfile.run_sources(path)
    if not sources:
        messagebox.showinfo("FOSSEDAlab", f"No waveforms (.raw files) in {path}.\n"
                            "Run the simulation first. (Monte Carlo keeps them only when asked: "
                            "tab Monte Carlo.)", parent=master)
        return None
    return WaveViewer(master, sources, title or f"Waveforms: {path.name}", select)
