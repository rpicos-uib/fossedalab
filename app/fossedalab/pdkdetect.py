"""A first description of a PDK that FOSSEDAlab does not know, found in its
folder (open_pdks layout: libs.tech/<tool>, libs.ref/<library>/<format>).

    fossedalab pdk-detect /foss/pdks/<name>     (prints the TOML)
    Tools > Add a PDK...                        (the same, in a wizard)

What it looks for:
  xschem      libs.tech/xschem/xschemrc and its device / example libraries
              (transistors, or other primitive devices: memristors, ...)
  ngspice     the init folder (and the compiled Verilog-A models, OSDI, that
              its .spiceinit loads); model files with .lib sections, grouped into
              families (corners: tt/ss/ff/sf/fs, typ/bcs/wcs, typical...),
              with their Monte Carlo sections (<corner>_mismatch, _stat, _mm, mc)
  KLayout     the technology (.lyt) and the DRC / LVS decks or runners
  magic       the .magicrc (PEX)
  self-test   a standard-cell inverter (libs.ref/*/gds + its netlist) and
              the transistor symbols of its devices; without one, a reference
              cell of two-terminal devices (a memristor crossbar) and their
              symbol (then the post-layout netlist is LVS's: [pex] from = "lvs")

Everything found can be wrong: the wizard shows it for checking, and the
self-test says what works.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from . import config

CORNER_WORDS = ["tt", "ss", "ff", "sf", "fs", "typ", "typical", "bcs", "wcs"]
TYPICAL = ("tt", "typ", "typical")
MC_SUFFIXES = {"_mismatch": "mismatch", "_mm": "mismatch", "_stat": "process"}
_LIB_RE = re.compile(r"^\s*\.lib\s+([A-Za-z_][\w]*)\s*$", re.I | re.M)
_SKIP_DIRS = {"doc", "docs", ".git", "__pycache__"}
_MOS_RE = re.compile(r"(n|p)(fet|mos)", re.I)
# xschem symbol types of a primitive device (an element line of its own, not a subcircuit)
_DEVICE_TYPES = {"nmos", "pmos", "n", "resistor", "capacitor", "inductor", "diode", "npn", "pnp",
                 "jfet", "mesfet", "switch"}


@dataclass
class Found:
    """What was found, as the TOML's dictionary plus notes for the user."""

    data: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def note(self, text: str) -> None:
        self.notes.append(text)


def _rel(root: Path, p: Path) -> str:
    return str(p.relative_to(root))


# --- xschem -------------------------------------------------------------------------

def _symbol_type(sym: Path) -> str:
    """The type= of a symbol's K {} block ("" if none)."""
    try:
        text = sym.read_text(errors="replace")
    except OSError:
        return ""
    m = re.search(r"^K\s*\{[^}]*?\btype=(\S+?)[\s}]", text, re.M)
    return m.group(1).lower() if m else ""


def _xschem(root: Path, f: Found) -> None:
    xs = root / "libs.tech" / "xschem"
    rc = xs / "xschemrc"
    if not rc.is_file():
        f.note("no libs.tech/xschem/xschemrc: schematics will lack the PDK's settings")
        return
    libs, devices, symbol_dirs = [], [], ["libs.tech/xschem"]
    for d in sorted(p for p in xs.iterdir() if p.is_dir() and p.name not in _SKIP_DIRS):
        syms = list(d.glob("*.sym"))
        if not syms:
            continue
        low = d.name.lower()
        if any(w in low for w in ("test", "example", "demo")):
            libs.append({"name": d.name, "dir": [_rel(root, d)], "about": "example testbenches (read only)",
                         "examples": True})
            continue
        stdcell = any(w in low for w in ("stdcell", "_sc", "std_cell"))
        # transistors by name, or any primitive device by its symbol type (a memristor: type=n)
        prim = [s for s in syms if _MOS_RE.search(s.stem) or _symbol_type(s) in _DEVICE_TYPES]
        about = "standard cells" if stdcell else ("primitive devices" if prim else "symbols")
        libs.append({"name": d.name, "dir": [_rel(root, d)], "about": about})
        symbol_dirs.append(_rel(root, d))
        if prim and not stdcell:
            devices.append(d.name + "/")
    f.data["xschem"] = {"rc": _rel(root, rc), "symbol_dirs": symbol_dirs, "library": libs}
    f.data["devices"] = devices
    if not devices:
        f.note("no device symbols found in libs.tech/xschem/*: check the device libraries")


