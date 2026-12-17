"""The tutorial's worked example: a two-stage Miller op-amp in IHP SG13G2.

    fossedalab example opamp [--lib opamp_tut]

writes the reference library: the op-amp (schematic, symbol, layout), its
testbenches with their Simulation Environment setups (variables, outputs
and specifications, corners, Monte Carlo), and the op-amp's Verilog-A view
with the setup "model" of tb_opamp_ac that simulates it. The tutorial's
numbers and screenshots come from it.

Sizing (Allen & Holberg first-cut procedure, refined by simulation, VDD = 1.2 V,
CL = 1 pF, IBIAS = 10 uA):

    M1, M2  input pair     sg13_lv_nmos  W = 8 um (4 x 2 um)   L = 1 um
    M3, M4  current mirror sg13_lv_pmos  W = 8 um (4 x 2 um)   L = 1 um
    M5      tail           sg13_lv_nmos  W = 4 um (2 x 2 um)   L = 2 um
    M8      bias diode     sg13_lv_nmos  W = 4 um (2 x 2 um)   L = 2 um
    M6      2nd stage      sg13_lv_pmos  W = 80 um (40 x 2 um) L = 1 um
    M7      2nd-stage sink sg13_lv_nmos  W = 20 um (10 x 2 um) L = 2 um
    Cc      Miller cap     cap_cmim      24 um x 24 um

(W/L)6 / (W/L)4 = 2 (W/L)7 / (W/L)5 = 10 keeps M6's gate at M4's gate
voltage, cancelling the systematic offset to first order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import hierarchy, pdks, views, xschemfile
from ..simenv import Corner, MonteCarlo, Output, Setup
from ..workspace import Workspace

HERE = Path(__file__).resolve().parent


# --- what changes from one PDK to another ---------------------------------------------------

@dataclass(frozen=True)
class Kit:
    """The example in one PDK: devices, supply and levels, specifications.
    IHP SG13G2 is the tutorial's; the texts and values below are written for it,
    and _k() / _vars() adapt them to another PDK's kit."""

    pdk: str
    title: str
    nmos: str                      # symbol
    pmos: str
    nmodel: str
    pmodel: str
    mos_keys: tuple[str, ...]      # W, L, fingers, multiplier, as the symbols spell them
    um: str                        # how sizes are written: "u" (8u) or "" (8, in um)
    cap: str
    cap_props: tuple[tuple[str, str], ...]     # the Miller cap's properties; {side} = its side
    cc_side: float
    models: str
    cap_pins: tuple[str, str] = ("c0", "c1")   # the Miller cap's pins: to out1, to OUT
    vdd: float = 1.2
    vcm: float = 0.8
    vlow: float = 0.7
    vhigh: float = 1.0
    pdiss_max: float = 100         # uW
    idd_max: float = 100           # uA
    a0_min: float = 55
    va: dict = field(default_factory=dict)       # the Verilog-A model's starting values
    # limits of the characterisation (chapter 13): input range low <= / high >=, swing low <= / high >=
    vin_lo_max: float = 0.5
    vin_hi_min: float = 0.9
    vout_lo_max: float = 0.3
    vout_hi_min: float = 0.9
    vn1k_max: float = 500          # nV/rtHz at 1 kHz
    layout: bool = True            # a layout generator exists
    # Write a transistor of n fingers as n parallel single-finger transistors
    # (W = finger width, mult = n). For SKY130: its ngspice models choose their
    # parameter bin from W, the total width, so W=8 nf=4 would be simulated with
    # the bin of an 8 um transistor while each drawn finger is 2 um wide.
    per_finger: bool = False
    # The exercise's solution (two-pole model), calibrated on the transistor-level
    # Monte Carlo (chapter 10): fp2 = UGF/tan(90-PM), GBW = UGF*sqrt(1+(UGF/fp2)^2).
    # Empty: no solution for this PDK.
    solution: dict = field(default_factory=dict)
    # Chapter 10: the transistor-level Monte Carlo's statistics as the Verilog-A model's
    # design variables (the tutorial's tables, from its last run). Only the example
    # opamp-supervisor fills them in; empty: they stay 0 (no Monte Carlo spread).
    va_stats: dict = field(default_factory=dict)


IHP = Kit("ihp-sg13g2", "IHP SG13G2", "sg13g2_pr/sg13_lv_nmos.sym", "sg13g2_pr/sg13_lv_pmos.sym",
          "sg13_lv_nmos", "sg13_lv_pmos", ("w", "l", "ng", "m"), "u", "sg13g2_pr/cap_cmim.sym",
          (("name", "C1"), ("model", "cap_cmim"), ("w", "{side}e-6"), ("l", "{side}e-6"), ("m", "1"),
           ("spiceprefix", "X")), 24.0,
          ".lib cornerMOSlv.lib mos_tt\n.lib cornerCAP.lib cap_typ\n",
          va={"A0dB_mean": "57.6", "GBW_mean": "16.2e6", "VOS_mean": "1.98e-3", "SR": "10.6e6", "IDD": "65.7e-6"},
          # UGF 16.17 MHz, PM 60.38 deg
          solution={"A0dB_mean": "57.61", "A0dB_sd": "0.031", "GBW_mean": "18.60e6", "GBW_sd": "0.262e6",
                    "VOS_mean": "1.98e-3", "VOS_sd": "2.14e-3", "FP2_mean": "28.44e6", "FP2_sd": "0"},
          va_stats={"A0dB_mean": "57.61", "A0dB_sd": "0.031", "GBW_mean": "1.617e7", "GBW_sd": "2.28e5",
                    "VOS_mean": "1.98e-3", "VOS_sd": "2.14e-3"})

