"""A picture (a chart's PNG) that fits the space it is given, keeping its proportions:
it follows the window and the dividers next to it. Used for the results' charts of
the Simulation Environment and the Projects window.
"""

from __future__ import annotations

import base64
import io
import tkinter as tk
from pathlib import Path
from tkinter import ttk


class FitImage(ttk.Label):
    def __init__(self, master, **kw):
        kw.setdefault("anchor", "center")
        super().__init__(master, **kw)
        self.path: Path | None = None
        self._src = None            # the PIL image, or a tk.PhotoImage without PIL
        self._photo: tk.PhotoImage | None = None
        self._size = (0, 0)
        self._pending = None
        self.bind("<Configure>", self._on_resize)

    def show(self, png: Path | None) -> None:
        """Show this PNG (None or a missing file: nothing)."""

        self.path = Path(png) if png else None
        self._src, self._size = None, (0, 0)
        if self.path is None or not self.path.is_file():
            self._photo = None
            self.configure(image="")
            return
        try:
            from PIL import Image
            with Image.open(self.path) as im:
                self._src = im.convert("RGBA")
        except ImportError:
            self._src = tk.PhotoImage(master=self, file=str(self.path))
        except OSError:
            self.configure(image="")
            return
        self._fit()

    def _on_resize(self, _e=None) -> None:
        if self._pending:
            self.after_cancel(self._pending)
        self._pending = self.after(60, self._fit)       # once the dragging pauses

    def _fit(self) -> None:
        self._pending = None
        if self._src is None:
            return
        w, h = max(self.winfo_width() - 4, 40), max(self.winfo_height() - 4, 40)
        if isinstance(self._src, tk.PhotoImage):          # no PIL: whole-number reductions only
            iw, ih = self._src.width(), self._src.height()
            k = max(1, -(-iw // w), -(-ih // h))
            photo = self._src.subsample(k) if k > 1 else self._src
        else:
            iw, ih = self._src.size
            k = min(w / iw, h / ih)
            size = (max(1, int(iw * k)), max(1, int(ih * k)))
            if size == self._size and self._photo is not None:
                return
            from PIL import Image
            buf = io.BytesIO()
            self._src.resize(size, Image.LANCZOS).save(buf, "PNG")
            photo = tk.PhotoImage(master=self, data=base64.b64encode(buf.getvalue()))
            self._size = size
        self._photo = photo                                 # Tk keeps no reference of its own
        self.configure(image=photo)