# --- ngspice ------------------------------------------------------------------------

def _model_files(root: Path) -> list[Path]:
    out = []
    for base in (root / "libs.tech" / "ngspice", root / "libs.tech" / "combined"):
        if not base.is_dir():
            continue
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            if Path(dirpath).relative_to(base).parts.__len__() > 2:
                continue
            for name in files:
                p = Path(dirpath) / name
                if p.suffix in (".lib", ".spice", ".ngspice") and p.stat().st_size < 50_000_000:
                    out.append(p)
    return sorted(out)


def _sections(p: Path) -> list[str]:
    try:
        text = p.read_text(errors="replace")
    except OSError:
        return []
    return list(dict.fromkeys(_LIB_RE.findall(text)))


def _corner_part(section: str) -> tuple[str, str] | None:
    """mos_tt -> ("mos", "tt"); res_typical -> ("res", "typical"); tt -> ("", "tt")."""
    s = section.lower()
    for w in sorted(CORNER_WORDS, key=len, reverse=True):
        if s == w:
            return "", w
        if s.endswith("_" + w):
            return section[: -len(w) - 1], w
    return None


def families(sections: list[str]) -> list[dict]:
    """Group a model file's sections into families: same prefix, corner words,
    and a typical corner among them."""

    groups: dict[str, list[str]] = {}
    for s in sections:
        cp = _corner_part(s)
        if cp:
            groups.setdefault(cp[0], []).append(s)
    out = []
    for prefix, secs in groups.items():
        typ = [s for s in secs if _corner_part(s)[1] in TYPICAL]
        if not typ or len(secs) < 2:
            continue
        secs = typ[:1] + [s for s in secs if s != typ[0]]
        mc = {}
        for suffix, kind in MC_SUFFIXES.items():
            if f"{typ[0]}{suffix}" in sections and kind not in mc:
                mc[kind] = "{section}" + suffix
        if "process" not in mc:
            for s in (f"{prefix}_stat" if prefix else "", "mc", f"{prefix}_mc" if prefix else ""):
                if s and s in sections:
                    mc["process"] = s
                    break
        out.append({"prefix": prefix, "sections": secs, "montecarlo": mc})
    return out


def _companions(root: Path, model: Path) -> list[str]:
    """Files that most of the PDK's example testbenches .include next to the model
    file (paths relative to the PDK folder)."""
    tests = [p for p in (root / "libs.tech" / "xschem").glob("*/*.sch")
             if re.search(r"test|example", p.parent.name, re.I)]
    count, with_model = {}, 0
    for sch in tests:
        try:
            text = sch.read_text(errors="replace")
        except OSError:
            continue
        if model.name not in text:
            continue
        with_model += 1
        for name in set(re.findall(r"^\s*\.include\s+\S*?([\w.-]+\.(?:ngspice|spice|lib))\s*$", text, re.M)):
            count[name] = count.get(name, 0) + 1
    out = []
    for name, n in sorted(count.items(), key=lambda kv: -kv[1]):
        if with_model and n >= with_model / 2:
            found = [p for p in (model.parent.glob(name))]
            if found:
                out.append(_rel(root, found[0]))
    return out