# sky130: the same transistors, a smaller Miller capacitor (20 um instead of 24),
# at 1.8 V: 82.4 dB, 16.2 MHz, 58.9 deg, 126 uW (tt, 27 C; sized with the same topology),
# each transistor written as its fingers in parallel (per_finger).
# Its range and swing are narrower than IHP's: limits that every corner meets, as in IHP.
SKY130 = Kit("sky130A", "SkyWater SKY130", "sky130_fd_pr/nfet_01v8.sym", "sky130_fd_pr/pfet_01v8.sym",
             "nfet_01v8", "pfet_01v8", ("W", "L", "nf", "mult"), "", "sky130_fd_pr/cap_mim_m3_1.sym",
             (("name", "C1"), ("model", "cap_mim_m3_1"), ("W", "{side}"), ("L", "{side}"), ("MF", "1"),
              ("spiceprefix", "X")), 20.0,
             ".lib $::SKYWATER_MODELS/sky130.lib.spice tt\n",
             vdd=1.8, vcm=1.0, vlow=0.85, vhigh=1.15, pdiss_max=160, idd_max=100, a0_min=75,
             va={"A0dB_mean": "82.4", "GBW_mean": "16.2e6", "VOS_mean": "-0.054e-3", "SR": "10.8e6", "IDD": "60.3e-6"},
             vin_lo_max=0.8, vin_hi_min=1.1, vout_lo_max=0.45, vout_hi_min=1.45, vn1k_max=550,
             per_finger=True,
             # UGF 16.24 +- 0.277 MHz, PM 58.87 deg
             solution={"A0dB_mean": "82.35", "A0dB_sd": "0.041", "GBW_mean": "18.97e6", "GBW_sd": "0.323e6",
                       "VOS_mean": "-0.576e-3", "VOS_sd": "2.83e-3", "FP2_mean": "26.89e6", "FP2_sd": "0"},
             va_stats={"A0dB_mean": "82.35", "A0dB_sd": "0.0413", "GBW_mean": "1.624e7", "GBW_sd": "2.77e5",
                       "VOS_mean": "-0.576e-3", "VOS_sd": "2.83e-3"})

# SG13CMOS5L: SG13G2's transistors and models (the same files), but no MIM: the Miller
# capacitor is a metal fringe capacitor (M1-M4, 2.32 fF/um2; an approximate model, no corners),
# 19.4 um on a side for about the IHP capacitance: 57.6 dB, 16.1 MHz, 60.5 deg, 91 uW
# (tt, 27 C). IHP's limits hold for it.
SG13CMOS5L = Kit("ihp-sg13cmos5l", "IHP SG13CMOS5L", "sg13cmos5l_pr/sg13_lv_nmos.sym", "sg13cmos5l_pr/sg13_lv_pmos.sym",
                 "sg13_lv_nmos", "sg13_lv_pmos", ("w", "l", "ng", "m"), "u", "sg13cmos5l_pr/cap_mfringe.sym",
                 (("name", "C1"), ("model", "cap_mfringe"), ("w", "{side}u"), ("l", "{side}u"), ("mmin", "1"),
                  ("mmax", "4"), ("spiceprefix", "X")), 19.4,
                 ".lib cornerMOSlv.lib mos_tt\n.include cap_mfringe.lib\n", cap_pins=("c1", "c2"), layout=False,
                 va={"A0dB_mean": "57.6", "GBW_mean": "16.1e6", "VOS_mean": "1.73e-3", "SR": "10.5e6", "IDD": "65.7e-6"},
                 # UGF 16.09 +- 0.227 MHz, PM 60.51 deg
                 solution={"A0dB_mean": "57.61", "A0dB_sd": "0.031", "GBW_mean": "18.48e6", "GBW_sd": "0.261e6",
                           "VOS_mean": "1.72e-3", "VOS_sd": "2.14e-3", "FP2_mean": "28.45e6", "FP2_sd": "0"},
                 va_stats={"A0dB_mean": "57.61", "A0dB_sd": "0.031", "GBW_mean": "1.609e7", "GBW_sd": "2.27e5",
                           "VOS_mean": "1.72e-3", "VOS_sd": "2.14e-3"})

# GF180MCU: the 3.3 V transistors (nfet_03v3 / pfet_03v3) with the same sizes and a 2 fF/um2 MIM,
# 19 um on a side, at 3.3 V: 97.9 dB, 15.2 MHz, 56.3 deg, 233 uW (tt, 27 C). Its slower transistors
# leave less room: a larger capacitor misses 15 MHz, a smaller one 55 deg (the ff corners give 53.9).
# Each transistor is written as its fingers in parallel (its models are binned on W, as SKY130's).
# No exercise solution: its ngspice models give no Monte Carlo spread (see gf180mcuD.toml).
GF180 = Kit("gf180mcuD", "GlobalFoundries GF180MCU", "symbols/nfet_03v3.sym", "symbols/pfet_03v3.sym",
            "nfet_03v3", "pfet_03v3", ("W", "L", "nf", "m"), "u", "symbols/cap_mim_2f0fF.sym",
            (("name", "C1"), ("model", "cap_mim_2f0fF"), ("W", "{side}e-6"), ("L", "{side}e-6"), ("m", "1"),
             ("spiceprefix", "X")), 19.0,
            ".include $::180MCU_MODELS/design.ngspice\n.lib $::180MCU_MODELS/sm141064.ngspice typical\n"
            ".lib $::180MCU_MODELS/sm141064.ngspice cap_mim\n"
            ".lib $::180MCU_MODELS/sm141064.ngspice mimcap_typical\n",
            cap_pins=("G", "B"), vdd=3.3, vcm=1.65, vlow=1.5, vhigh=1.8, pdiss_max=250, idd_max=100, a0_min=90,
            va={"A0dB_mean": "97.9", "GBW_mean": "15.2e6", "VOS_mean": "-0.66e-6", "SR": "12.0e6", "IDD": "60.5e-6"},
            vin_lo_max=1.0, vin_hi_min=2.5, vout_lo_max=0.5, vout_hi_min=2.6, vn1k_max=500,
            per_finger=True, layout=False)

