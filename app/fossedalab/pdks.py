"""PDK descriptions: what FOSSEDAlab needs to know about a PDK, read from a
TOML file (see docs/design-pdk.md and share/pdks/ihp-sg13g2.toml).

Files are looked up, first found wins, in
    ~/.config/fossedalab/pdks/   /etc/fossedalab/pdks/   <prefix>/share/pdks/
    and the share/pdks/ shipped next to this code.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import config

DEFAULT = "ihp-sg13g2"


SHIPPED = Path(__file__).resolve().parents[2] / "share" / "pdks"   # next to the code


def search_dirs() -> list[Path]:
    dirs = [Path.home() / ".config" / "fossedalab" / "pdks",
            Path("/etc/fossedalab/pdks"),
            config.PREFIX / "share" / "pdks",
            SHIPPED]
    return list(dict.fromkeys(dirs))


@dataclass
class Family:
    """A model file whose section a corner chooses (IHP: mos, cap, res)."""

    name: str
    label: str
    lib: str                      # regex matching the file name on the .lib line
    file: str                     # file name for a .lib line FOSSEDAlab adds
    sections: list[str]
    montecarlo: dict[str, str] = field(default_factory=dict)
    with_: dict[str, str] = field(default_factory=dict)
    known_only: bool = False      # change only lines whose section is one of ours (shared file)

    @property
    def typical(self) -> str:
        return self.sections[0] if self.sections else ""

    def short(self, section: str) -> str:
        """``mos_tt`` -> ``tt`` (for corner names)."""
        return section.removeprefix(self.name + "_")


@dataclass
class PdkLibrary:
    name: str
    dir: Path
    about: str = ""
    extra_dirs: tuple[Path, ...] = ()
    layout: Path | None = None
    examples: bool = False


class Pdk:
    def __init__(self, data: dict, source: Path | None = None):
        self.data = data
        self.source = source
        self.name: str = data["name"]
        self.title: str = data.get("title", self.name)
        root = os.path.expandvars(data.get("root", f"$PDK_ROOT/{self.name}")
                                  .replace("$PDK_ROOT", str(config.PDK_ROOT)))
        self.root = Path(root).expanduser()
        self.vdd = float(data.get("vdd", 0) or 0)
        self.std_cells: str = data.get("std_cells", "")
        self.devices: list[str] = list(data.get("devices", []))
        self.env_extra: dict[str, str] = {k: str(v) for k, v in data.get("env", {}).items()}
        ng = data.get("ngspice", {})
        self.models: str = ng.get("models", "")
        self.families = [Family(f["name"], f.get("label", f["name"]), f["lib"], f.get("file", ""),
                                list(f.get("sections", [])), dict(f.get("montecarlo", {})),
                                dict(f.get("with", {})), bool(f.get("known_only", False)))
                         for f in ng.get("family", [])]
        self.selftest: dict = dict(data.get("selftest", {}))

    def __repr__(self) -> str:
        return f"Pdk({self.name!r}, {str(self.root)!r})"

    # --- paths -------------------------------------------------------------

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @property
    def lvs_devices(self) -> dict[str, dict]:
        """Devices the LVS rules know by another name: {schematic model: {"element",
        "model", "params"}} (see flows.lvs_rewrite)."""
        return dict(self._get("klayout", "lvs_devices", {}) or {})

    def _get(self, section: str, key: str, default=None):
        return self.data.get(section, {}).get(key, default)

    def _file(self, section: str, key: str) -> Path | None:
        rel = self._get(section, key)
        return self.path(rel) if rel else None

    @property
    def xschemrc(self) -> Path | None:
        return self._file("xschem", "rc")

    @property
    def magicrc(self) -> Path | None:
        return self._file("magic", "rc")

    @property
    def pex_from(self) -> str:
        """Where the post-layout netlist comes from: "magic" (Magic's PEX, with
        parasitic capacitors) or "lvs" (the netlist KLayout's LVS extracts: the
        devices and their connections only; for devices Magic cannot extract,
        such as the memristors of a crossbar). The PDK's [pex] from = ..."""
        return str(self._get("pex", "from", "magic")).lower()

    @property
    def klayout_tech(self) -> str:
        return self._get("klayout", "tech", "")

    @property
    def spice_init_dir(self) -> Path | None:
        return self._file("ngspice", "init_dir")

    def symbol_dirs(self) -> list[Path]:
        return [self.path(p) for p in self._get("xschem", "symbol_dirs", [])]

    def libraries(self) -> list[PdkLibrary]:
        out = []
        for lib in self._get("xschem", "library", []):
            dirs = lib["dir"] if isinstance(lib["dir"], list) else [lib["dir"]]
            found = next((self.path(d) for d in dirs if self.path(d).is_dir()), None)
            if found is None:
                continue
            out.append(PdkLibrary(lib["name"], found, lib.get("about", ""),
                                  tuple(self.path(d) for d in lib.get("extra_dirs", [])),
                                  self.path(lib["layout"]) if lib.get("layout") else None,
                                  bool(lib.get("examples", False))))
        return out

    def library_layout(self, name: str) -> Path | None:
        return next((l.layout for l in self.libraries() if l.name == name), None)

    # --- corners -------------------------------------------------------------

    def family(self, name: str) -> Family | None:
        return next((f for f in self.families if f.name == name), None)

    def variations(self) -> list[str]:
        """Kinds of Monte Carlo variation: those of the main family (the transistors).
        A family without one keeps its corner's section in that variation."""
        return list(self.families[0].montecarlo) if self.families else []

    # --- commands ------------------------------------------------------------

    def command(self, key: str, **values: object) -> list[str]:
        """The [klayout] ``drc``/``lvs`` command, its placeholders filled in."""

        template = self._get("klayout", key)
        if not template:
            raise KeyError(f"the {self.name} description has no {key} command")
        values = {"root": self.root, "python": sys.executable, **values}
        return [tok.format(**{k: str(v) for k, v in values.items()}) for tok in shlex.split(template)]

    def option(self, key: str) -> list[str]:
        return shlex.split(self._get("klayout", key, "") or "")

    def env(self) -> dict[str, str]:
        """What sak-pdk would set for this PDK."""

        # PDK is the folder's name, not the description's: the PDK's own files use $PDK_ROOT/$PDK
        env = {"PDK_ROOT": str(self.root.parent), "PDK": self.root.name, "PDKPATH": str(self.root)}
        if self.spice_init_dir:
            env["SPICE_USERINIT_DIR"] = str(self.spice_init_dir)
        if self.std_cells:
            env["STD_CELL_LIBRARY"] = self.std_cells
        env.update(self.env_extra)
        return env