def _osdi(root: Path, init: Path, f: Found) -> None:
    """The compiled Verilog-A models a .spiceinit loads: say how many, and warn about
    paths ngspice cannot find from a simulation folder (relative ones) or cannot read
    ($env(...) is Tcl, not ngspice)."""
    try:
        text = init.read_text(errors="replace")
    except OSError:
        return
    paths = re.findall(r"^\s*osdi\s+['\"]?([^'\"\s]+)", text, re.M)
    if not paths:
        return
    bad = [p for p in paths if "$env(" in p or not (p.startswith("/") or p.startswith("$"))]
    missing = []
    for p in paths:
        local = re.sub(r"^\$(\{PDK_ROOT\}|PDK_ROOT)/\$(\{PDK\}|PDK)/", "", p)
        if local != p and not (root / local).is_file():
            missing.append(local)
    f.note(f"ngspice: .spiceinit loads {len(paths)} compiled Verilog-A model(s) (OSDI)")
    if bad:
        f.note("ngspice: .spiceinit osdi paths it cannot open from a simulation folder "
               "(use '$PDK_ROOT/$PDK/...'): " + ", ".join(bad))
    if missing:
        f.note("ngspice: .spiceinit names OSDI files that are not in the PDK: " + ", ".join(missing))


def _has_mos(p: Path) -> bool:
    try:
        return bool(_MOS_RE.search(p.read_text(errors="replace")))
    except OSError:
        return True


def _ngspice(root: Path, f: Found) -> None:
    ng = root / "libs.tech" / "ngspice"
    data: dict = {}
    if (ng / "spinit").is_file() or (ng / ".spiceinit").is_file():
        data["init_dir"] = "libs.tech/ngspice"
    if (ng / ".spiceinit").is_file():
        _osdi(root, ng / ".spiceinit", f)
    fams = []
    for p in _model_files(root):
        secs = _sections(p)
        if not secs:
            continue
        for fam in families(secs):
            fam["file"] = p
            fams.append(fam)
    if not fams:
        f.note("no model file with corner sections (.lib tt / .lib mos_tt ...): no corners")
        f.data["ngspice"] = data
        return
    # Prefer ngspice's own files (x.ngspice over x.spice), low-voltage over high-voltage
    # devices, and drop a family found again in another flavour of the same file.
    def file_rank(p: Path) -> tuple:
        # combined/ holds sky130's current (continuous) models, the ones its xschem setup uses
        return (0 if p.suffix == ".ngspice" else 1, 0 if "combined" in p.parts else 1,
                1 if re.search(r"hv", p.name, re.I) else 0, len(str(p)))
    stems_ng = {p.stem for p in (fam["file"] for fam in fams) if p.suffix == ".ngspice"}
    fams = [fam for fam in fams if not (fam["file"].suffix == ".spice" and fam["file"].stem in stems_ng)]

    # The main family: transistors (prefix mos / none), with the most corners.
    def rank(fam: dict) -> tuple:
        pre = fam["prefix"].lower()
        return (0 if pre in ("", "mos") else 1 if "mos" in pre else 2, -len(fam["sections"]),
                file_rank(fam["file"]))
    fams.sort(key=rank)
    shared: dict[Path, int] = {}
    for fam in fams:
        shared[fam["file"]] = shared.get(fam["file"], 0) + 1
    out, names = [], {}
    for fam in fams:
        # no prefix: transistors, unless the file has none (a memristor PDK: "device")
        name = (fam["prefix"] or ("mos" if _has_mos(fam["file"]) else "device")).lower()
        name = re.sub(r"[^a-z0-9_]", "_", name)
        if name in names:
            # the same family in another file (IHP: cornerMOSlv.lib / cornerMOShv.lib): one pattern for both
            e = names[name]
            if e["sections"] == fam["sections"] and fam["file"].name not in e["_files"]:
                e["_files"].append(fam["file"].name)
            continue
        entry = {"name": name, "label": "Device" if name == "device" else name.upper(),
                 "_files": [fam["file"].name], "file": fam["file"].name, "sections": fam["sections"]}
        names[name] = entry
        if shared[fam["file"]] > 1:
            entry["known_only"] = True
        if fam["montecarlo"]:
            entry["montecarlo"] = fam["montecarlo"]
        out.append(entry)
    for e in out:
        files = e.pop("_files")
        e["lib"] = "|".join(re.escape(n) for n in files)
        if len(files) > 1:
            e["lib"] = "(?:" + e["lib"] + ")"
        # keep the key order of the hand-written descriptions
        order = ["name", "label", "lib", "file", "sections", "known_only", "montecarlo"]
        e_sorted = {k: e[k] for k in order if k in e}
        e.clear()
        e.update(e_sorted)
    main = fams[0]
    # The model line of a new testbench: the PDK's own path, from the environment,
    # after the files the PDK's example testbenches include with it (gf180: design.ngspice).
    rel = _rel(root, main["file"])
    lines = [f".include $env(PDK_ROOT)/$env(PDK)/{r}" for r in _companions(root, main["file"])]
    data["models"] = "\n".join(lines + [f".lib $env(PDK_ROOT)/$env(PDK)/{rel} {main['sections'][0]}"])
    data["family"] = out
    if not out[0].get("montecarlo"):
        f.note("no Monte Carlo sections for the main devices: no Monte Carlo (add them if the models have them)")
    f.data["ngspice"] = data