KITS = {k.pdk: k for k in (IHP, SKY130, SG13CMOS5L, GF180)}
KIT = IHP


def use(pdk: str) -> Kit:
    """Build the example for ``pdk`` from now on."""
    global KIT, MODELS
    if pdk not in KITS:
        raise ValueError(f"the tutorial's op-amp has no {pdk} version (it has: {', '.join(KITS)})")
    KIT = KITS[pdk]
    MODELS = KIT.models
    return KIT


def has_mc() -> bool:
    """Whether the kit's PDK can run Monte Carlo (GF180MCU cannot)."""
    return bool(pdks.get(KIT.pdk).variations())


def _g(x: float) -> str:
    return f"{round(x, 6):g}"


def _k(text: str) -> str:
    """A testbench text written for IHP (1.2 V, VCM 0.8 V, steps 0.7 -> 1.0 V), for the kit's PDK."""
    if KIT is IHP:
        return text
    k = KIT
    lo20, hi80 = k.vlow + 0.2 * (k.vhigh - k.vlow), k.vhigh - 0.2 * (k.vhigh - k.vlow)
    for a, b in (("vdd=1.2", f"vdd={_g(k.vdd)}"), ("vcm=0.8", f"vcm={_g(k.vcm)}"),
                 ("vlow=0.7", f"vlow={_g(k.vlow)}"), ("vhigh=1.0", f"vhigh={_g(k.vhigh)}"),
                 ("v(out)=0.76", f"v(out)={_g(lo20)}"), ("v(out)=0.94", f"v(out)={_g(hi80)}"),
                 ("0.18/(", f"{_g(0.6 * (k.vhigh - k.vlow))}/("),
                 ("vector(121)", f"vector({int(round(k.vdd * 100)) + 1})"),
                 ("k < 121", f"k < {int(round(k.vdd * 100)) + 1}"),
                 ("a0=57.6", f"a0={k.va['A0dB_mean']}"), ("ugf=16.2e6", f"ugf={k.va['GBW_mean']}")):
        text = text.replace(a, b)
    return text


def _vars(d: dict) -> dict:
    """Design variables written for IHP, for the kit's PDK."""
    if KIT is IHP:
        return d
    rep = {"vdd": _g(KIT.vdd), "vcm": _g(KIT.vcm), "vlow": _g(KIT.vlow), "vhigh": _g(KIT.vhigh),
           "a0": KIT.va["A0dB_mean"], "ugf": KIT.va["GBW_mean"]}
    return {k: rep.get(k, v) for k, v in d.items()}


def corners(temps=(-40, 27, 125), paired: bool = True) -> list[Corner]:
    """The PDK's corners at these temperatures (paired: the other families follow the
    transistors' corner where the PDK says so, e.g. IHP cap_bcs with mos_ff)."""
    fams = pdks.get(KIT.pdk).families
    first = fams[0]
    return [Corner(f"{first.short(m)}_{t:g}C", True,
                   {f.name: m if f is first else (f.with_.get(m, f.typical) if paired else f.typical)
                    for f in fams}, t)
            for m in first.sections for t in temps]

MOS = {  # name: (type, W um, L um, fingers): the same in every PDK
    "M1": ("n", 8, 1, 4), "M2": ("n", 8, 1, 4),
    "M3": ("p", 8, 1, 4), "M4": ("p", 8, 1, 4),
    "M5": ("n", 4, 2, 2), "M8": ("n", 4, 2, 2),
    "M6": ("p", 80, 1, 40), "M7": ("n", 20, 2, 10),
}
CC_SIDE = 24.0   # um (IHP; KIT.cc_side)

# Pins of the op-amp, in the order of its subcircuit and symbol.
PINS = ["INP", "INN", "OUT", "IBIAS", "VDD", "VSS"]


# --- symbol: the usual op-amp triangle --------------------------------------------

def opamp_symbol() -> str:
    k = 'K {type=subcircuit\nformat="@name @pinlist @symname"\ntemplate="name=x1"\n}'
    return "\n".join([
        xschemfile.XSCHEM_VERSION_LINE, "G {}", k, "V {}", "S {}", "E {}",
        "L 4 -60 -80 -60 80 {}", "L 4 -60 -80 80 0 {}", "L 4 -60 80 80 0 {}",
        # INP (+) and INN (-) on the left, OUT on the right
        "L 4 -80 40 -60 40 {}", "B 5 -82.5 37.5 -77.5 42.5 {name=INP dir=in}",
        "L 4 -80 -40 -60 -40 {}", "B 5 -82.5 -42.5 -77.5 -37.5 {name=INN dir=in}",
        "L 4 80 0 100 0 {}", "B 5 97.5 -2.5 102.5 2.5 {name=OUT dir=out}",
        # IBIAS below, supplies on top and bottom
        "L 4 20 34 20 80 {}", "B 5 17.5 77.5 22.5 82.5 {name=IBIAS dir=in}",
        "L 4 -20 -80 -20 -57 {}", "B 5 -22.5 -82.5 -17.5 -77.5 {name=VDD dir=inout}",
        "L 4 -20 57 -20 80 {}", "B 5 -22.5 77.5 -17.5 82.5 {name=VSS dir=inout}",
        "T {+} -55 25 0 0 0.3 0.3 {}", "T {-} -53 -55 0 0 0.3 0.3 {}",
        "T {INP} -78 46 0 0 0.15 0.15 {}", "T {INN} -78 -55 0 0 0.15 0.15 {}",
        "T {OUT} 82 -14 0 0 0.15 0.15 {}", "T {IBIAS} 24 66 0 0 0.15 0.15 {}",
        "T {VDD} -16 -82 0 0 0.15 0.15 {}", "T {VSS} -16 70 0 0 0.15 0.15 {}",
        "T {@symname} -40 -8 0 0 0.2 0.2 {}", "T {@name} 30 -50 0 0 0.2 0.2 {}",
    ]) + "\n"


