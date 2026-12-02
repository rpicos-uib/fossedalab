"""Retake the tutorial's screenshots and numbers, from the tool.

    fossedalab shots [--out ~/fossedalab-shots] [--live]

or Tools > Retake tutorial screenshots in the Library Manager. Builds the
reference op-amp from scratch in OUT (never your workspace), runs every
flow, takes every screenshot from the real programs (OUT/screenshots/),
and compares the numbers with the values the tutorial's chapters quote.

By default everything happens on a private virtual display, so you can keep
working. With ``live`` the windows open on your own display (e.g. your X2Go
session) and the pictures show your desktop: do not touch the mouse or the
keyboard until it ends (about 10 minutes).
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


def run(out: Path, live: bool = False, echo: Echo = print) -> int:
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
                              str(out / "screenshots")], env=env, stdout=subprocess.PIPE,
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


# The values the chapters quote: (label, how to read it from results.json, as in the tutorial)
QUOTED = [
    ("DRC", lambda d: d["drc"], "DRC clean: 0 violations"),
    ("LVS", lambda d: d["lvs"], "LVS clean: netlists match"),
    ("A0 (dB)", lambda d: f"{d['tb_opamp_ac']['a0']:.2f}", "57.61"),
    ("UGF (MHz)", lambda d: f"{d['tb_opamp_ac']['ugf'] / 1e6:.2f}", "16.17"),
    ("PM (deg)", lambda d: f"{d['tb_opamp_ac']['pm']:.2f}", "60.38"),
    ("Offset (mV)", lambda d: f"{d['tb_opamp_ac']['vos'] * 1e3:.2f}", "1.73"),
    ("Power (uW)", lambda d: f"{d['tb_opamp_ac']['pdiss'] * 1e6:.1f}", "90.8"),
    ("SR+ / SR- (V/us)", lambda d: f"{d['tb_opamp_tran']['srp'] / 1e6:.1f} / {d['tb_opamp_tran']['srn'] / 1e6:.1f}",
     "10.6 / 10.3"),
    ("Post-layout UGF (MHz)", lambda d: f"{d['postlayout']['tb_opamp_ac']['ugf'] / 1e6:.2f}", "15.71"),
    ("Post-layout PM (deg)", lambda d: f"{d['postlayout']['tb_opamp_ac']['pm']:.2f}", "58.56"),
    ("MC offset mean / sigma (mV)",
     lambda d: f"{d['mc']['vos']['mean'] * 1e3:.2f} / {d['mc']['vos']['std'] * 1e3:.2f}", "1.72 / 2.14"),
    ("MC yield (%)", lambda d: f"{d['mc_yield'] * 100:.1f}", "94.5"),
    ("Open loop alone: MC yield (%)", lambda d: f"{d['ol_alone_yield'] * 100:.0f}", "5"),
    ("Open loop alone: MC A0 mean / sigma (dB)",
     lambda d: f"{d['ol_alone']['a0']['mean']:.1f} / {d['ol_alone']['a0']['std']:.1f}", "34.4 / 11.6"),
    ("Project: follower offset at tt_27C (mV)",
     lambda d: f"{d['project']['offset']['tt_27C']['vos'] * 1e3:.2f}", "-0.36"),
    ("Project: gain at tt_27C, A0 / UGF / PM",
     lambda d: (lambda t: f"{t['a0']:.2f} / {t['ugf'] / 1e6:.2f} / {t['pm']:.2f}")(d['project']['gain']['tt_27C']),
     "57.62 / 16.17 / 60.38"),
    ("Project: MC offset sigma (mV)", lambda d: f"{d['project']['offset_mc']['stats']['vos']['std'] * 1e3:.2f}",
     "2.08"),
    ("Project: MC A0 mean / sigma (dB)", lambda d: (lambda st: f"{st['mean']:.2f} / {st['std']:.3f}")(
        d['project']['gain_mc']['stats']['a0']), "57.62 / 0.031"),
    ("Project: MC yield (%)", lambda d: f"{d['project']['gain_mc']['yield'] * 100:.0f}", "100"),
    ("Full: typical power (uW) / supply current (uA)", lambda d: (lambda t: f"{t['pdiss'] * 1e6:.1f} / "
     f"{t['idd'] * 1e6:.1f}")(d['full']['offset']['tt_27C']), "90.8 / 75.7"),
    ("Full: typical gain margin (dB)", lambda d: f"{-d['full']['gain']['tt_27C']['gm180']:.1f}", "13.4"),
    ("Full: gain margin over corners (dB)", lambda d: (lambda s: f"{s['min']:.1f} .. {s['max']:.1f}")(
        d['full']['gain']['stats']['gm180']), "12.4 .. 14.5"),
    ("Full: UGF corners passing 15 MHz", lambda d: f"{d['full']['gain']['pass']['ugf']} of 15", "9 of 15"),
    ("Full: typical CMRR / common-mode gain (dB)", lambda d: (lambda t: f"{t['cmrr']:.1f} / {t['acm']:.2f}")(
        d['full']['cmrr']['tt_27C']), "64.0 / -6.35"),
    ("Full: CMRR over corners (dB)", lambda d: (lambda s: f"{s['min']:.1f} .. {s['max']:.1f}")(
        d['full']['cmrr']['stats']['cmrr']), "61.8 .. 66.4"),
    ("Full: MC CMRR mean / sigma / min (dB)", lambda d: (lambda s: f"{s['mean']:.1f} / {s['std']:.1f} / {s['min']:.1f}")(
        d['full']['cmrr_mc']['stats']['cmrr']), "64.2 / 1.3 / 60.9"),
    ("Full: typical PSRR+ (dB)", lambda d: f"{d['full']['psrr']['tt_27C']['psrr']:.1f}", "61.6"),
    ("Full: MC PSRR mean / sigma (dB)", lambda d: (lambda s: f"{s['mean']:.1f} / {s['std']:.1f}")(
        d['full']['psrr_mc']['stats']['psrr']), "61.6 / 1.0"),
    ("Full: DC gain over corners (dB)", lambda d: (lambda s: f"{s['min']:.1f} .. {s['max']:.1f}")(
        d['full']['gain']['stats']['a0']), "55.5 .. 59.4"),
    ("Full: typical noise at 1 kHz / 1 MHz (nV/rtHz)", lambda d: (lambda t: f"{t['vn1k'] * 1e9:.0f} / "
     f"{t['vn1m'] * 1e9:.1f}")(d['full']['noise']['tt_27C']), "346 / 25.3"),
    ("Full: typical input range (V)", lambda d: (lambda t: f"{t['vin_lo']:.2f} .. {t['vin_hi']:.2f}")(
        d['full']['range']['tt_27C']), "0.32 .. 0.96"),
    ("Full: input range, worst corners (V)", lambda d: f"{d['full']['range']['stats']['vin_lo']['max']:.2f} .. "
     f"{d['full']['range']['stats']['vin_hi']['min']:.2f}", "0.40 .. 0.90"),
    ("Full: typical output swing (V)", lambda d: (lambda t: f"{t['vout_lo']:.2f} .. {t['vout_hi']:.2f}")(
        d['full']['swing']['tt_27C']), "0.19 .. 1.01"),
    ("Full: output swing, worst corners (V)", lambda d: f"{d['full']['swing']['stats']['vout_lo']['max']:.2f} .. "
     f"{d['full']['swing']['stats']['vout_hi']['min']:.2f}", "0.25 .. 0.98"),
    ("Guide (13.1-13.4): same numbers as opamp_full", lambda d: "yes" if d.get("guide_same_as_full") else "NO",
     "yes"),
    ("Calculator: phase margin, slew rate", lambda d: f"{_shown(d, 'pm')} / {_shown(d, 'slew')}", "60.41 / 10.57"),
    ("Calculator: PM minus the testbench's pm (deg)", lambda d: f"{_raw(d, 'pm') - d['tb_opamp_ac']['pm']:.2f}", "0.03"),
    ("Calculator settling / testbench tsettle (ns)",
     lambda d: f"{_raw(d, 'settling') * 1e9:.1f} / {d['tb_opamp_tran']['tsettle'] * 1e9:.1f}", "57.4 / 57.4"),
    ("Full: settling to 1 mV over corners (ns)", lambda d: (lambda s: f"{s['min'] * 1000:.0f} .. {s['max'] * 1000:.0f}")(
        d['full']['tran']['stats']['tsettle']), "56 .. 58"),
    ("Model MC offset mean / sigma (mV)",
     lambda d: f"{d['va_mc']['vos']['mean'] * 1e3:.2f} / {d['va_mc']['vos']['std'] * 1e3:.2f}", "1.58 / 2.04"),
]


def compare(out: Path) -> list[tuple[str, str, str]]:
    """(what, this machine, tutorial) for every number the chapters quote."""

    d = json.loads((Path(out).expanduser() / "work" / "results.json").read_text())
    rows = []
    for label, get, quoted in QUOTED:
        try:
            here = get(d)
        except (KeyError, TypeError):
            here = "?"
        rows.append((label, str(here), quoted))
    return rows
