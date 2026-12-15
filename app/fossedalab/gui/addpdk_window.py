"""Tools > Add a PDK...: describe a PDK FOSSEDAlab does not know yet.

    1 Folder       the PDK's folder (open_pdks layout), its name and title
    2 Found        what pdk-detect found, and what to check
    3 Description  the description (TOML), editable; checked as you type
    4 Save, test   save it (for me, or a file for the administrator) and run
                   the self-test: an inverter (or, without transistors, one of
                   the PDK's reference cells) through every flow
"""

from __future__ import annotations

import queue
import subprocess
import sys
import threading
import tkinter as tk
import tomllib
from pathlib import Path
from tkinter import filedialog, ttk

from .. import config, pdkdetect, pdks
from . import style

PAGES = ["1  Folder", "2  Found", "3  Description", "4  Save and test"]


def user_dir() -> Path:
    return pdks.search_dirs()[0]           # ~/.config/fossedalab/pdks


def undescribed() -> list[Path]:
    """PDK folders under $PDK_ROOT that no description points at."""
    known = set()
    for n in pdks.names():
        try:
            known.add(pdks.get(n).root.resolve())
        except (KeyError, ValueError):
            pass
    out = []
    if config.PDK_ROOT.is_dir():
        for d in sorted(config.PDK_ROOT.iterdir()):
            if (d / "libs.tech").is_dir() and d.resolve() not in known:
                out.append(d)
    return out