def _files() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for d in reversed(search_dirs()):          # later (more personal) dirs win
        if d.is_dir():
            for f in sorted(d.glob("*.toml")):
                found[f.stem] = f
    return found


def names() -> list[str]:
    return sorted(_files())


@lru_cache(maxsize=None)
def get(name: str) -> Pdk:
    f = _files().get(name)
    if f is None:
        raise KeyError(f"unknown PDK '{name}' (no {name}.toml in "
                       + ", ".join(str(d) for d in search_dirs()) + ")")
    try:
        data = tomllib.loads(f.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"{f}: {e}") from e
    data.setdefault("name", name)
    return Pdk(data, f)


_active: Pdk | None = None
_extra_keys: set[str] = set()


def _klayout_path(p: Pdk) -> str:
    """KLAYOUT_PATH with the PDK's folders instead of another PDK's: those under
    PDK_ROOT, and any PDK's libs.tech/klayout wherever it is (the container's
    default PDK when the PDK lives elsewhere)."""

    def other_pdk(e: str) -> bool:
        q = Path(e).resolve()
        return q.is_relative_to(config.PDK_ROOT.resolve()) or "libs.tech" in q.parts
    keep = [e for e in os.environ.get("KLAYOUT_PATH", "").split(":") if e and not other_pdk(e)]
    own = [p.path("libs.tech", "klayout"), p.path("libs.tech", "klayout", "tech")]
    return ":".join(keep + [str(d) for d in own if d.is_dir()])


def activate(p: Pdk) -> Pdk:
    """Work with ``p``: the programs FOSSEDAlab starts from now on get its
    variables (what sak-pdk sets: PDK, PDKPATH, SPICE_USERINIT_DIR, ...)."""

    global _active, _extra_keys
    if _active is p:
        return p
    for k in _extra_keys - set(p.env_extra):
        os.environ.pop(k, None)
    os.environ.update(p.env())
    if not p.std_cells:
        os.environ.pop("STD_CELL_LIBRARY", None)
    os.environ["KLAYOUT_PATH"] = _klayout_path(p)
    _extra_keys = set(p.env_extra)
    _active = p
    return p


def use(ws) -> Pdk:
    """Activate the PDK of workspace ``ws``."""
    return activate(ws.pdk)


def current() -> Pdk:
    """The active PDK (the workspace's; IHP SG13G2 until one is activated)."""
    if _active is None:
        return activate(get(config.PDK if config.PDK in _files() else DEFAULT))
    return _active


def default_name() -> str:
    return DEFAULT


def describe(p: Pdk) -> str:
    """One line for menus: title and what is set up."""
    parts = []
    if p.families:
        parts.append("corners")
    if p._get("klayout", "drc"):
        parts.append("DRC")
    if p._get("klayout", "lvs"):
        parts.append("LVS")
    if p.magicrc:
        parts.append("PEX")
    return f"{p.title}" + (f"  ({', '.join(parts)})" if parts else "")


def section_re(family: Family) -> re.Pattern:
    """``.lib <path/>file <section>``: group 1 is everything before the section."""
    return re.compile(r"(^\s*\.lib\s+\S*" + family.lib + r"\s+)(\S+)", re.M | re.I)