# --- schematic of the op-amp ---------------------------------------------------------

def opamp_schematic(paths) -> str:
    b = xschemfile.SchematicBuilder(lambda ref: hierarchy.resolve_symbol(ref, paths))

    k = KIT
    kw, kl, kf, km = k.mos_keys

    def mos(name: str, x: int, y: int, d: str, g: str, s: str) -> None:
        t, w, l, ng = MOS[name]
        model = k.nmodel if t == "n" else k.pmodel
        w, ng, m = (_g(w / ng), 1, ng) if k.per_finger else (w, ng, 1)
        b.device(k.nmos if t == "n" else k.pmos, x, y,
                 {"name": name, kl: f"{l}{k.um}", kw: f"{w}{k.um}", kf: str(ng), km: str(m),
                  "model": model, "spiceprefix": "X"},
                 {"D": d, "G": g, "S": s, "B": "VDD" if t == "p" else "VSS"})

    # first stage: mirror load on top, input pair, tail
    mos("M3", 300, -700, "n1", "n1", "VDD")
    mos("M4", 600, -700, "out1", "n1", "VDD")
    mos("M1", 300, -500, "n1", "INN", "tail")
    mos("M2", 600, -500, "out1", "INP", "tail")
    mos("M5", 450, -300, "tail", "IBIAS", "VSS")
    # bias diode, second stage
    mos("M8", 100, -300, "IBIAS", "IBIAS", "VSS")
    mos("M6", 1000, -700, "OUT", "out1", "VDD")
    mos("M7", 1000, -300, "OUT", "IBIAS", "VSS")
    b.device(k.cap, 800, -550, {n: v.format(side=f"{k.cc_side:.1f}") for n, v in k.cap_props},
             dict(zip(k.cap_pins, ("out1", "OUT"))))
    for i, (kind, net) in enumerate((("ipin", "INP"), ("ipin", "INN"), ("ipin", "IBIAS"))):
        b.pin(kind, -100, -700 + 80 * i, net)
    b.pin("opin", 1250, -500, "OUT")
    b.pin("iopin", -100, -400, "VDD")
    b.pin("iopin", -100, -320, "VSS")
    b.lines.append(f'T {{Two-stage Miller op-amp, {k.title} (FOSSEDAlab tutorial)}} 100 -860 0 0 0.5 0.5 {{}}')
    b.lines.append('T {Nets are connected by name: every label with the same name is the same wire.} '
                   '100 -820 0 0 0.3 0.3 {}')
    return b.text()


# --- testbenches ------------------------------------------------------------------------

MODELS = ".lib cornerMOSlv.lib mos_tt\n.lib cornerCAP.lib cap_typ\n"

AC_CONTROL = """
.param vdd=1.2 vcm=0.8 ibias=10u cl=1p
.param temp=27
.control
save all
op
let vos = v(out) - v(inp)
let pdiss = -v(vdd) * i(vvdd)
print vos
print pdiss
write {tb}.raw
set appendwrite
ac dec 50 1 10G
let gain = vdb(out)
let phase = 180/PI*cph(out)
meas ac a0 find gain at=10
meas ac ugf when gain=0
meas ac phu find phase when gain=0
let pm = phu + 180
print pm
write {tb}.raw
.endc
"""

TRAN_CONTROL = """
.param vdd=1.2 vlow=0.7 vhigh=1.0 ibias=10u cl=1p
.param temp=27
.control
save all
tran 1n 4u
meas tran t20r when v(out)=0.76 rise=1
meas tran t80r when v(out)=0.94 rise=1
meas tran t80f when v(out)=0.94 fall=1
meas tran t20f when v(out)=0.76 fall=1
let srp = 0.18/(t80r-t20r)
let srn = 0.18/(t20f-t80f)
print srp
print srn
* settling: last time the output is 1 mV away from its final value
* (either side: it can overshoot)
meas tran vfin find v(out) at=1.95u
let verr = abs(v(out) - vfin)
meas tran tset_r when verr=1m cross=last from=1u to=1.95u
let tsettle = tset_r - 1u
print tsettle
write {tb}.raw
.endc
"""


def _graph(x: int, y: int, w: int, h: int, props: dict[str, str]) -> str:
    body = "\n".join(f"{k}={v}" for k, v in props.items())
    return f"B 2 {x} {y} {x + w} {y + h} {{flags=graph\n{body}}}"


