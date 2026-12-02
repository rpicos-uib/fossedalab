"""Replace devices: after importing libraries from another PDK's workspace,
swap its transistors for this workspace PDK's (see replace.py)."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .. import replace
from ..workspace import Workspace
from . import style


def _device_symbols(ws: Workspace) -> list[str]:
    out = []
    for prefix in ws.pdk.devices:
        lib = next((l for l in ws.pdk.libraries() if f"{l.name}/" == prefix), None)
        if lib:
            out += [f"{prefix}{p.name}" for p in sorted(lib.dir.glob("*.sym"))]
    return out


class ReplaceDialog(tk.Toplevel):
    def __init__(self, master, ws: Workspace, libs: list[str]):
        super().__init__(master)
        self.title(f"Replace devices: to {ws.pdk_name}")
        self.geometry("980x560")
        self.transient(master)
        self.ws, self.libs = ws, libs
        self.uses = replace.scan(ws, libs)
        self.rules = {r.old: r for r in replace.propose(ws, self.uses)}
        self.applied: list[str] | None = None
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=f"These schematics use devices of another PDK. Choose what replaces each one in "
                  f"{ws.pdk_name}; transistor sizes are multiplied by the scale (the ratio of the two PDKs' "
                  "minimum lengths, proposed). Leave a device empty to replace it by hand.",
                  wraplength=950, justify="left").pack(anchor="w", pady=(0, 8))
        g = ttk.Frame(f)
        g.pack(fill="x")
        for c, head in enumerate(("Device now", "Uses", "Replace by", "Scale W, L", "In")):
            ttk.Label(g, text=head, style="Head.TLabel").grid(row=0, column=c, sticky="w", padx=4)
        choices = [""] + _device_symbols(ws)
        self.vars: dict[str, tuple[tk.StringVar, tk.StringVar]] = {}
        for r, u in enumerate(self.uses, start=1):
            rule = self.rules[u.symbol]
            new = tk.StringVar(value=rule.new)
            scale = tk.StringVar(value=f"{rule.scale:g}")
            ttk.Label(g, text=f"{u.symbol}  ({u.pdk})").grid(row=r, column=0, sticky="w", padx=4, pady=1)
            ttk.Label(g, text=str(u.count)).grid(row=r, column=1, sticky="e", padx=4)
            ttk.Combobox(g, textvariable=new, values=choices, width=34).grid(row=r, column=2, sticky="w", padx=4)
            e = ttk.Entry(g, textvariable=scale, width=7)
            e.grid(row=r, column=3, sticky="w", padx=4)
            if not u.polarity:
                e.state(["disabled"])
            cells = ", ".join(u.cells[:3]) + (f" and {len(u.cells) - 3} more" if len(u.cells) > 3 else "")
            ttk.Label(g, text=cells, foreground=style.MUTED).grid(row=r, column=4, sticky="w", padx=4)
            self.vars[u.symbol] = (new, scale)
        if not self.uses:
            ttk.Label(g, text="No device of another PDK: nothing to replace.").grid(row=1, column=0, columnspan=5)
        self.log = tk.Text(f, height=12, wrap="none", font=style.MONO)
        self.log.pack(fill="both", expand=True, pady=(10, 0))
        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Apply", style="Accent.TButton", command=lambda: self.run(False)).pack(
            side="right", padx=6)
        ttk.Button(bar, text="Preview", command=lambda: self.run(True)).pack(side="right")

    def current_rules(self) -> list[replace.Rule]:
        out = []
        for old, (new, scale) in self.vars.items():
            try:
                s = float(scale.get())
            except ValueError:
                s = 1.0
            out.append(replace.Rule(old, new.get().strip(), s))
        return out

    def run(self, dry: bool) -> None:
        report = replace.apply(self.ws, self.libs, self.current_rules(), dry_run=dry)
        self.log.delete("1.0", "end")
        head = "Would change:" if dry else "Changed:"
        self.log.insert("1.0", head + "\n" + ("\n".join(report) or "(nothing)") + "\n")
        if not dry:
            self.applied = report
            left = [u.symbol for u in replace.scan(self.ws, self.libs)]
            if left:
                self.log.insert("end", "\nStill to replace by hand: " + ", ".join(left) + "\n")