class AddPdkWindow(tk.Toplevel):
    def __init__(self, master, on_saved=None):
        super().__init__(master)
        self.title("Add a PDK")
        self.geometry("900x620")
        self.on_saved = on_saved
        self.found: pdkdetect.Found | None = None
        self.saved: Path | None = None
        self.proc: subprocess.Popen | None = None
        self.queue: queue.Queue = queue.Queue()

        self.steps = ttk.Label(self, style="Head.TLabel", padding=(12, 10, 12, 4))
        self.steps.pack(fill="x")
        self.book = ttk.Notebook(self, style="Wizard.TNotebook")
        self.book.pack(fill="both", expand=True, padx=12)
        self.pages = [ttk.Frame(self.book, padding=10) for _ in PAGES]
        for p, title in zip(self.pages, PAGES):
            self.book.add(p, text=title, state="hidden")
        self.msg = ttk.Label(self, text="", foreground=style.WARN, wraplength=860, justify="left")
        self.msg.pack(fill="x", padx=12, pady=(4, 0))
        bar = ttk.Frame(self, padding=12)
        bar.pack(fill="x")
        ttk.Button(bar, text="Close", command=self.close).pack(side="right")
        self.next_btn = ttk.Button(bar, text="Next ›", style="Accent.TButton", command=self.next)
        self.next_btn.pack(side="right", padx=6)
        self.back_btn = ttk.Button(bar, text="‹ Back", command=self.back)
        self.back_btn.pack(side="right")
        self._page_folder()
        self._page_found()
        self._page_text()
        self._page_test()
        self.page = 0
        self.show(0)
        self.protocol("WM_DELETE_WINDOW", self.close)

    # --- pages ----------------------------------------------------------------------------

    def _page_folder(self) -> None:
        f = self.pages[0]
        ttk.Label(f, text="A PDK in the open_pdks layout: a folder with libs.tech/<tool> (xschem, ngspice, "
                  "klayout, magic) and libs.ref/<library>. FOSSEDAlab reads what it can from it; you check "
                  "the rest.", wraplength=840, justify="left").pack(anchor="w", pady=(0, 10))
        g = ttk.Frame(f)
        g.pack(fill="x")
        ttk.Label(g, text="Folder").grid(row=0, column=0, sticky="w")
        self.folder = tk.StringVar()
        ttk.Entry(g, textvariable=self.folder, width=60).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(g, text="Browse...", command=self._browse).grid(row=0, column=2)
        ttk.Label(g, text="Name").grid(row=1, column=0, sticky="w", pady=6)
        self.name = tk.StringVar()
        ttk.Entry(g, textvariable=self.name, width=24).grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(g, text="Title").grid(row=2, column=0, sticky="w")
        self.title_var = tk.StringVar()
        ttk.Entry(g, textvariable=self.title_var, width=60).grid(row=2, column=1, sticky="w", padx=6)
        g.columnconfigure(1, weight=1)
        cands = undescribed()
        if cands:
            ttk.Label(f, text=f"Not described yet, in {config.PDK_ROOT}:", style="Head.TLabel").pack(
                anchor="w", pady=(16, 4))
            for d in cands:
                ttk.Button(f, text=d.name, command=lambda d=d: self._pick(d)).pack(anchor="w", pady=1)
        self.folder.trace_add("write", lambda *a: self._folder_changed())

    def _page_found(self) -> None:
        f = self.pages[1]
        self.found_tree = ttk.Treeview(f, columns=("what",), show="tree headings", height=11)
        self.found_tree.heading("#0", text="Part")
        self.found_tree.column("#0", width=180, stretch=False)
        self.found_tree.heading("what", text="Found")
        self.found_tree.pack(fill="x")
        ttk.Label(f, text="To check", style="Head.TLabel").pack(anchor="w", pady=(10, 2))
        self.notes = tk.Text(f, height=8, wrap="word")
        self.notes.pack(fill="both", expand=True)

    def _page_text(self) -> None:
        f = self.pages[2]
        ttk.Label(f, text="The description FOSSEDAlab will use. Change anything that is wrong "
                  "(share/pdks/ihp-sg13g2.toml explains every key).", wraplength=840).pack(anchor="w")
        self.text = tk.Text(f, wrap="none", font=style.MONO, undo=True)
        self.text.pack(fill="both", expand=True, pady=(6, 0))
        self.text.bind("<<Modified>>", self._text_changed)

    def _page_test(self) -> None:
        f = self.pages[3]
        self.where = tk.StringVar(value="me")
        lf = ttk.LabelFrame(f, text="Save it", padding=8)
        lf.pack(fill="x")
        ttk.Radiobutton(lf, text=f"For me ({user_dir()})", value="me", variable=self.where).pack(anchor="w")
        ttk.Radiobutton(lf, text="For everybody on this server: save it for me, and copy it with the "
                        "command shown below (needs sudo)", value="all", variable=self.where).pack(anchor="w")
        b = ttk.Frame(f)
        b.pack(fill="x", pady=8)
        self.save_btn = ttk.Button(b, text="Save", command=self.save)
        self.save_btn.pack(side="left")
        self.test_btn = ttk.Button(b, text="Run the self-test", command=self.run_test)
        self.test_btn.pack(side="left", padx=6)
        self.test_status = ttk.Label(b, text="", style="Muted.TLabel")
        self.test_status.pack(side="left", padx=6)
        self.log = tk.Text(f, height=16, wrap="none", font=style.MONO)
        self.log.pack(fill="both", expand=True)

    # --- folder -----------------------------------------------------------------------------

    def _browse(self) -> None:
        d = filedialog.askdirectory(parent=self, title="The PDK's folder",
                                    initialdir=str(config.PDK_ROOT if config.PDK_ROOT.is_dir() else Path.home()))
        if d:
            self.folder.set(d)

    def _pick(self, d: Path) -> None:
        self.folder.set(str(d))

    def _folder_changed(self) -> None:
        p = Path(self.folder.get().strip()).expanduser()
        if p.name:
            self.name.set(p.name)
            self.title_var.set(p.name)

    # --- navigation -------------------------------------------------------------------------

    def show(self, i: int) -> None:
        self.page = i
        for k, p in enumerate(self.pages):
            self.book.tab(p, state="normal" if k <= i else "hidden")
        self.book.select(self.pages[i])
        self.steps.configure(text="   ›   ".join(f"[{t}]" if k == i else t for k, t in enumerate(PAGES)))
        self.back_btn.state(["!disabled"] if i > 0 else ["disabled"])
        self.next_btn.state(["!disabled"] if i < len(PAGES) - 1 else ["disabled"])
        self.msg.configure(text="")

    def back(self) -> None:
        if self.page > 0:
            self.show(self.page - 1)

    def next(self) -> None:
        if self.page == 0 and not self.detect():
            return
        if self.page == 2 and self.check_text():
            return
        if self.page < len(PAGES) - 1:
            self.show(self.page + 1)

    # --- detecting --------------------------------------------------------------------------

    def detect(self) -> bool:
        folder = Path(self.folder.get().strip()).expanduser()
        name = self.name.get().strip()
        if not name or not all(c.isalnum() or c in "-_." for c in name):
            self.msg.configure(text="Give it a name: letters, digits, - _ and .")
            return False
        if name in pdks.names():
            self.msg.configure(text=f"FOSSEDAlab already knows a PDK called {name}: choose another name.")
            return False
        try:
            self.found = pdkdetect.detect(folder, name=name)
        except (OSError, ValueError) as e:
            self.msg.configure(text=str(e))
            return False
        self.found.data["title"] = self.title_var.get().strip() or name
        self._fill_found()
        self.text.delete("1.0", "end")
        self.text.insert("1.0", pdkdetect.to_toml(self.found))
        self.text.edit_modified(False)
        return True

    def _fill_found(self) -> None:
        d = self.found.data
        t = self.found_tree
        t.delete(*t.get_children())

        def row(part: str, what: str) -> None:
            t.insert("", "end", text=part, values=(what,))
        xs = d.get("xschem", {})
        row("Schematics (xschem)", xs.get("rc", "—"))
        row("Device libraries", ", ".join(lib["name"] for lib in xs.get("library", [])) or "—")
        fams = d.get("ngspice", {}).get("family", [])
        row("Models, corners", "; ".join(f"{f['name']}: {', '.join(f['sections'])}" for f in fams) or "—")
        mc = fams[0].get("montecarlo") if fams else None
        row("Monte Carlo", ", ".join(f"{k}: {v}" for k, v in mc.items()) if mc else "—")
        kl = d.get("klayout", {})
        row("Layout (KLayout tech)", kl.get("tech", "—"))
        row("DRC", "found" if kl.get("drc") else "—")
        row("LVS", "found" if kl.get("lvs") else "—")
        if d.get("pex", {}).get("from") == "lvs":
            row("Post-layout netlist", "from LVS (devices and connections, no parasitics)")
        else:
            row("PEX (magic)", d.get("magic", {}).get("rc", "—"))
        st = d.get("selftest", {})
        if st.get("kind") == "devices":
            row("Self-test cell", f"{st['layout_cell']} ({st['device']['model']}), {st['vdd']} V sine")
        else:
            row("Self-test inverter", f"{st['layout_cell']} at {st['vdd']} V" if st else "—")
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", "\n".join("• " + n for n in self.found.notes) or "Nothing.")

    # --- the description text -----------------------------------------------------------------

    def _text_changed(self, _e=None) -> None:
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.after_idle(self.check_text)

    def check_text(self) -> str:
        """The problem with the description, if any (shown below)."""
        err = ""
        try:
            data = tomllib.loads(self.text.get("1.0", "end"))
            if data.get("name") != self.name.get().strip():
                err = f"name must stay {self.name.get().strip()} (the file is called so)"
            else:
                p = pdks.Pdk(data)
                if not p.root.is_dir():
                    err = f"root: no folder {p.root}"
        except (tomllib.TOMLDecodeError, KeyError, TypeError, ValueError) as e:
            err = f"not valid: {e}"
        self.msg.configure(text=err)
        return err

    # --- saving and testing --------------------------------------------------------------------

    def save(self) -> Path | None:
        if self.check_text():
            self.show(2)
            return None
        name = self.name.get().strip()
        d = user_dir()
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{name}.toml"
        path.write_text(self.text.get("1.0", "end").rstrip() + "\n")
        pdks.get.cache_clear()
        self.saved = path
        lines = [f"Saved: {path}"]
        if self.where.get() == "all":
            lines += ["", "For everybody, the administrator runs:",
                      f"  sudo mkdir -p /etc/fossedalab/pdks && sudo cp {path} /etc/fossedalab/pdks/"]
        lines += ["", "Now run the self-test: it says what works with this PDK."]
        self.log.delete("1.0", "end")
        self.log.insert("1.0", "\n".join(lines) + "\n")
        if self.on_saved:
            self.on_saved(name)
        return path

    def run_test(self) -> None:
        if self.proc is not None:
            return
        if self.saved is None and self.save() is None:
            return
        name = self.name.get().strip()
        self.log.insert("end", f"\n$ fossedalab selftest --pdk {name}\n")
        self.test_status.configure(text="running (a few minutes)...")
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
            self.test_status.configure(
                text="all passed: create a workspace for it with File > New workspace" if rc == 0 else
                "some checks failed: fix the description (page 3), save and test again")
        else:
            self.after(200, self._poll)

    def close(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
        self.destroy()