def tb_ac_schematic(paths, dut: str, tb: str, control: str = AC_CONTROL, models: str | None = None,
                    title: str = "", graphs: bool = True) -> str:
    models = KIT.models if models is None else models
    b = xschemfile.SchematicBuilder(lambda ref: hierarchy.resolve_symbol(ref, paths))
    b.device(dut, 600, -350, {"name": "x1"},
             {"INP": "inp", "INN": "inn", "OUT": "out", "IBIAS": "ib", "VDD": "vdd", "VSS": "GND"})
    b.device("devices/vsource.sym", 100, -350, {"name": "VVDD", "value": "{vdd}"}, {"p": "vdd", "m": "GND"})
    b.device("devices/isource.sym", 250, -350, {"name": "IB", "value": "{ibias}"}, {"p": "vdd", "m": "ib"})
    b.device("devices/vsource.sym", 400, -200, {"name": "VIN", "value": "dc {vcm} ac 1"},
             {"p": "inp", "m": "GND"})
    b.device("devices/capa.sym", 850, -250, {"name": "CL", "value": "{cl}", "m": "1"}, {"p": "out", "m": "GND"})
    b.device("devices/res.sym", 750, -550, {"name": "RFB", "value": "1G", "m": "1"}, {"P": "out", "M": "inn"})
    b.device("devices/capa.sym", 400, -550, {"name": "CFB", "value": "1", "m": "1"}, {"p": "inn", "m": "GND"})
    b.code(0, 0, "MODELS", models, models=True)
    # the model card makes the MODELS block wide: keep the control block clear of it
    b.code(300, 0, "NGSPICE", _k(control.replace("{tb}", tb)))
    b.lines.append(f"T {{{title or 'Open-loop AC: RFB-CFB close the loop for DC only'}}} 100 -700 0 0 0.4 0.4 {{}}")
    if not graphs:
        return b.text()
    b.lines.append(_graph(1000, -700, 600, 300, {
        "y1": "-20", "y2": "70", "divy": "9", "subdivy": "1", "x1": "0", "x2": "10", "divx": "10",
        "subdivx": "8", "logx": "1", "node": '"gain;out db20()"', "color": "4",
        "dataset": "-1", "unitx": "1", "sim_type": "ac", "autoload": "1",
        "rawfile": f"[fossedalab_simdir]/{tb}.raw"}))
    b.lines.append(_graph(1000, -380, 600, 300, {
        # xschem keeps the magnitude of AC vectors: the phase (always negative
        # here, 0 to -312 deg) is drawn as -|phase|
        "y1": "-360", "y2": "0", "divy": "8", "subdivy": "1", "x1": "0", "x2": "10", "divx": "10",
        "subdivx": "8", "logx": "1", "node": '"phase (deg);phase -1 *"', "color": "7",
        "dataset": "-1", "unitx": "1", "sim_type": "ac", "autoload": "1",
        "rawfile": f"[fossedalab_simdir]/{tb}.raw"}))
    return b.text()


def tb_follower_schematic(paths, tb: str, vin: str, control: str, title: str, graph: dict | None = None,
                          dut: str = "opamp_tut/opamp/opamp.sym") -> str:
    """The op-amp as a unity-gain follower (INN = OUT) driven by ``vin``."""

    b = xschemfile.SchematicBuilder(lambda ref: hierarchy.resolve_symbol(ref, paths))
    b.device(dut, 600, -350, {"name": "x1"},
             {"INP": "inp", "INN": "out", "OUT": "out", "IBIAS": "ib", "VDD": "vdd", "VSS": "GND"})
    b.device("devices/vsource.sym", 100, -350, {"name": "VVDD", "value": "{vdd}"}, {"p": "vdd", "m": "GND"})
    b.device("devices/isource.sym", 250, -350, {"name": "IB", "value": "{ibias}"}, {"p": "vdd", "m": "ib"})
    b.device("devices/vsource.sym", 400, -200, {"name": "VIN", "value": vin}, {"p": "inp", "m": "GND"})
    b.device("devices/capa.sym", 850, -250, {"name": "CL", "value": "{cl}", "m": "1"}, {"p": "out", "m": "GND"})
    b.code(0, 0, "MODELS", KIT.models, models=True)
    b.code(300, 0, "NGSPICE", _k(control.replace("{tb}", tb)))
    b.lines.append(f"T {{{title}}} 100 -700 0 0 0.4 0.4 {{}}")
    if graph:
        b.lines.append(_graph(1000, -700, 700, 380, graph))
    return b.text()


def tb_tran_schematic(paths, tb: str) -> str:
    return tb_follower_schematic(paths, tb, "pulse({vlow} {vhigh} 1u 1n 1n 1u 2u)", TRAN_CONTROL,
                                 "Unity-gain follower: slew rate and settling", {
        "y1": _g(KIT.vlow - 0.1), "y2": _g(KIT.vhigh + 0.1), "divy": "5", "subdivy": "1", "x1": "0", "x2": "4e-6", "divx": "8",
        "subdivx": "1", "node": '"inp\nout"', "color": "4 7", "dataset": "-1", "unitx": "1",
        "sim_type": "tran", "autoload": "1", "rawfile": f"[fossedalab_simdir]/{tb}.raw"})


# --- the project's testbenches: offset first, then the open-loop gain using it ------------

OFFSET_CONTROL = """
.param vdd=1.2 vcm=0.8 ibias=10u cl=1p
.param temp=27
.control
op
* in a follower OUT = INP + offset (referred to the input)
let vos = v(out) - v(inp)
print vos
.endc
"""

OL_CONTROL = """
.param vdd=1.2 vcm=0.8 ibias=10u cl=1p
* the op-amp's offset, measured by tb_opamp_offset (project opamp_char gives it)
.param vos=0
.param temp=27
.control
save all
op
let vout = v(out)
print vout
write {tb}.raw
set appendwrite
ac dec 50 1 10G
let gain = vdb(out)
let phase = 180/PI*cph(out)
meas ac a0 find gain at=10
meas ac ugf when gain=0
meas ac phu find phase when gain=0
let pm = phu + 180
print pm
write {tb}.raw
.endc
"""


def tb_offset_schematic(paths, tb: str, dut: str) -> str:
    return tb_follower_schematic(paths, tb, "{vcm}", OFFSET_CONTROL,
                                 "Offset: in a unity-gain follower, OUT - INP is the offset", dut=dut)