# --- KLayout, magic -----------------------------------------------------------------------

def _deck_vars(deck: Path) -> set[str]:
    try:
        return set(re.findall(r"\$([a-z_]+)", deck.read_text(errors="replace")))
    except OSError:
        return set()


def _klayout(root: Path, f: Found) -> None:
    kl = root / "libs.tech" / "klayout"
    data: dict = {}
    if not kl.is_dir():
        f.note("no libs.tech/klayout: no layout technology, DRC or LVS")
        return
    lyts = sorted(kl.rglob("*.lyt"))
    if lyts:
        m = re.search(r"<name>([^<]+)</name>", lyts[0].read_text(errors="replace"))
        data["tech"] = m.group(1) if m else lyts[0].stem
    runner = next(iter(sorted(kl.rglob("run_drc.py"))), None)
    decks = sorted(p for p in kl.rglob("*.drc") if "rule_decks" not in p.parts)
    if runner:
        data["drc"] = f"{{python}} {{root}}/{_rel(root, runner)} --path={{gds}} --topcell={{cell}} --run_dir={{out}}"
        if "--no_density" in runner.read_text(errors="replace"):
            data["drc_no_density"] = "--no_density"
        if "--antenna" in runner.read_text(errors="replace"):
            data["drc_antenna"] = "--antenna"
        f.note(f"DRC: {_rel(root, runner)} (arguments as IHP's: check them with --help)")
    elif decks:
        tech = data.get("tech", "").lower()
        def deck_rank(p: Path) -> tuple:
            stem = p.stem.lower()
            named = stem == tech or stem.startswith(tech) or stem.startswith(root.name.lower())
            return (0 if named else 1, 1 if "macros" in p.parts else 0, -p.stat().st_size)
        deck = min(decks, key=deck_rank)
        v = _deck_vars(deck)
        top = "top_cell" if "top_cell" in v else "topcell"
        data["drc"] = (f"klayout -b -r {{root}}/{_rel(root, deck)} -rd input={{gds}} -rd {top}={{cell}} "
                       f"-rd report={{out}}/{{cell}}_drc.lyrdb")
        # rule groups some decks leave off unless asked (SKY130's: then it checks nothing)
        data["drc"] += "".join(f" -rd {g}=true" for g in ("feol", "beol", "offgrid") if g in v)
        density = list(deck.parent.rglob("density*"))
        if density and "decks" in v:
            data["drc_no_density"] = "-rd decks=all,-density"     # whole-die coverage rules
        elif "density" in v:
            data["drc_no_density"] = "-rd density=false"
        f.note(f"DRC: the deck {_rel(root, deck)}")
    else:
        f.note("no DRC deck found")
    lvs_decks = sorted(p for p in kl.rglob("*.lvs") if "rule_decks" not in p.parts)
    lvs_runner = next(iter(sorted(kl.rglob("run_lvs.py"))), None)
    if lvs_decks:
        deck = max(lvs_decks, key=lambda p: p.stat().st_size)
        v = _deck_vars(deck)
        top = "top_cell" if "top_cell" in v else "topcell"
        sch = "schematic" if "schematic" in v else "netlist"
        cmd = (f"klayout -b -r {{root}}/{_rel(root, deck)} -rd input={{gds}} -rd {sch}={{cdl}} -rd {top}={{cell}} "
               f"-rd report={{out}}/{{cell}}.lvsdb -rd target_netlist={{out}}/{{cell}}_extracted.cir")
        if "convert_subckts" in v:
            cmd += " -rd convert_subckts=true"
        if "scale" in v:
            cmd += " -rd scale=true"      # xschem writes sizes in um without a unit (sky130)
        if "disable_tap_extraction" in v:
            cmd += " -rd disable_tap_extraction=true"   # taps connect the bulk: not drawn in schematics
        data["lvs"] = cmd
        f.note(f"LVS: the deck {_rel(root, deck)}" + (" (it also has run_lvs.py)" if lvs_runner else ""))
        renames = _lvs_devices(root, deck)
        if renames:
            data["lvs_devices"] = renames
            f.note("LVS: the deck names " + ", ".join(sorted(renames)) + " otherwise: renamed (lvs_devices)")
    elif lvs_runner:
        data["lvs"] = (f"{{python}} {{root}}/{_rel(root, lvs_runner)} --layout={{gds}} --netlist={{cdl}} "
                       f"--topcell={{cell}} --run_dir={{out}}")
        f.note(f"LVS: {_rel(root, lvs_runner)} (arguments as IHP's: check them with --help)")
    else:
        f.note("no LVS deck found")
    f.data["klayout"] = data


