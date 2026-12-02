"""Replace another PDK's devices in imported libraries (after File > Import
libraries from a workspace of another PDK).

For each transistor symbol of the other PDK the schematics use, a
replacement is proposed: the workspace PDK's transistor of the same polarity
(its [selftest] nmos / pmos). Sizes are scaled by the ratio of the two PDKs'
minimum lengths (the self-test transistors' L) and written as the new PDK
writes them (W/L or w/l; "0.15" in um, "0.15u", or "1.5e-07"). Fingers
(ng / nf) and the multiplier (m / mult) are kept. Other devices (R, C,
diodes...) are listed to be replaced by hand.

    fossedalab replace-devices LIB [LIB...] [--map OLD=NEW] [--scale F] [--dry-run]
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import analyses as an, pdks, xschemfile
from .workspace import Workspace

_INST_RE = re.compile(r"^C \{([^}]+)\}(\s+\S+\s+\S+\s+\S+\s+\S+\s+)\{(.*?)\}\s*$", re.M | re.S)


@dataclass
class Use:
    symbol: str                   # sg13g2_pr/sg13_lv_nmos.sym
    pdk: str                      # the PDK it belongs to
    cells: list[str] = field(default_factory=list)      # lib/cell
    count: int = 0
    polarity: str = ""            # nmos | pmos | "" (not a transistor)


@dataclass
class Rule:
    old: str
    new: str                      # "" = leave it
    scale: float = 1.0


def _owner(symbol: str, here: str) -> str | None:
    """The other PDK a symbol belongs to (None: it is this PDK's, or nobody's)."""
    lib = symbol.split("/", 1)[0] + "/"
    try:
        if lib in pdks.get(here).devices:
            return None               # ours, even if another description lists it too
    except (KeyError, ValueError):
        pass
    for name in pdks.names():
        if name == here:
            continue
        try:
            if lib in pdks.get(name).devices:
                return name
        except (KeyError, ValueError):
            pass
    return None


def _polarity(symbol: str) -> str:
    stem = Path(symbol).stem.lower()
    if re.search(r"(^|_)(n(fet|mos))|nmos|nfet", stem):
        return "nmos"
    if re.search(r"(^|_)(p(fet|mos))|pmos|pfet", stem):
        return "pmos"
    return ""


def scan(ws: Workspace, libs: list[str]) -> list[Use]:
    """The other PDKs' devices used in these libraries' schematics."""
    here = ws.pdk_name
    uses: dict[str, Use] = {}
    for lib in libs:
        d = ws.library(lib).path
        for sch in sorted(d.glob("*/*.sch")):
            text = sch.read_text(errors="replace")
            for m in _INST_RE.finditer(text):
                sym = m.group(1)
                owner = _owner(sym, here)
                if not owner:
                    continue
                u = uses.setdefault(sym, Use(sym, owner, polarity=_polarity(sym)))
                u.count += 1
                where = f"{lib}/{sch.parent.name}"
                if where not in u.cells:
                    u.cells.append(where)
    return sorted(uses.values(), key=lambda u: (u.polarity == "", u.symbol))


def _lmin(p: pdks.Pdk) -> float | None:
    st = p.selftest.get("nmos", {})
    v = st.get("L") or st.get("l")
    return _meters(v, p) if v else None


def _style(p: pdks.Pdk) -> str:
    """How the PDK writes sizes: "um" (0.15), "u" (0.15u) or "m" (1.5e-07)."""
    st = p.selftest.get("nmos", {})
    v = str(st.get("L") or st.get("l") or "0.13u")
    if re.search(r"[a-zA-Z]$", v):
        return "u"
    return "m" if "e-" in v.lower() else "um"


def _meters(v: str, p: pdks.Pdk) -> float:
    """A size as written in PDK ``p`` -> meters."""
    s = str(v).strip().strip("'\"")
    if _style(p) == "um" and re.fullmatch(r"[0-9.]+", s):
        return float(s) * 1e-6
    return an.number(s)


def _write(m: float, style: str) -> str:
    if style == "um":
        return f"{m * 1e6:.4g}"
    if style == "u":
        return f"{m * 1e6:.4g}u"
    return f"{m:.4g}"


def propose(ws: Workspace, uses: list[Use]) -> list[Rule]:
    target = ws.pdk
    rules = []
    for u in uses:
        new = ""
        if u.polarity:
            new = target.selftest.get(u.polarity, {}).get("symbol", "")
        src = pdks.get(u.pdk)
        a, b = _lmin(src), _lmin(target)
        rules.append(Rule(u.symbol, new, round(b / a, 4) if a and b else 1.0))
    return rules



def _new_props(old: dict, rule: Rule, src: pdks.Pdk, dst: pdks.Pdk) -> dict:
    spec = dict(dst.selftest.get(_polarity(rule.new) or "nmos", {}))
    spec.pop("symbol", None)
    names = {k.lower(): k for k in spec}             # the new PDK's spelling: W / w ...
    out = {"name": old.get("name", "M1")}
    style = _style(dst)
    for key in ("w", "l"):
        v = next((old[k] for k in old if k.lower() == key), None)
        if v is None:
            continue
        m = _meters(v, src) * rule.scale
        out[names.get(key, key.upper())] = _write(m, style)
    fingers = next((old[k] for k in old if k.lower() in ("ng", "nf")), None)
    if fingers:
        out["nf" if "nf" in names else "ng" if "ng" in names else "nf"] = fingers
    mult = next((old[k] for k in old if k.lower() in ("m", "mult")), None)
    if mult:
        out["mult" if "mult" in names else "m"] = mult
    for k in ("model", "spiceprefix"):
        if k in spec:
            out[k] = spec[k]
    return out


def apply(ws: Workspace, libs: list[str], rules: list[Rule], dry_run: bool = False) -> list[str]:
    """Rewrite the schematics; returns what changed ("lib/cell: M1 sg13_lv_nmos -> nfet_01v8 ...")."""
    dst = ws.pdk
    by_old = {r.old: r for r in rules if r.new}
    report = []
    for lib in libs:
        d = ws.library(lib).path
        for sch in sorted(d.glob("*/*.sch")):
            text = sch.read_text(errors="replace")

            def repl(m: re.Match) -> str:
                sym, place, props = m.group(1), m.group(2), m.group(3)
                rule = by_old.get(sym)
                if rule is None:
                    return m.group(0)
                src = pdks.get(_owner(sym, ws.pdk_name) or ws.pdk_name)
                old = xschemfile.parse_props(props)
                new = _new_props(old, rule, src, dst)
                report.append(f"{lib}/{sch.parent.name}: {new['name']} {Path(sym).stem} -> {Path(rule.new).stem} "
                              + " ".join(f"{k}={v}" for k, v in new.items() if k.lower() in ("w", "l")))
                body = "\n".join(f"{k}={xschemfile._q(v)}" for k, v in new.items())
                return f"C {{{rule.new}}}{place}{{{body}}}"
            new_text = _INST_RE.sub(repl, text)
            if new_text != text and not dry_run:
                sch.write_text(new_text)
    return report