def tb_open_loop_schematic(paths, tb: str, dut: str, control: str, title: str,
                           vin: str = "dc {vcm} ac 1", vinn: str = "{vcm+vos}", vdd: str = "{vdd}",
                           graph: dict | None = None) -> str:
    """The op-amp with no feedback: INP driven by ``vin``, INN by ``vinn``
    (by default VCM + the op-amp's offset), the supply by ``vdd``."""

    b = xschemfile.SchematicBuilder(lambda ref: hierarchy.resolve_symbol(ref, paths))
    b.device(dut, 600, -350, {"name": "x1"},
             {"INP": "inp", "INN": "inn", "OUT": "out", "IBIAS": "ib", "VDD": "vdd", "VSS": "GND"})
    b.device("devices/vsource.sym", 100, -350, {"name": "VVDD", "value": vdd}, {"p": "vdd", "m": "GND"})
    b.device("devices/isource.sym", 250, -350, {"name": "IB", "value": "{ibias}"}, {"p": "vdd", "m": "ib"})
    b.device("devices/vsource.sym", 400, -200, {"name": "VIN", "value": vin}, {"p": "inp", "m": "GND"})
    b.device("devices/vsource.sym", 400, -500, {"name": "VINN", "value": vinn}, {"p": "inn", "m": "GND"})
    b.device("devices/capa.sym", 850, -250, {"name": "CL", "value": "{cl}", "m": "1"}, {"p": "out", "m": "GND"})
    b.code(0, 0, "MODELS", KIT.models, models=True)
    b.code(300, 0, "NGSPICE", _k(control.replace("{tb}", tb)))
    b.lines.append(f"T {{{title}}} 100 -700 0 0 0.4 0.4 {{}}")
    if graph:
        b.lines.append(_graph(1000, -700, 600, 300, {**graph, "rawfile": f"[fossedalab_simdir]/{tb}.raw"}))
    return b.text()


GAIN_GRAPH = {"y1": "-20", "y2": "70", "divy": "9", "subdivy": "1", "x1": "0", "x2": "10", "divx": "10",
              "subdivx": "8", "logx": "1", "node": '"gain;out db20()"', "color": "4",
              "dataset": "-1", "unitx": "1", "sim_type": "ac", "autoload": "1"}


def tb_ol_schematic(paths, tb: str, dut: str) -> str:
    """Open loop, no feedback at all: INN sits at VCM + offset, where the
    follower had it, so OUT stays in its linear range (with vos = 0 it hits a rail)."""

    return tb_open_loop_schematic(paths, tb, dut, OL_CONTROL,
                                  "Open loop: INN = VCM + offset (from tb_opamp_offset), INP = VCM + AC",
                                  graph=GAIN_GRAPH)


# --- Verilog-A model: a view of cell opamp ---------------------------------------------

def va_source(two_poles: bool = False) -> str:
    """The model, with the kit's op-amp as its defaults (written for IHP)."""
    text = (HERE / ("opamp_2pole.va" if two_poles else "opamp.va")).read_text()
    if KIT is IHP:
        return text
    v = KIT.va
    text = text.replace("(IHP SG13G2)", f"({KIT.title})")
    sol = KIT.solution
    gbw = ("18.6e6", sol["GBW_mean"]) if two_poles and sol else ("16.2e6", v["GBW_mean"])
    for name, old, new in (("A0dB", "57.6", v["A0dB_mean"]), ("GBW", *gbw),
                           ("VOS", "1.98e-3", v["VOS_mean"]), ("SR", "10.6e6", v["SR"]),
                           ("IDD", "65.7e-6", v["IDD"]),
                           ("FP2", "28.44e6", sol["FP2_mean"] if sol else "28.44e6")):
        # keep the comments in their column: "= 57.6;      //" -> "= 82.4;      //"
        text = re.sub(rf"(parameter real {name}\s*= ){re.escape(old)};( *)//",
                      lambda m: f"{m.group(1)}{new};{' ' * max(1, len(old) + len(m.group(2)) - len(new))}//", text)
    return text


# The model's parameters in the setup "model" of tb_opamp_ac (tab Views): each
# one drawn from a Gaussian whose mean and sigma are design variables, so a
# Monte Carlo run draws a new op-amp each time (sigma 0: always the mean).
VA_PARAMS = {"A0dB": "agauss(A0dB_mean, A0dB_sd, 1)", "GBW": "agauss(GBW_mean, GBW_sd, 1)",
             "VOS": "agauss(VOS_mean, VOS_sd, 1)", "SR": "10.6e6"}


# --- the Simulation Environment setups ----------------------------------------------------

def ac_setup() -> Setup:
    return Setup(
        variables=_vars({"vdd": "1.2", "vcm": "0.8", "ibias": "10u", "cl": "1p"}),
        outputs=[
            Output("a0", "DC gain", KIT.a0_min, None, 1.0, "dB"),
            Output("ugf", "Unity-gain frequency", 15, None, 1e-6, "MHz"),
            Output("pm", "Phase margin", 55, None, 1.0, "deg"),
            Output("vos", "Output offset (follower)", -5, 5, 1e3, "mV"),
            Output("pdiss", "Power", None, KIT.pdiss_max, 1e6, "uW"),
            # defined here, not in the testbench: the tool adds it to the netlist
            Output("g1m", "Gain at 1 MHz", 20, None, 1.0, "dB", "meas ac g1m find vdb(out) at=1e6"),
        ],
        wave="vdb(out)", wave_logx=True,
        corners=corners(),
        montecarlo=MonteCarlo(runs=200, variation="mismatch", seed=1, jobs=8),
    )


def tran_setup() -> Setup:
    return Setup(
        variables=_vars({"vdd": "1.2", "vlow": "0.7", "vhigh": "1.0", "ibias": "10u", "cl": "1p"}),
        outputs=[
            Output("srp", "Slew rate, rising", 10, None, 1e-6, "V/us"),
            Output("srn", "Slew rate, falling", 10, None, 1e-6, "V/us"),
            Output("tsettle", "Settling to 1 mV", None, 0.25, 1e6, "us"),
        ],
        wave="v(out)",
        corners=corners((27,), paired=False),
        montecarlo=MonteCarlo(runs=100, variation="mismatch", seed=1, jobs=8),
    )