# Devices a KLayout LVS deck knows by another name than xschem's symbols write (for
# Netgen): (the deck's name, the symbol, the name xschem writes, the parameters the
# deck wants). SKY130's MIM capacitors.
_LVS_RENAMES = [
    ("sky130_fd_pr__model__cap_mim", "cap_mim_m3_1.sym", "sky130_fd_pr__cap_mim_m3_1", "A={W*L*m} P={2*(W+L)*m}"),
    ("sky130_fd_pr__model__cap_mim_m4", "cap_mim_m3_2.sym", "sky130_fd_pr__cap_mim_m3_2", "A={W*L*m} P={2*(W+L)*m}"),
]


def _lvs_devices(root: Path, deck: Path) -> dict[str, dict]:
    try:
        text = deck.read_text(errors="replace")
    except OSError:
        return {}
    xs = root / "libs.tech" / "xschem"
    found = {}
    for deck_name, symbol, written, params in _LVS_RENAMES:
        if f'"{deck_name}"' in text and written not in text and xs.is_dir() and any(xs.rglob(symbol)):
            found[written] = {"element": "C", "model": deck_name, "params": params}
    return found


def _magic(root: Path, f: Found) -> None:
    rcs = sorted((root / "libs.tech" / "magic").glob("*.magicrc"))
    if rcs:
        f.data["magic"] = {"rc": _rel(root, rcs[0])}
    else:
        f.note("no .magicrc: no PEX")


# --- the self-test inverter -------------------------------------------------------------

_SUBCKT_RE = re.compile(r"^\.subckt\s+((?:\S*_)?inv_1)\s+(.*)$", re.I | re.M)


