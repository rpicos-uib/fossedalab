"""ngspice's .raw files: every plot (analysis) of a file, binary or ASCII,
real or complex, several plots appended in one file (``set appendwrite``).

    plots = rawfile.read(Path("tb_opamp_ac.raw"))
    p = plots[0]; p.kind -> "ac"; p.x() -> frequencies; p.vectors["v(out)"] -> complex array
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# ngspice's plot names -> a short kind (as ngspice names the plots: ac1, tran1...)
_KINDS = (("ac analysis", "ac"), ("transient", "tran"), ("operating point", "op"), ("dc transfer", "dc"),
          ("noise spectral", "noise"), ("integrated noise", "noise"), ("pole-zero", "pz"),
          ("transfer function", "tf"), ("sensitivity", "sens"), ("distortion", "disto"))
# the type of a vector -> its unit
UNITS = {"voltage": "V", "current": "A", "frequency": "Hz", "time": "s", "decibel": "dB",
         "temp-sweep": "°C", "res-sweep": "Ω", "impedance": "Ω", "admittance": "S", "power": "W",
         "phase": "°", "voltage-density": "V/√Hz", "current-density": "A/√Hz",
         "sqr-voltage-density": "V²/Hz", "sqr-current-density": "A²/Hz", "charge": "C"}


@dataclass
class Plot:
    title: str
    name: str                                  # ngspice's "Plotname", e.g. "AC Analysis"
    complex: bool
    names: list[str] = field(default_factory=list)        # in the file's order; names[0] is the scale
    types: dict[str, str] = field(default_factory=dict)
    vectors: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        low = self.name.lower()
        return next((k for key, k in _KINDS if key in low), low.split()[0] if low else "")

    @property
    def scale(self) -> str:
        return self.names[0] if self.names else ""

    def x(self) -> np.ndarray:
        """The scale (time, frequency, swept value): always real."""
        v = self.vectors.get(self.scale, np.zeros(0))
        return v.real if np.iscomplexobj(v) else v

    def unit(self, name: str) -> str:
        return UNITS.get(self.types.get(name, ""), "")

    def signals(self) -> list[str]:
        """Every vector but the scale."""
        return self.names[1:]

    def label(self) -> str:
        n = len(self.vectors.get(self.scale, ()))
        return f"{self.name} ({n} point{'s' if n != 1 else ''})"


def _header(f) -> tuple[dict[str, str], list[tuple[str, str]], str] | None:
    """One plot's header, up to "Binary:" or "Values:"; None at the end of the file."""

    info: dict[str, str] = {}
    variables: list[tuple[str, str]] = []
    nvars = -1
    while True:
        raw = f.readline()
        if not raw:
            return None
        line = raw.decode("latin-1").rstrip("\r\n")
        if not line.strip() and not info:
            continue
        key, _, value = line.partition(":")
        k = key.strip().lower()
        if k in ("binary", "values"):
            return info, variables, k
        if k == "variables":
            nvars = int(info.get("no. variables", "0"))
            first = value.strip()
            if first:                                         # "Variables: 0 time time" on one line
                parts = first.split()
                if len(parts) >= 3:
                    variables.append((parts[1], parts[2]))
            while len(variables) < nvars:
                parts = f.readline().decode("latin-1").split()
                if len(parts) >= 3:
                    variables.append((parts[1], parts[2]))
                elif not parts:
                    break
            continue
        info[k] = value.strip()


def read(path: Path) -> list[Plot]:
    """Every plot of the file, in order."""

    plots: list[Plot] = []
    with open(path, "rb") as f:
        while True:
            h = _header(f)
            if h is None:
                break
            info, variables, fmt = h
            flags = info.get("flags", "").lower()
            cplx = "complex" in flags
            nvar = len(variables)
            npts = int(info.get("no. points", "0") or 0)
            p = Plot(info.get("title", ""), info.get("plotname", ""), cplx,
                     [n for n, _ in variables], {n: t for n, t in variables})
            if fmt == "binary":
                width = 2 if cplx else 1
                count = npts * nvar * width
                data = np.frombuffer(f.read(8 * count), dtype="<f8")
                if data.size < count:                       # cut short: keep the whole points
                    npts = data.size // (nvar * width)
                    data = data[:npts * nvar * width]
                data = data.reshape(npts, nvar, width) if npts else np.zeros((0, nvar, width))
                for i, n in enumerate(p.names):
                    p.vectors[n] = (data[:, i, 0] + 1j * data[:, i, 1]) if cplx else data[:, i, 0].copy()
            else:
                cols: list[list[complex | float]] = [[] for _ in range(nvar)]
                done = False
                for _ in range(npts):
                    if done:
                        break
                    for i in range(nvar):
                        parts: list[str] = []
                        while not parts:                     # points may be separated by blank lines
                            raw = f.readline()
                            if not raw:
                                done = True
                                break
                            parts = raw.decode("latin-1").split()
                        if done:
                            break
                        tok = parts[-1]
                        if cplx:
                            re_, _, im = tok.partition(",")
                            cols[i].append(complex(float(re_), float(im or 0)))
                        else:
                            cols[i].append(float(tok))
                for i, n in enumerate(p.names):
                    p.vectors[n] = np.array(cols[i], dtype=complex if cplx else float)
            plots.append(p)
    return plots


def run_sources(run_dir: Path) -> list[tuple[str, Path]]:
    """The .raw files of a run folder: (run name, file), one per job folder in
    the jobs' order; a folder with a .raw file of its own is one run."""

    run_dir = Path(run_dir)
    own = sorted(run_dir.glob("*.raw"))
    out: list[tuple[str, Path]] = [(run_dir.name, r) for r in own]
    dirs = sorted(p for p in run_dir.iterdir() if p.is_dir()) if run_dir.is_dir() else []
    try:                                       # the runs' order (corners as in the setup), from results.json
        import json
        order = {r["name"]: i for i, r in enumerate(json.loads((run_dir / "results.json").read_text()))}
        dirs.sort(key=lambda d: order.get(d.name, len(order)))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for d in dirs:
        for r in sorted(d.glob("*.raw")):
            out.append((d.name if len(list(d.glob("*.raw"))) == 1 else f"{d.name}/{r.stem}", r))
    return out