def _corners15() -> list[Corner]:
    return ac_setup().corners


def offset_setup() -> Setup:
    return Setup(
        variables=_vars({"vdd": "1.2", "vcm": "0.8", "ibias": "10u", "cl": "1p"}),
        outputs=[Output("vos", "Offset (input-referred)", -5, 5, 1e3, "mV")],
        corners=_corners15(),
        montecarlo=MonteCarlo(runs=100, variation="mismatch", seed=1, jobs=8),
    )


def ol_setup() -> Setup:
    return Setup(
        variables=_vars({"vdd": "1.2", "vcm": "0.8", "ibias": "10u", "cl": "1p", "vos": "0"}),
        outputs=[
            Output("vout", "Output DC level", round(KIT.vcm - 0.2, 6), round(KIT.vcm + 0.2, 6), 1.0, "V"),
            Output("a0", "DC gain", KIT.a0_min, None, 1.0, "dB"),
            Output("ugf", "Unity-gain frequency", 15, None, 1e-6, "MHz"),
            Output("pm", "Phase margin", 55, None, 1.0, "deg"),
        ],
        wave="vdb(out)", wave_logx=True,
        corners=_corners15(),
        montecarlo=MonteCarlo(runs=100, variation="mismatch", seed=1, jobs=8),
    )


PROJECT = "opamp_char"


def char_project(lib: str = "opamp_tut"):
    """Project opamp_char: the offset, then the open-loop gain with the input
    corrected by that offset: corner by corner, and chip by chip in Monte Carlo."""

    from ..project import Project, Step
    return Project(PROJECT, "Op-amp characterisation: offset, then open-loop gain", (
        "tb_opamp_ol has no feedback: its output only stays in the linear range if INN is "
        "set to VCM plus the op-amp's own offset, which tb_opamp_offset measures first."), [
        Step("offset", lib, "tb_opamp_offset", "", "corners"),
        Step("gain", lib, "tb_opamp_ol", "", "corners", {"vos": "offset.vos"}),
    ] + ([
        Step("offset_mc", lib, "tb_opamp_offset", "", "montecarlo"),
        Step("gain_mc", lib, "tb_opamp_ol", "", "montecarlo", {"vos": "offset_mc.vos"}),
    ] if has_mc() else []))


def va_setup(lib: str = "opamp_tut") -> Setup:
    """Setup "model" of tb_opamp_ac: the same testbench, with the op-amp's Verilog-A view."""

    s = ac_setup()
    s.outputs = [o for o in s.outputs if o.name not in ("pdiss", "g1m")]
    s.variables = {**_vars({"vdd": "1.2", "vcm": "0.8", "ibias": "10u", "cl": "1p"}),
                   "A0dB_mean": KIT.va["A0dB_mean"], "A0dB_sd": "0", "GBW_mean": KIT.va["GBW_mean"], "GBW_sd": "0",
                   "VOS_mean": KIT.va["VOS_mean"], "VOS_sd": "0"}
    s.corners = []
    s.montecarlo = MonteCarlo(runs=200, variation="mismatch", seed=1, jobs=8)
    s.set_binding(views.key(lib, "opamp"), views.Binding(views.VERILOGA, {**VA_PARAMS, "SR": KIT.va["SR"]}))
    return s


# --- building the library ----------------------------------------------------------------

def build(ws: Workspace, lib: str = "opamp_tut", with_layout: bool = True) -> list[str]:
    """Create (or refresh) the reference library in ``ws``. Returns what it did."""

    use(ws.pdk_name)
    done = []
    if lib not in [l.name for l in ws.libraries()]:
        ws.add_library(lib)
        done.append(f"library {lib}")
    library = ws.library(lib)
    paths = hierarchy.search_path(ws)

    def cell(name: str) -> Path:
        d = library.path / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    d = cell("opamp")
    (d / "opamp.sch").write_text(opamp_schematic(paths))
    (d / "opamp.sym").write_text(opamp_symbol())
    (d / "opamp.md").write_text(__doc__ if KIT is IHP else _doc_other())
    done.append("opamp: schematic, symbol")

    paths = hierarchy.search_path(ws)   # the new symbol is now findable
    d = cell("tb_opamp_ac")
    (d / "tb_opamp_ac.sch").write_text(tb_ac_schematic(paths, f"{lib}/opamp/opamp.sym", "tb_opamp_ac"))
    ac_setup().save(ws, lib, "tb_opamp_ac")
    d = cell("tb_opamp_tran")
    (d / "tb_opamp_tran.sch").write_text(tb_tran_schematic(paths, "tb_opamp_tran").replace(
        "opamp_tut/opamp/opamp.sym", f"{lib}/opamp/opamp.sym"))
    tran_setup().save(ws, lib, "tb_opamp_tran")
    done.append("testbenches tb_opamp_ac, tb_opamp_tran (with corners and Monte Carlo setups)")

    d = cell("tb_opamp_offset")
    (d / "tb_opamp_offset.sch").write_text(tb_offset_schematic(paths, "tb_opamp_offset", f"{lib}/opamp/opamp.sym"))
    offset_setup().save(ws, lib, "tb_opamp_offset")
    d = cell("tb_opamp_ol")
    (d / "tb_opamp_ol.sch").write_text(tb_ol_schematic(paths, "tb_opamp_ol", f"{lib}/opamp/opamp.sym"))
    ol_setup().save(ws, lib, "tb_opamp_ol")
    if not ws.readonly:
        char_project(lib).save(ws)
    done.append("testbenches tb_opamp_offset, tb_opamp_ol and project opamp_char (offset -> gain)")
    from . import opamp_char
    done += opamp_char.build(ws, lib)

    (library.path / "opamp" / "opamp.va").write_text(va_source())
    va_setup(lib).save(ws, lib, "tb_opamp_ac", "model")
    done.append("opamp: Verilog-A view; tb_opamp_ac: setup 'model' that simulates it")

    if with_layout and not KIT.layout:
        done.append(f"no layout: the example has no layout generator for {KIT.title} yet")
    elif with_layout:
        if KIT is IHP:
            from . import opamp_layout as gen
        else:
            from . import opamp_layout_sky130 as gen
        pdks.use(ws)                     # KLayout with this PDK's technology and PCells
        gds = library.path / "opamp" / "opamp.gds"
        gen.build(gds)
        done.append("opamp layout")
    return done


