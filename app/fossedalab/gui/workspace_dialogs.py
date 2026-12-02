"""New workspace and Import libraries dialogs of the Library Manager."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .. import libimport, pdks
from ..workspace import Workspace, check_name
from . import style

WS_PARENT = Path.home() / "fossedalab-workspaces"


def _short(p: Path) -> str:
    s, home = str(p), str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


class _Base(tk.Toplevel):
    def __init__(self, master, title: str, ok: str):
        super().__init__(master)
        self.title(title)
        self.transient(master)
        self.result = None
        self.body = ttk.Frame(self, padding=12)
        self.body.pack(fill="both", expand=True)
        self.msg = ttk.Label(self, text="", foreground=style.WARN,
                             wraplength=520, justify="left")
        self.msg.pack(fill="x", padx=12)
        btns = ttk.Frame(self, padding=(12, 6, 12, 12))
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right")
        self.ok_btn = ttk.Button(btns, text=ok, style="Accent.TButton", command=self._ok)
        self.ok_btn.pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())

    def run(self):
        self.grab_set()
        self.wait_window()
        return self.result

    def _ok(self) -> None:
        raise NotImplementedError


class NewWorkspaceDialog(_Base):
    """Result: (folder, pdk, import_after)."""

    def __init__(self, master, pdk: str = pdks.DEFAULT):
        super().__init__(master, "New workspace", "Create")
        b = self.body
        ttk.Label(b, text="A workspace holds your libraries, their simulations and verification runs.\n"
                          "You can switch between workspaces with File > Recent workspaces.",
                  justify="left").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Label(b, text="Name:").grid(row=1, column=0, sticky="w")
        self.name = tk.StringVar()
        e = ttk.Entry(b, textvariable=self.name, width=30)
        e.grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Label(b, text="Folder:").grid(row=2, column=0, sticky="w")
        self.folder = tk.StringVar()
        ttk.Entry(b, textvariable=self.folder, width=48).grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Button(b, text="Browse...", command=self._browse).grid(row=2, column=2, padx=(6, 0))
        ttk.Label(b, text="PDK:").grid(row=3, column=0, sticky="w")
        self.pdk_names = []
        labels = []
        for n in pdks.names():
            try:
                p = pdks.get(n)
            except (KeyError, ValueError):
                continue
            if p.root.is_dir():
                self.pdk_names.append(n)
                labels.append(f"{n}: {pdks.describe(p)}")
        self.pdk_label = tk.StringVar(value=next((l for n, l in zip(self.pdk_names, labels) if n == pdk),
                                                 labels[0] if labels else ""))
        ttk.Combobox(b, textvariable=self.pdk_label, values=labels, state="readonly", width=56).grid(
            row=3, column=1, columnspan=2, sticky="w", pady=3)
        ttk.Label(b, text="Fixed once the workspace exists. For another PDK, create another workspace "
                          "and import your libraries into it.", foreground=style.MUTED).grid(
            row=4, column=1, columnspan=2, sticky="w")
        self.import_after = tk.BooleanVar(value=False)
        ttk.Checkbutton(b, text="Import libraries into it after creating it",
                        variable=self.import_after).grid(row=5, column=1, sticky="w", pady=(6, 0))
        b.columnconfigure(1, weight=1)
        self._auto = True
        self.name.trace_add("write", lambda *a: self._name_changed())
        self.folder.trace_add("write", lambda *a: self._check())
        self.bind("<Return>", lambda e: self._ok())
        e.focus_set()
        self._check()

    def _name_changed(self) -> None:
        if self._auto:
            n = self.name.get().strip()
            self.folder.set(_short(WS_PARENT / n) if n else "")

    def _browse(self) -> None:
        d = filedialog.askdirectory(parent=self, title="Folder for the new workspace",
                                    initialdir=str(WS_PARENT if WS_PARENT.is_dir() else Path.home()),
                                    mustexist=False)
        if d:
            p = Path(d)
            # an empty folder is used as it is; otherwise the workspace goes inside it
            if p.is_dir() and any(p.iterdir()) and self.name.get().strip():
                p = p / self.name.get().strip()
            self._auto = False
            self.folder.set(_short(p))

    def _problems(self) -> tuple[list[str], list[str]]:
        errs, warns = [], []
        name = self.name.get().strip()
        if not name:
            return ["Give the workspace a name."], []
        try:
            check_name(name, "workspace name")
        except ValueError as e:
            errs.append(str(e))
        folder = self.folder.get().strip()
        if not folder:
            errs.append("Choose a folder.")
            return errs, warns
        p = Path(folder).expanduser()
        errs += libimport.check_new_workspace(p)
        if libimport.outside_home(p):
            warns.append("This folder is outside your home: the tools only see it if your "
                         "administrator made it visible (FOSSEDALAB_BINDS).")
        return errs, warns

    def _check(self) -> None:
        errs, warns = self._problems()
        self.msg.configure(text="\n".join(errs + warns))
        self.ok_btn.state(["disabled"] if errs else ["!disabled"])

    def _ok(self) -> None:
        errs, _ = self._problems()
        if errs:
            self._check()
            return
        self.result = (Path(self.folder.get().strip()).expanduser(), self.pdk(), self.import_after.get())
        self.destroy()

    def pdk(self) -> str:
        return self.pdk_label.get().split(":", 1)[0] or pdks.DEFAULT


class ImportDialog(_Base):
    """Result: (Source, picks {source name: name here}, how)."""

    HOW = [("copy", "Copy (an independent copy in this workspace; can be renamed)"),
           ("link", "Link (use the original folder: changes are shared with the source)"),
           ("include", "Include the whole workspace (read only: e.g. your teacher's libraries)")]

    def __init__(self, master, ws: Workspace, recent: list[Path]):
        super().__init__(master, "Import libraries", "Import")
        self.ws = ws
        self.src: libimport.Source | None = None
        b = self.body
        ttk.Label(b, text="From:").grid(row=0, column=0, sticky="w")
        self.path = tk.StringVar()
        others = [_short(p) for p in recent if p.resolve() != ws.root.resolve()]
        cb = ttk.Combobox(b, textvariable=self.path, values=others, width=50)
        cb.grid(row=0, column=1, sticky="ew", pady=3)
        cb.bind("<<ComboboxSelected>>", lambda e: self._load())
        cb.bind("<Return>", lambda e: self._load())
        bb = ttk.Frame(b)
        bb.grid(row=0, column=2, padx=(6, 0))
        ttk.Button(bb, text="Workspace...", command=self._browse_ws).pack(side="left")
        ttk.Button(bb, text="Folder...", command=self._browse_dir).pack(side="left", padx=(4, 0))
        self.kind = ttk.Label(b, text="Pick a workspace (a folder with fossedalab.lib), a library folder, "
                                      "or a folder holding libraries.", foreground=style.MUTED)
        self.kind.grid(row=1, column=1, columnspan=2, sticky="w", pady=(0, 6))

        self.table = ttk.Frame(b)
        self.table.grid(row=2, column=0, columnspan=3, sticky="nsew")
        self.rows: dict[str, tuple[tk.BooleanVar, tk.StringVar]] = {}
        self.entries: dict[str, ttk.Entry] = {}

        self.how = tk.StringVar(value="copy")
        hf = ttk.LabelFrame(b, text="How", padding=6)
        hf.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.how_buttons = {}
        for key, text in self.HOW:
            rb = ttk.Radiobutton(hf, text=text, value=key, variable=self.how, command=self._refresh)
            rb.pack(anchor="w")
            self.how_buttons[key] = rb
        b.columnconfigure(1, weight=1)
        b.rowconfigure(2, weight=1)
        self._check()

    # --- source ------------------------------------------------------------------

    def _browse_ws(self) -> None:
        f = filedialog.askopenfilename(parent=self, title="The workspace's fossedalab.lib",
                                       initialdir=str(Path.home()),
                                       filetypes=[("Library definitions", "fossedalab.lib fosslab.lib"),
                                                  ("All files", "*")])
        if f:
            self.path.set(_short(Path(f).parent))
            self._load()

    def _browse_dir(self) -> None:
        d = filedialog.askdirectory(parent=self, title="A library folder, or a folder holding libraries",
                                    initialdir=str(Path.home()), mustexist=True)
        if d:
            self.path.set(_short(Path(d)))
            self._load()

    def load(self, path: Path) -> None:
        self.path.set(_short(path))
        self._load()

    def _load(self) -> None:
        for w in self.table.winfo_children():
            w.destroy()
        self.rows.clear()
        self.entries.clear()
        self.src = None
        text = self.path.get().strip()
        if not text:
            self._check()
            return
        try:
            self.src = libimport.scan(Path(text).expanduser())
        except (OSError, ValueError) as e:
            self.kind.configure(text=str(e), foreground=style.MUTED)
            self._check()
            return
        what = ("Workspace" if self.src.kind == "workspace" else "Folder") + f": {len(self.src.libs)} libraries"
        if self.src.pdk:
            what += f", PDK {self.src.pdk}"
        self.kind.configure(text=what)
        here = {l.name for l in self.ws.libraries()}
        for c, head in enumerate(("Import", "Library", "Cells", "Name here", "")):
            ttk.Label(self.table, text=head, style="Head.TLabel").grid(row=0, column=c, sticky="w", padx=4)
        for r, lib in enumerate(self.src.libs, start=1):
            on = tk.BooleanVar(value=lib.name not in here)
            name = tk.StringVar(value=lib.name)
            ttk.Checkbutton(self.table, variable=on, command=self._refresh).grid(row=r, column=0)
            ttk.Label(self.table, text=lib.name).grid(row=r, column=1, sticky="w", padx=4)
            ttk.Label(self.table, text=str(lib.cells)).grid(row=r, column=2, sticky="e", padx=4)
            e = ttk.Entry(self.table, textvariable=name, width=18)
            e.grid(row=r, column=3, sticky="w", padx=4, pady=1)
            name.trace_add("write", lambda *a: self._refresh())
            note = "already here" if lib.name in here else ""
            ttk.Label(self.table, text=note, foreground=style.MUTED).grid(row=r, column=4, sticky="w")
            self.rows[lib.name] = (on, name)
            self.entries[lib.name] = e
        self._refresh()

    # --- checks ------------------------------------------------------------------

    def picks(self) -> dict[str, str]:
        how = self.how.get()
        out = {}
        for key, (on, name) in self.rows.items():
            if on.get():
                out[key] = name.get().strip() if how == "copy" else key
        return out

    def _refresh(self) -> None:
        how = self.how.get()
        other = self.src.other_pdk(self.ws) if self.src else None
        include_ok = self.src is not None and self.src.kind == "workspace" and not other
        self.how_buttons["include"].state(["!disabled"] if include_ok else ["disabled"])
        self.how_buttons["link"].state(["disabled"] if other else ["!disabled"])
        if (how == "include" and not include_ok) or (how == "link" and other):
            self.how.set("copy")
            how = "copy"
        for w in self.entries.values():
            w.state(["!disabled"] if how == "copy" else ["disabled"])
        self._check()

    def _check(self) -> None:
        if self.src is None:
            self.msg.configure(text="")
            self.ok_btn.state(["disabled"])
            return
        how = self.how.get()
        picks = self.picks()
        errs = libimport.problems(self.ws, self.src, picks, how)
        warns = []
        other = self.src.other_pdk(self.ws)
        if other:
            warns.append(f"These libraries are for {other}; this workspace is for {self.ws.pdk_name}. "
                         "They are copied without their layouts, and their devices must be replaced "
                         "(the cells are listed after the import).")
        if how == "include":
            hidden = libimport.shadowed(self.ws, self.src)
            if hidden:
                warns.append(f"Already here, so the source's are not used: {', '.join(hidden)}.")
        else:
            for lib, need in libimport.missing(self.ws, self.src, picks).items():
                warns.append(f"{lib} uses {', '.join(sorted(need))}: import it too, "
                             "or its instances will be missing.")
        self.msg.configure(text="\n".join(errs + warns))
        self.ok_btn.state(["disabled"] if errs else ["!disabled"])

    def _ok(self) -> None:
        if self.src is None:
            return
        how = self.how.get()
        picks = self.picks()
        if libimport.problems(self.ws, self.src, picks, how):
            self._check()
            return
        self.result = (self.src, picks, how)
        self.destroy()
