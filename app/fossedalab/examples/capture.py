"""Retake the tutorial's screenshots and numbers, from the tool.

    fossedalab shots [--out ~/fossedalab-shots] [--live] [--pdk sky130A]

or Tools > Retake tutorial screenshots in the Library Manager. Builds the
reference op-amp from scratch in OUT (never your workspace), runs every
flow, takes every screenshot from the real programs (OUT/screenshots/),
and compares the numbers with the values the tutorial's chapters quote.

By default everything happens on a private virtual display, so you can keep
working. With ``live`` the windows open on your own display (e.g. your X2Go
session) and the pictures show your desktop: do not touch the mouse or the
keyboard until it ends (about 10 minutes; for SKY130 about 3.5 hours).

With a PDK other than IHP SG13G2, the example is that PDK's op-amp, and the
numbers are compared with that PDK's tutorial values.
"""

from __future__ import annotations

import json
import re
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

Echo = Callable[[str], None]


def default_out() -> Path:
    return Path.home() / "fossedalab-shots"


def _free_display() -> int:
    for n in range(70, 100):
        if not Path(f"/tmp/.X11-unix/X{n}").exists() and not Path(f"/tmp/.X{n}-lock").exists():
            return n
    raise RuntimeError("no free X display number between :70 and :99")


def run(out: Path, live: bool = False, echo: Echo = print, pdk: str = "ihp-sg13g2") -> int:
    """Run the capture; returns its exit code. Screenshots in out/screenshots."""

    out = Path(out).expanduser()
    if out.resolve() == (Path.home() / "fossedalab").resolve():
        echo("refusing to use your workspace ~/fossedalab: choose another folder")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("FOSSEDALAB_UI", "new")    # the tutorial shows the new interface
    xvfb = None
    if not live:
        n = _free_display()
        xvfb = subprocess.Popen(["Xvfb", f":{n}", "-screen", "0", "1600x1200x24", "-nolisten", "tcp"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(2)
        env["DISPLAY"] = f":{n}"
        echo(f"private display :{n}")
    elif not env.get("DISPLAY"):
        echo("live mode needs a display")
        return 2
    try:
        p = subprocess.Popen([sys.executable, "-u", "-m", "fossedalab.examples.shots", str(out / "work"),
                              str(out / "screenshots"), pdk], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors="replace")
        assert p.stdout is not None
        with open(out / "shots.log", "w") as log:
            for line in p.stdout:
                log.write(line)
                echo(line.rstrip("\n"))
        return p.wait()
    finally:
        if xvfb is not None:
            xvfb.terminate()


def _raw(d, key):
    """The value the calculator showed ("pm2 = 60.4065  →  60.41 deg")."""
    return float(re.search(r"= ([-\d.e+]+)", d["calculator"][key]).group(1))


def _shown(d, key):
    return re.search(r"→\s+([-\d.e+]+)", d["calculator"][key]).group(1)


# The values the chapters quote, one number each: (key, what, how to read it from
# results.json). The chapters write {{v:<key>}}; the tutorial's values are in
# wordpress/fossedalab-tutorial/content/values/<pdk>.json, written from a run.

def _full(d, step, out, stat=None, corner="tt_27C"):
    s = d["full"][step]
    return s["stats"][out][stat] if stat else s[corner][out]


VALUES: list[tuple[str, str, Callable]] = [
    ("drc", "DRC", lambda d: d["drc"]),
    ("lvs", "LVS", lambda d: d["lvs"]),
    ("a0", "A0 (dB)", lambda d: f"{d['tb_opamp_ac']['a0']:.2f}"),
    ("ugf", "UGF (MHz)", lambda d: f"{d['tb_opamp_ac']['ugf'] / 1e6:.2f}"),
    ("pm", "PM (deg)", lambda d: f"{d['tb_opamp_ac']['pm']:.2f}"),
    ("vos", "Offset (mV)", lambda d: f"{d['tb_opamp_ac']['vos'] * 1e3:.2f}"),
    ("pdiss", "Power (uW)", lambda d: f"{d['tb_opamp_ac']['pdiss'] * 1e6:.1f}"),
    ("srp", "SR+ (V/us)", lambda d: f"{d['tb_opamp_tran']['srp'] / 1e6:.1f}"),
    ("srn", "SR- (V/us)", lambda d: f"{d['tb_opamp_tran']['srn'] / 1e6:.1f}"),
    ("post_ugf", "Post-layout UGF (MHz)", lambda d: f"{d['postlayout']['tb_opamp_ac']['ugf'] / 1e6:.2f}"),
    ("post_pm", "Post-layout PM (deg)", lambda d: f"{d['postlayout']['tb_opamp_ac']['pm']:.2f}"),
    ("mc_vos_mean", "MC offset mean (mV)", lambda d: f"{d['mc']['vos']['mean'] * 1e3:.2f}"),
    ("mc_vos_std", "MC offset sigma (mV)", lambda d: f"{d['mc']['vos']['std'] * 1e3:.2f}"),
    ("mc_yield", "MC yield (%)", lambda d: f"{d['mc_yield'] * 100:.1f}"),
    ("ol_yield", "Open loop alone: MC yield (%)", lambda d: f"{d['ol_alone_yield'] * 100:.0f}"),
    ("ol_a0_mean", "Open loop alone: MC A0 mean (dB)", lambda d: f"{d['ol_alone']['a0']['mean']:.1f}"),
    ("ol_a0_std", "Open loop alone: MC A0 sigma (dB)", lambda d: f"{d['ol_alone']['a0']['std']:.1f}"),
    ("proj_vos", "Project: follower offset at tt_27C (mV)",
     lambda d: f"{d['project']['offset']['tt_27C']['vos'] * 1e3:.2f}"),
    ("proj_a0", "Project: gain at tt_27C, A0 (dB)", lambda d: f"{d['project']['gain']['tt_27C']['a0']:.2f}"),
    ("proj_ugf", "Project: gain at tt_27C, UGF (MHz)", lambda d: f"{d['project']['gain']['tt_27C']['ugf'] / 1e6:.2f}"),
    ("proj_pm", "Project: gain at tt_27C, PM (deg)", lambda d: f"{d['project']['gain']['tt_27C']['pm']:.2f}"),
    ("proj_mc_vos_std", "Project: MC offset sigma (mV)",
     lambda d: f"{d['project']['offset_mc']['stats']['vos']['std'] * 1e3:.2f}"),
    ("proj_mc_a0_mean", "Project: MC A0 mean (dB)", lambda d: f"{d['project']['gain_mc']['stats']['a0']['mean']:.2f}"),
    ("proj_mc_a0_std", "Project: MC A0 sigma (dB)", lambda d: f"{d['project']['gain_mc']['stats']['a0']['std']:.3f}"),
    ("proj_mc_yield", "Project: MC yield (%)", lambda d: f"{d['project']['gain_mc']['yield'] * 100:.0f}"),
    ("full_pdiss", "Full: typical power (uW)", lambda d: f"{_full(d, 'offset', 'pdiss') * 1e6:.1f}"),
    ("full_idd", "Full: typical supply current (uA)", lambda d: f"{_full(d, 'offset', 'idd') * 1e6:.1f}"),
    ("full_gm", "Full: typical gain margin (dB)", lambda d: f"{-_full(d, 'gain', 'gm180'):.1f}"),
    ("full_gm_min", "Full: gain margin over corners, min (dB)", lambda d: f"{_full(d, 'gain', 'gm180', 'min'):.1f}"),
    ("full_gm_max", "Full: gain margin over corners, max (dB)", lambda d: f"{_full(d, 'gain', 'gm180', 'max'):.1f}"),
    ("full_ugf_pass", "Full: UGF corners passing 15 MHz (of 15)", lambda d: f"{d['full']['gain']['pass']['ugf']}"),
    ("full_cmrr", "Full: typical CMRR (dB)", lambda d: f"{_full(d, 'cmrr', 'cmrr'):.1f}"),
    ("full_acm", "Full: typical common-mode gain (dB)", lambda d: f"{_full(d, 'cmrr', 'acm'):.2f}"),
    ("full_cmrr_min", "Full: CMRR over corners, min (dB)", lambda d: f"{_full(d, 'cmrr', 'cmrr', 'min'):.1f}"),
    ("full_cmrr_max", "Full: CMRR over corners, max (dB)", lambda d: f"{_full(d, 'cmrr', 'cmrr', 'max'):.1f}"),
    ("full_mc_cmrr_mean", "Full: MC CMRR mean (dB)", lambda d: f"{_full(d, 'cmrr_mc', 'cmrr', 'mean'):.1f}"),
    ("full_mc_cmrr_std", "Full: MC CMRR sigma (dB)", lambda d: f"{_full(d, 'cmrr_mc', 'cmrr', 'std'):.1f}"),
    ("full_mc_cmrr_min", "Full: MC CMRR min (dB)", lambda d: f"{_full(d, 'cmrr_mc', 'cmrr', 'min'):.1f}"),
    ("full_psrr", "Full: typical PSRR+ (dB)", lambda d: f"{_full(d, 'psrr', 'psrr'):.1f}"),
    ("full_mc_psrr_mean", "Full: MC PSRR mean (dB)", lambda d: f"{_full(d, 'psrr_mc', 'psrr', 'mean'):.1f}"),
    ("full_mc_psrr_std", "Full: MC PSRR sigma (dB)", lambda d: f"{_full(d, 'psrr_mc', 'psrr', 'std'):.1f}"),
    ("full_a0_min", "Full: DC gain over corners, min (dB)", lambda d: f"{_full(d, 'gain', 'a0', 'min'):.1f}"),
    ("full_a0_max", "Full: DC gain over corners, max (dB)", lambda d: f"{_full(d, 'gain', 'a0', 'max'):.1f}"),
    ("full_vn1k", "Full: typical noise at 1 kHz (nV/rtHz)", lambda d: f"{_full(d, 'noise', 'vn1k') * 1e9:.0f}"),
    ("full_vn1m", "Full: typical noise at 1 MHz (nV/rtHz)", lambda d: f"{_full(d, 'noise', 'vn1m') * 1e9:.1f}"),
    ("full_vin_lo", "Full: typical input range, low (V)", lambda d: f"{_full(d, 'range', 'vin_lo'):.2f}"),
    ("full_vin_hi", "Full: typical input range, high (V)", lambda d: f"{_full(d, 'range', 'vin_hi'):.2f}"),
    ("full_vin_lo_worst", "Full: input range, worst low (V)", lambda d: f"{_full(d, 'range', 'vin_lo', 'max'):.2f}"),
    ("full_vin_hi_worst", "Full: input range, worst high (V)", lambda d: f"{_full(d, 'range', 'vin_hi', 'min'):.2f}"),
    ("full_vout_lo", "Full: typical output swing, low (V)", lambda d: f"{_full(d, 'swing', 'vout_lo'):.2f}"),
    ("full_vout_hi", "Full: typical output swing, high (V)", lambda d: f"{_full(d, 'swing', 'vout_hi'):.2f}"),
    ("full_vout_lo_worst", "Full: output swing, worst low (V)", lambda d: f"{_full(d, 'swing', 'vout_lo', 'max'):.2f}"),
    ("full_vout_hi_worst", "Full: output swing, worst high (V)", lambda d: f"{_full(d, 'swing', 'vout_hi', 'min'):.2f}"),
    ("guide_same", "Guide (13.1-13.4): same numbers as opamp_full",
     lambda d: "yes" if d.get("guide_same_as_full") else "NO"),
    ("calc_pm", "Calculator: phase margin (deg)", lambda d: _shown(d, "pm")),
    ("calc_slew", "Calculator: slew rate (V/us)", lambda d: _shown(d, "slew")),
    ("calc_pm_diff", "Calculator: PM minus the testbench's pm (deg)",
     lambda d: f"{_raw(d, 'pm') - d['tb_opamp_ac']['pm']:.2f}"),
    ("calc_settling", "Calculator: settling (ns)", lambda d: f"{_raw(d, 'settling') * 1e9:.1f}"),
    ("tb_tsettle", "Testbench tsettle (ns)", lambda d: f"{d['tb_opamp_tran']['tsettle'] * 1e9:.1f}"),
    ("full_tsettle_min", "Full: settling to 1 mV over corners, min (ns)",
     lambda d: f"{_full(d, 'tran', 'tsettle', 'min') * 1000:.0f}"),
    ("full_tsettle_max", "Full: settling to 1 mV over corners, max (ns)",
     lambda d: f"{_full(d, 'tran', 'tsettle', 'max') * 1000:.0f}"),
    ("va_mc_vos_mean", "Model MC offset mean (mV)", lambda d: f"{d['va_mc']['vos']['mean'] * 1e3:.2f}"),
    ("va_mc_vos_std", "Model MC offset sigma (mV)", lambda d: f"{d['va_mc']['vos']['std'] * 1e3:.2f}"),
    # chapter 15: an assistant through the MCP server (examples/assistant_shots.py)
    ("asst_tools", "Assistant: tools by default", lambda d: str(d["assistant"]["tools_default"])),
    ("asst_tools_edit", "Assistant: tools with --allow-edit", lambda d: str(d["assistant"]["tools_edit"])),
    ("asst_yield", "Assistant: corners meeting every spec (%)", lambda d: f"{d['assistant']['yield'] * 100:.0f}"),
    ("asst_pm_min", "Assistant: lowest PM over corners (deg)", lambda d: f"{d['assistant']['pm_min']:.1f}"),
    ("asst_pm_min_corner", "Assistant: corner of the lowest PM", lambda d: d["assistant"]["pm_min_corner"]),
    ("asst_ugf_at_pm_min", "Assistant: UGF there (MHz)", lambda d: f"{d['assistant']['ugf_at_pm_min']:.1f}"),
    ("asst_pm_max", "Assistant: highest PM over corners (deg)", lambda d: f"{d['assistant']['pm_max']:.1f}"),
    ("asst_pm_max_corner", "Assistant: corner of the highest PM", lambda d: d["assistant"]["pm_max_corner"]),
    ("asst_ugf_at_pm_max", "Assistant: UGF there (MHz)", lambda d: f"{d['assistant']['ugf_at_pm_max']:.1f}"),
    ("asst_fails_ugf", "Assistant: corners missing the UGF spec (of 15)", lambda d: str(d["assistant"]["fails_ugf"])),
]

TUTORIAL = Path(__file__).resolve().parents[3] / "wordpress" / "fossedalab-tutorial" / "content"


def values(out: Path) -> dict[str, str]:
    """Every value the chapters quote, from a run (out/work/results.json)."""
    d = json.loads((Path(out).expanduser() / "work" / "results.json").read_text())
    vals = {}
    for key, _label, get in VALUES:
        try:
            vals[key] = str(get(d))
        except (KeyError, TypeError, AttributeError):
            vals[key] = "?"
    return vals


def tutorial_values(pdk: str = "ihp-sg13g2") -> dict[str, str]:
    try:
        return json.loads((TUTORIAL / "values" / f"{pdk}.json").read_text())
    except (OSError, ValueError):
        return {}


def compare(out: Path, pdk: str = "ihp-sg13g2") -> list[tuple[str, str, str]]:
    """(what, this machine, tutorial) for every number the chapters quote."""
    here, quoted = values(out), tutorial_values(pdk)
    return [(label, here[key], quoted.get(key, "(new)")) for key, label, _ in VALUES]


def write_values(out: Path, pdk: str = "ihp-sg13g2") -> Path:
    """out/values-<pdk>.json: copy it to the tutorial's content/values/ to publish these numbers."""
    p = Path(out).expanduser() / f"values-{pdk}.json"
    vals = {k: v for k, v in values(out).items() if v != "?"}       # e.g. no layout numbers
    p.write_text(json.dumps({"pdk": pdk, **vals}, indent=1) + "\n")
    return p