def _inverter(root: Path) -> tuple[str, Path, str, list[str]] | None:
    """(stdcell library, its GDS, the inv_1 cell, its netlist lines)."""
    ref = root / "libs.ref"
    if not ref.is_dir():
        return None
    libs = sorted(ref.iterdir(), key=lambda d: (0 if re.search(r"(_sc_|stdcell)", d.name) else 1, d.name))
    for lib in libs:
        gds = sorted((lib / "gds").glob("*.gds")) if (lib / "gds").is_dir() else []
        if not gds:
            continue
        for sub in ("cdl", "spice"):
            for net in sorted((lib / sub).glob("*")) if (lib / sub).is_dir() else []:
                try:
                    text = net.read_text(errors="replace")
                except OSError:
                    continue
                m = _SUBCKT_RE.search(text)
                if m:
                    body = text[m.start():].split("\n")
                    lines = []
                    for ln in body:
                        lines.append(ln)
                        if ln.lower().startswith(".ends"):
                            break
                    return lib.name, gds[0], m.group(1), lines
    return None


def _symbol_for(root: Path, devices: list[str], model: str) -> tuple[str, str] | None:
    """The device symbol whose template has model=<model> (or is named so): (ref, template text)."""
    short = model.split("__")[-1]
    for exact in (True, False):
        for dev in devices:
            d = root / "libs.tech" / "xschem" / dev.rstrip("/")
            for sym in sorted(d.glob("*.sym")):
                if exact and sym.stem not in (model, short):
                    continue
                text = sym.read_text(errors="replace")
                if exact or re.search(rf"\bmodel={re.escape(short)}\b", text):
                    return f"{dev}{sym.name}", text
    return None


def _template_key(template: str, key: str) -> str:
    """The template's own spelling of W/L (W or w)."""
    m = re.search(rf"\b({key}|{key.lower()}|{key.upper()})=", template)
    return m.group(1) if m else key


_ANY_SUBCKT_RE = re.compile(r"^\.subckt\s+(\S+)\s+(.*)$", re.I | re.M)


def _device_cells(root: Path) -> list[tuple[Path, Path, str, list[str], list[str]]]:
    """Reference cells made only of two-terminal devices of one model:
    [(gds, netlist, cell, ports, [model])], the cells of libs.ref/*/gds with a
    subcircuit in libs.ref/*/{cdl,spice}."""

    out = []
    ref = root / "libs.ref"
    for lib in sorted(ref.iterdir()) if ref.is_dir() else []:
        gds = sorted((lib / "gds").glob("*.gd*")) if (lib / "gds").is_dir() else []
        if not gds:
            continue
        for sub in ("cdl", "spice"):
            for net in sorted((lib / sub).glob("*")) if (lib / sub).is_dir() else []:
                try:
                    text = re.sub(r"\n\+", " ", net.read_text(errors="replace"))
                except OSError:
                    continue
                for m in _ANY_SUBCKT_RE.finditer(text):
                    body = re.split(r"^\.ends", text[m.end():], maxsplit=1, flags=re.I | re.M)[0]
                    lines = [ln.split() for ln in body.splitlines() if ln.strip() and not ln.startswith("*")]
                    models = {ln[-1] for ln in lines}
                    if lines and len(models) == 1 and all(ln[0][0].upper() in "XN" and len(ln) == 4
                                                          for ln in lines):
                        out.append((gds[0], net, m.group(1),
                                    [x for x in m.group(2).split() if "=" not in x], [models.pop()] * len(lines)))
    return out


def _device_selftest(root: Path, f: Found) -> bool:
    """A [selftest] kind = "devices" from a reference cell whose devices have a symbol.
    The cell with most devices (a crossbar shows rows and columns), at most 16."""

    cells = [c for c in _device_cells(root) if len(c[4]) <= 16]
    for gds, net, cell, ports, models in sorted(cells, key=lambda c: -len(c[4])):
        model = models[0]
        sim_model = re.sub(r"_prim$", "", model)
        sym = _symbol_for(root, f.data.get("devices", []), sim_model)
        if not sym:
            continue
        ref, template = sym
        f.data["selftest"] = {"kind": "devices", "vdd": 1.0, "freq": 1.0, "layout": _rel(root, gds),
                              "netlist": _rel(root, net), "layout_cell": cell,
                              "device": {"symbol": ref, "model": sim_model}}
        f.data["pex"] = {"from": "lvs"}
        f.note(f"self-test: {cell} ({len(models)} x {sim_model}) from {_rel(root, net)}: its first pin "
               "driven with a 1 V, 1 Hz sine (check vdd and freq). No transistors: the post-layout "
               "netlist is LVS's ([pex] from = \"lvs\")")
        return True
    return False