def build_supervisor(ws: Workspace, lib: str = "opamp_tut", with_layout: bool = True) -> list[str]:
    """The example opamp-supervisor: build(), plus the end state of the tutorial's
    walkthroughs, as the tutorial's own workspace has them (examples/shots.py):
    chapter 8b's setups 'forms' and 'sweep' of tb_opamp_ac, chapter 10's Monte Carlo
    statistics in the setup 'model', and chapter 13's project my_datasheet (its
    testbenches in this library, not in 'work'). For teachers: students do these
    by hand. Runs nothing."""

    from .. import analyses as an, calculator as calc
    from . import opamp_char

    done = build(ws, lib, with_layout)
    sch = ws.view_path(lib, "tb_opamp_ac", "schematic").read_text()

    # 8b: the testbench's analyses as forms: the AC with 20 points, a noise analysis
    # and its input noise at 1 kHz (the calculator's code)
    s = Setup.load(ws, lib, "tb_opamp_ac")
    s.sweep = an.Sweep()
    s.analyses = an.sync([], sch)
    for a in s.analyses:
        if a.kind == "ac":
            a.params["points"] = "20"
    noise = an.Analysis.new("noise")
    srcs = [x[2:-1] for x in calc.signals(sch)[1]]
    if srcs:
        noise.params["src"] = next((x for x in srcs if "in" in x), srcs[0])
    s.analyses.append(noise)
    m = calc.MEASURES["noise_in"]
    s.outputs = [o for o in s.outputs if o.name != "vn1k"] + [Output(
        "vn1k", "Input noise, 1 kHz", None, None, m.scale, m.unit,
        ";".join(m.code("vn1k", {"f": "1k"}, s.plots(sch))))]
    s.save(ws, lib, "tb_opamp_ac", "forms")
    # 8b: a sweep of the bias current at three temperatures, with the default setup's outputs
    s = Setup.load(ws, lib, "tb_opamp_ac")
    s.sweep = an.Sweep([an.SweepVar("ibias", "step", start="4u", stop="12u", n="2u"),
                        an.SweepVar("temp", "list", values="-40 27 125")])
    s.save(ws, lib, "tb_opamp_ac", "sweep")
    done.append("tb_opamp_ac: setups 'forms' (AC with 20 points, noise, vn1k) and 'sweep' (ibias x temp)")

    # 10: the model's random parameters take the transistor-level statistics
    if KIT.va_stats:
        s = Setup.load(ws, lib, "tb_opamp_ac", "model")
        s.variables.update(KIT.va_stats)
        s.save(ws, lib, "tb_opamp_ac", "model")
        done.append("tb_opamp_ac, setup 'model': the Monte Carlo statistics of chapter 10")
    else:
        done.append(f"setup 'model': no Monte Carlo statistics for {KIT.title} (its models give no spread)")

    # 13: the step-by-step datasheet, in this library
    opamp_char.build_guide(ws, lib, dst=lib)
    done.append(f"tb_offset, tb_ol, tb_cmrr and project {opamp_char.GUIDE} (chapter 13)")
    return done


def _doc_other() -> str:
    """opamp.md for another PDK than IHP: what differs from the tutorial's sizing."""
    k = KIT
    return (f"The tutorial's worked example: a two-stage Miller op-amp in {k.title}.\n\n"
            f"The same topology and transistor sizes as in IHP SG13G2 ({k.nmodel} / {k.pmodel}),\n"
            f"with a Miller capacitor of {k.cc_side:g} um x {k.cc_side:g} um ({k.cap}),\n"
            f"at VDD = {_g(k.vdd)} V, VCM = {_g(k.vcm)} V, CL = 1 pF, IBIAS = 10 uA.\n"
            f"Specifications: DC gain >= {_g(k.a0_min)} dB, UGF >= 15 MHz, phase margin >= 55 deg,\n"
            f"power <= {_g(k.pdiss_max)} uW.\n")


def write_solution(ws: Workspace, lib: str = "opamp_tut") -> Path:
    """The exercise's solution, for teachers: the two-pole model, a second
    Verilog-A view of cell opamp, and the setup "model_2pole" of tb_opamp_ac
    that simulates it (what the students are asked to build)."""

    use(ws.pdk_name)
    if not KIT.solution:
        raise ValueError(f"the exercise has no solution for {KIT.title} yet")
    library = ws.library(lib)
    va = library.path / "opamp" / "opamp_2pole.va"
    va.write_text(va_source(two_poles=True))
    s = va_setup(lib)
    s.variables.update(KIT.solution)
    s.set_binding(views.key(lib, "opamp"), views.Binding(
        f"{views.VERILOGA}:opamp_2pole", {**VA_PARAMS, "FP2": "agauss(FP2_mean, FP2_sd, 1)"}))
    s.save(ws, lib, "tb_opamp_ac", "model_2pole")
    return va