def _selftest(root: Path, f: Found) -> None:
    inv = _inverter(root)
    if not inv:
        if _device_selftest(root, f):
            return
        f.note("no standard-cell inverter (libs.ref/*/gds and a *inv_1 subcircuit) and no reference "
               "cell of two-terminal devices: no self-test")
        return
    lib, gds, cell, lines = inv
    header = _SUBCKT_RE.search("\n".join(lines))
    ports = header.group(2).split() if header else []
    devs = []
    joined = " ".join(ln[1:] if ln.startswith("+") else "\n" + ln for ln in lines)
    for ln in joined.splitlines():
        parts = ln.split()
        if len(parts) >= 6 and parts[0][0].upper() in "MX" and not parts[0].lower().startswith(".subckt"):
            nodes, model = parts[1:5], parts[5]
            params = {k.lower(): v for k, v in (p.split("=", 1) for p in parts[6:] if "=" in p)}
            devs.append((nodes, model, params))
    nm = next((d for d in devs if re.search(r"n(fet|mos)", d[1], re.I)), None)
    pm = next((d for d in devs if re.search(r"p(fet|mos)", d[1], re.I)), None)
    if not nm or not pm:
        f.note(f"{cell}: could not tell its NMOS and PMOS: no self-test")
        return
    out, inp = nm[0][0], nm[0][1]
    vss, vss_b, vdd, vdd_b = nm[0][2], nm[0][3], pm[0][2], pm[0][3]
    st = {"vdd": f.data.get("vdd", 1.8), "layout": _rel(root, gds), "layout_cell": cell,
          "pins": {"in": inp, "out": out, "vdd": vdd, "vss": vss}}
    if vdd_b != vdd:
        st["pins"]["vdd_bulk"] = vdd_b
    if vss_b != vss:
        st["pins"]["vss_bulk"] = vss_b
    missing = set(p.upper() for p in ports) - {x.upper() for x in st["pins"].values()}
    if missing:
        f.note(f"{cell}: ports {', '.join(sorted(missing))} not understood: check the pins")
    for key, (nodes, model, params) in (("nmos", nm), ("pmos", pm)):
        sym = _symbol_for(root, f.data.get("devices", []), model)
        if not sym:
            f.note(f"no symbol for {model}: fill [selftest].{key} by hand")
            return
        ref, template = sym
        dev = {"symbol": ref}
        for k in ("W", "L"):
            val = params.get(k.lower())
            if val:
                dev[_template_key(template, k)] = val
        # fingers and multiplier as the template spells them: its expressions use them (sky130: @nf)
        for k in ("nf", "ng", "mult", "m"):
            if re.search(rf"^{k}=", template, re.M) or re.search(rf"\s{k}=", template):
                dev[k] = "1"
        m = re.search(r"\bmodel=(\S+)", template)
        if m:
            dev["model"] = model.split("__")[-1] if "__" in model else model
        if re.search(r"\bspiceprefix=X", template):
            dev["spiceprefix"] = "X"
        st[key] = dev
    f.data["selftest"] = st
    f.note(f"self-test: {cell} from {lib} (supply {st['vdd']} V: check it). A lone standard cell can "
           "break rules meant for a whole layout (well taps): list those in [selftest] drc_waive")


def _supply(root: Path) -> float | None:
    """The standard cells' typical supply, from their timing files' names
    (sky130_fd_sc_hd__tt_025C_1v80.lib, sg13g2_stdcell_typ_1p20V_25C.lib, ..._5v00.lib)."""
    for lib in sorted((root / "libs.ref").glob("*")) if (root / "libs.ref").is_dir() else []:
        if not re.search(r"(_sc_|stdcell)", lib.name):
            continue
        for f in sorted((lib / "lib").glob("*.lib")) if (lib / "lib").is_dir() else []:
            if re.search(r"(^|_)(tt|typ)(_|$)", f.stem, re.I):
                m = re.search(r"(\d+)[vp](\d+)v?(?:_|$)", f.stem, re.I)
                if m:
                    return float(f"{m.group(1)}.{m.group(2)}")
    return None


# --- all of it ----------------------------------------------------------------------------

def detect(root: Path, name: str | None = None) -> Found:
    given = Path(os.path.abspath(Path(root).expanduser()))   # as given: PDK_ROOT's PDKs can be links
    root = given.resolve()
    if not (root / "libs.tech").is_dir():
        raise ValueError(f"{root} is not a PDK in the open_pdks layout (no libs.tech folder)")
    f = Found()
    name = name or root.name
    # $PDK_ROOT/<name> only for a PDK that is there; any other folder by its own path
    pdk_root = config.PDK_ROOT.expanduser()
    in_root = given.parent in (Path(os.path.abspath(pdk_root)), pdk_root.resolve())
    f.data.update({"name": name, "title": name, "root": f"$PDK_ROOT/{given.name}" if in_root else str(given)})
    vdd = _supply(root)
    f.data["vdd"] = vdd if vdd is not None else 1.8
    if vdd is None:
        f.note("supply: 1.8 V is a guess (no standard-cell timing files to read it from): check it")
    sc = [p.name for p in (root / "libs.ref").glob("*") if re.search(r"(_sc_|stdcell)", p.name)] \
        if (root / "libs.ref").is_dir() else []
    if sc:
        f.data["std_cells"] = sorted(sc)[0]
    _xschem(root, f)
    _ngspice(root, f)
    _klayout(root, f)
    _magic(root, f)
    _selftest(root, f)
    return f


# --- TOML out -----------------------------------------------------------------------------

def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        if "\\" in v and "'" not in v and "\n" not in v:
            return f"'{v}'"
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_val(x)}" for k, x in v.items()) + " }"
    raise TypeError(type(v))


def to_toml(f: Found, root_comment: str = "") -> str:
    d = f.data
    out = [f"# FOSSEDAlab description of {d['name']}, written by fossedalab pdk-detect.",
           "# Check it (see share/pdks/ihp-sg13g2.toml for what each key means), then",
           "# run: fossedalab selftest --pdk " + d["name"]]
    if f.notes:
        out += ["#", "# Found / to check:"] + [f"#   - {n}" for n in f.notes]
    out.append("")
    for k in ("name", "title", "root", "vdd", "std_cells", "devices", "env"):
        if k in d:
            out.append(f"{k} = {_val(d[k])}")
    xs = d.get("xschem")
    if xs:
        out += ["", "[xschem]", f"rc = {_val(xs['rc'])}", f"symbol_dirs = {_val(xs['symbol_dirs'])}"]
        for lib in xs["library"]:
            out += ["", "[[xschem.library]]"] + [f"{k} = {_val(v)}" for k, v in lib.items()]
    ng = d.get("ngspice")
    if ng:
        out += ["", "[ngspice]"] + [f"{k} = {_val(ng[k])}" for k in ("init_dir", "models") if k in ng]
        for fam in ng.get("family", []):
            out += ["", "[[ngspice.family]]"] + [f"{k} = {_val(v)}" for k, v in fam.items()]
    for sec in ("klayout", "magic", "pex"):
        if d.get(sec):
            out += ["", f"[{sec}]"] + [f"{k} = {_val(v)}" for k, v in d[sec].items()]
    st = d.get("selftest")
    if st:
        out += ["", "[selftest]"] + [f"{k} = {_val(v)}" for k, v in st.items()]
    return "\n".join(out) + "\n"
