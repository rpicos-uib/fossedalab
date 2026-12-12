"""The extended example: the op-amp's full characterisation, as one project.

    project opamp_full   (fossedalab example opamp writes it; tutorial chapter 13)

Every measurement has its own testbench, as in a real characterisation, and
the project passes between them what one needs from another:

    offset  (tb_opamp_offset, setup full)  offset, power, supply current
      |-- gain   (tb_opamp_ol, setup full)  A0, UGF, phase and gain margins   <- vos
      |     |-- cmrr  (tb_opamp_cmrr)       common-mode gain, CMRR           <- vos, a0
      |     '-- psrr  (tb_opamp_psrr)       supply gain, PSRR                <- vos, a0
      |-- noise  (tb_opamp_noise)           input noise at 1 kHz and 1 MHz   <- vos
      |     |-- range (tb_opamp_icmr)       input common-mode range          <- a0, ugf
      '-- swing  (tb_opamp_swing)           output swing                     <- vos
    tran    (tb_opamp_tran)                 slew rate, settling
    and, chip by chip in Monte Carlo: offset_mc -> gain_mc -> cmrr_mc, psrr_mc

All open-loop testbenches set INN to VCM + the offset, so the op-amp sits at
its own operating point (see tb_opamp_ol). CMRR and PSRR are the differential
gain (from step gain) minus the common-mode or supply gain: the testbench
gets A0 as a design variable and ngspice subtracts.
"""

from __future__ import annotations

from .. import hierarchy
from ..simenv import MonteCarlo, Output, Setup
from ..workspace import Workspace
from . import opamp

PROJECT = "opamp_full"

COMMON = """
.param vdd=1.2 vcm=0.8 ibias=10u cl=1p
* the op-amp's offset, from tb_opamp_offset (project opamp_full gives it)
.param vos=0
.param temp=27
"""

CMRR_CONTROL = COMMON + """
* the differential gain in dB at 10 Hz, from tb_opamp_ol (project opamp_full gives it)
.param a0=57.6
.csparam a0_db={a0}
.control
save all
op
let vout = v(out)
print vout
write {tb}.raw
set appendwrite
* both inputs move together: the common-mode gain
ac dec 20 1 1G
let gcm = vdb(out)
meas ac acm find gcm at=10
let cmrr = a0_db - acm
print cmrr
write {tb}.raw
.endc
"""

PSRR_CONTROL = COMMON + """
* the differential gain in dB at 10 Hz, from tb_opamp_ol (project opamp_full gives it)
.param a0=57.6
.csparam a0_db={a0}
.control
save all
op
let vout = v(out)
print vout
write {tb}.raw
set appendwrite
* the supply moves: the gain from VDD to the output
ac dec 20 1 1G
let gsup = vdb(out)
meas ac asup find gsup at=10
let psrr = a0_db - asup
print psrr
write {tb}.raw
.endc
"""

NOISE_CONTROL = COMMON + """
.control
op
* noise at the output, referred to the input source VIN: plot noise1,
* vector inoise_spectrum (V/sqrt(Hz)); 20 points per decade from 1 Hz,
* so point 60 is 1 kHz and point 120 is 1 MHz
noise v(out) vin dec 20 1 100Meg
setplot noise1
let vn1k = inoise_spectrum[60]
let vn1m = inoise_spectrum[120]
print vn1k
print vn1m
.endc
"""

ICMR_CONTROL = """
.param vdd=1.2 vcm=0.8 ibias=10u cl=1p
* the op-amp's gain and unity-gain frequency at VCM, from tb_opamp_ol
* (project opamp_full gives them)
.param a0=57.6 ugf=16.2e6
.csparam a0_ref={a0}
.csparam g1m_ref={20*log10(ugf/1e6)}
.param temp=27
.control
* the input common mode stepped from 0 to VDD; at each step the open-loop
* gain at 10 Hz (DC gain) and at 1 MHz (gain-bandwidth); RFB-CFB close the
* loop for DC only, as in tb_opamp_ac
let vcms = 0.01*vector(121)
let g10 = vector(121)
let g1m = vector(121)
let k = 0
while k < 121
  let x = vcms[k]
  alter vin dc = $&x
  ac dec 1 10 1Meg
  let ga = vdb(out)
  let const.g10[k] = ga[0]
  let const.g1m[k] = ga[5]
  let k = k + 1
end
setplot const
setscale vcms
* the input range: DC gain within 6 dB of A0 and gain-bandwidth within 3 dB
let vin_lo = -1
let vin_hi = -1
let k = 0
while k < 121
  if (g10[k] >= a0_ref - 6) & (g1m[k] >= g1m_ref - 3)
    if vin_lo < 0
      let vin_lo = vcms[k]
    end
    let vin_hi = vcms[k]
  end
  let k = k + 1
end
print vin_lo
print vin_hi
.endc
"""

SWING_CONTROL = COMMON + """
.csparam vcm_c={vcm}
.control
* open loop: INP swept 5 mV around INN; the output goes from rail to rail
let lo = vcm_c - 5m
let hi = vcm_c + 5m
dc vin $&lo $&hi 10u
let g = abs(deriv(v(out)))
meas dc gmax max g
let ghalf = gmax / 2
* the swing: where the gain has fallen to half its maximum
meas dc vout_lo find v(out) when g=$&ghalf rise=1
meas dc vout_hi find v(out) when g=$&ghalf fall=1
.endc
"""

BENCHES = {   # cell: (control, title, INP source, INN source, VDD source, graph)
    "tb_opamp_cmrr": (CMRR_CONTROL, "CMRR: the same AC signal on both inputs (INN also at VCM + offset)",
                      "dc {vcm} ac 1", "dc {vcm+vos} ac 1", "{vdd}", opamp.GAIN_GRAPH),
    "tb_opamp_psrr": (PSRR_CONTROL, "PSRR: the AC signal on the supply, inputs at VCM and VCM + offset",
                      "{vcm}", "{vcm+vos}", "dc {vdd} ac 1", opamp.GAIN_GRAPH),
    "tb_opamp_noise": (NOISE_CONTROL, "Noise: open loop at the op-amp's own operating point (INN = VCM + offset)",
                       "dc {vcm} ac 1", "{vcm+vos}", "{vdd}", None),
    "tb_opamp_swing": (SWING_CONTROL, "Output swing: open loop, INP swept 5 mV around INN = VCM + offset",
                       "{vcm}", "{vcm+vos}", "{vdd}", None),
}


def _corners():
    return opamp.ac_setup().corners


def _mc(runs: int = 100) -> MonteCarlo:
    return MonteCarlo(runs=runs, variation="mismatch", seed=1, jobs=8)


_VARS = {"vdd": "1.2", "vcm": "0.8", "ibias": "10u", "cl": "1p", "vos": "0"}


def setups() -> dict[tuple[str, str], Setup]:
    """(testbench, setup name): setup."""

    k = opamp.KIT
    VARS = opamp._vars(_VARS)
    vout = (round(k.vcm - 0.2, 6), round(k.vcm + 0.2, 6))          # around VCM

    off = opamp.offset_setup()
    off.outputs += [
        Output("pdiss", "Power", None, k.pdiss_max, 1e6, "uW", "-v(vdd) * i(vvdd)"),
        Output("idd", "Supply current", None, k.idd_max, 1e6, "uA", "-i(vvdd)"),
    ]
    ol = opamp.ol_setup()
    ol.outputs += [
        # where the phase reaches -180 deg, the gain is below 0 dB by the gain margin
        Output("gm180", "Gain margin", 10, None, -1.0, "dB", "meas ac gm180 find gain when phase=-180"),
    ]
    out = {("tb_opamp_offset", "full"): off, ("tb_opamp_ol", "full"): ol}
    out[("tb_opamp_cmrr", "")] = Setup(
        variables={**VARS, "a0": opamp._vars({"a0": "57.6"})["a0"]},
        outputs=[Output("vout", "Output DC level", *vout, 1.0, "V"),
                 Output("acm", "Common-mode gain", None, None, 1.0, "dB"),
                 Output("cmrr", "CMRR (10 Hz)", 60, None, 1.0, "dB")],
        wave="vdb(out)", wave_logx=True, corners=_corners(), montecarlo=_mc())
    out[("tb_opamp_psrr", "")] = Setup(
        variables={**VARS, "a0": opamp._vars({"a0": "57.6"})["a0"]},
        outputs=[Output("vout", "Output DC level", *vout, 1.0, "V"),
                 Output("asup", "Supply-to-output gain", None, None, 1.0, "dB"),
                 Output("psrr", "PSRR+ (10 Hz)", 50, None, 1.0, "dB")],
        wave="vdb(out)", wave_logx=True, corners=_corners(), montecarlo=_mc())
    out[("tb_opamp_noise", "")] = Setup(
        variables=dict(VARS),
        outputs=[Output("vn1k", "Input noise at 1 kHz", None, opamp.KIT.vn1k_max, 1e9, "nV/√Hz"),
                 Output("vn1m", "Input noise at 1 MHz", None, 50, 1e9, "nV/√Hz")],
        wave="noise1.inoise_spectrum", wave_logx=True, wave_logy=True, corners=_corners(), montecarlo=_mc())
    out[("tb_opamp_icmr", "")] = Setup(
        variables=opamp._vars({"vdd": "1.2", "vcm": "0.8", "ibias": "10u", "cl": "1p", "a0": "57.6",
                               "ugf": "16.2e6"}),
        outputs=[Output("vin_lo", "Input common-mode range, low", None, k.vin_lo_max, 1.0, "V"),
                 Output("vin_hi", "Input common-mode range, high", k.vin_hi_min, None, 1.0, "V")],
        wave="g1m", corners=_corners(), montecarlo=_mc())
    out[("tb_opamp_swing", "")] = Setup(
        variables=dict(VARS),
        outputs=[Output("vout_lo", "Output swing, low", None, k.vout_lo_max, 1.0, "V"),
                 Output("vout_hi", "Output swing, high", k.vout_hi_min, None, 1.0, "V")],
        wave="v(out)", corners=_corners(), montecarlo=_mc())
    return out


def full_project(lib: str = "opamp_tut"):
    from ..project import Project, Step
    S = Step
    return Project(PROJECT, "Op-amp datasheet: every specification, at every corner and over mismatch", (
        "Each measurement has its own testbench. The offset comes first: every open-loop testbench needs it "
        "to sit at the op-amp's own operating point, and CMRR and PSRR also need the differential gain."), [
        S("offset", lib, "tb_opamp_offset", "full", "corners"),
        S("gain", lib, "tb_opamp_ol", "full", "corners", {"vos": "offset.vos"}),
        S("cmrr", lib, "tb_opamp_cmrr", "", "corners", {"vos": "offset.vos", "a0": "gain.a0"}),
        S("psrr", lib, "tb_opamp_psrr", "", "corners", {"vos": "offset.vos", "a0": "gain.a0"}),
        S("noise", lib, "tb_opamp_noise", "", "corners", {"vos": "offset.vos"}),
        S("range", lib, "tb_opamp_icmr", "", "corners", {"a0": "gain.a0", "ugf": "gain.ugf"}),
        S("swing", lib, "tb_opamp_swing", "", "corners", {"vos": "offset.vos"}),
        S("tran", lib, "tb_opamp_tran", "", "corners"),
    ] + ([
        S("offset_mc", lib, "tb_opamp_offset", "full", "montecarlo"),
        S("gain_mc", lib, "tb_opamp_ol", "full", "montecarlo", {"vos": "offset_mc.vos"}),
        S("cmrr_mc", lib, "tb_opamp_cmrr", "", "montecarlo", {"vos": "offset_mc.vos", "a0": "gain_mc.a0"}),
        S("psrr_mc", lib, "tb_opamp_psrr", "", "montecarlo", {"vos": "offset_mc.vos", "a0": "gain_mc.a0"}),
    ] if opamp.has_mc() else []))


def build(ws: Workspace, lib: str = "opamp_tut") -> list[str]:
    """The extra testbenches, their setups and project opamp_full (after opamp.build)."""

    paths = hierarchy.search_path(ws)
    library = ws.library(lib)
    dut = f"{lib}/opamp/opamp.sym"
    for cell, (control, title, vin, vinn, vdd, graph) in BENCHES.items():
        d = library.path / cell
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{cell}.sch").write_text(opamp.tb_open_loop_schematic(
            paths, cell, dut, control, title, vin=vin, vinn=vinn, vdd=vdd, graph=graph))
    d = library.path / "tb_opamp_icmr"
    d.mkdir(parents=True, exist_ok=True)
    (d / "tb_opamp_icmr.sch").write_text(opamp.tb_ac_schematic(
        paths, dut, "tb_opamp_icmr", control=ICMR_CONTROL,
        title="Input range: VCM stepped from 0 to VDD, open-loop gain at each step", graphs=False))
    for (cell, name), setup in setups().items():
        setup.save(ws, lib, cell, name)
    if not ws.readonly:
        full_project(lib).save(ws)
    return ["testbenches tb_opamp_cmrr, tb_opamp_psrr, tb_opamp_noise, tb_opamp_icmr, tb_opamp_swing, "
            "setups 'full', and project opamp_full (the whole datasheet)"]


# --- the step-by-step guide of chapter 13 (parts 13.1 to 13.4) ---------------------------
# What a student does by hand, done by the program: the screenshots of those
# parts come from it, and the tests check that it gives the numbers of opamp_full.

GUIDE = "my_datasheet"

# the NGSPICE block the student types into work/tb_cmrr (part 13.3, verbatim)
GUIDE_CMRR_CONTROL = """.param vdd=1.2 vcm=0.8 ibias=10u cl=1p
* the op-amp's offset, from step offset
.param vos=0
* the differential gain in dB at 10 Hz, from step gain
.param a0=57.6
.csparam a0_db={a0}
.param temp=27
.control
save all
op
let vout = v(out)
print vout
write tb_cmrr.raw
set appendwrite
* both inputs move together: the common-mode gain
ac dec 20 1 1G
let gcm = vdb(out)
meas ac acm find gcm at=10
let cmrr = a0_db - acm
print cmrr
write tb_cmrr.raw
.endc
"""


def build_guide(ws: Workspace, lib: str = "opamp_tut", dst: str = "work"):
    """Parts 13.1 to 13.4: copies of the testbenches in ``dst``, their setups,
    the new testbench tb_cmrr and project my_datasheet. Returns the project."""

    from ..project import Project, Step
    from ..simenv import scan_variables
    for src, new in (("tb_opamp_offset", "tb_offset"), ("tb_opamp_ol", "tb_ol")):
        if not ws.cell_dir(dst, new).is_dir():
            ws.copy_cell(ws, lib, src, dst, new)
    # 13.1: setup full of tb_offset, with power and supply current
    s = Setup.load(ws, dst, "tb_offset")
    s.outputs = [o for o in s.outputs if o.name not in ("pdiss", "idd")] + [
        Output("pdiss", "Power", None, opamp.KIT.pdiss_max, 1e6, "uW", "-v(vdd) * i(vvdd)"),
        Output("idd", "Supply current", None, opamp.KIT.idd_max, 1e6, "uA", "-i(vvdd)")]
    s.save(ws, dst, "tb_offset", "full")
    # 13.2: setup full of tb_ol, with the gain margin
    s = Setup.load(ws, dst, "tb_ol")
    s.outputs = [o for o in s.outputs if o.name != "gm180"] + [
        Output("gm180", "Gain margin", 10, None, -1.0, "dB", "meas ac gm180 find gain when phase=-180")]
    s.save(ws, dst, "tb_ol", "full")
    # 13.3: tb_cmrr, a copy of tb_ol with VINN = dc {vcm+vos} ac 1 and the new NGSPICE block
    if not ws.cell_dir(dst, "tb_cmrr").is_dir():
        ws.copy_cell(ws, dst, "tb_ol", dst, "tb_cmrr")
    paths = hierarchy.search_path(ws)
    sch = ws.view_path(dst, "tb_cmrr", "schematic")
    sch.write_text(opamp.tb_open_loop_schematic(
        paths, "tb_cmrr", f"{lib}/opamp/opamp.sym", GUIDE_CMRR_CONTROL,
        "Open loop: INN = VCM + offset (from tb_opamp_offset), INP = VCM + AC",
        vin="dc {vcm} ac 1", vinn="dc {vcm+vos} ac 1", graph=opamp.GAIN_GRAPH))
    s = Setup.load(ws, dst, "tb_cmrr")
    for k, v in scan_variables(sch.read_text()).items():      # Read from schematic
        s.variables.setdefault(k, v)
    s.outputs = [o for o in s.outputs if o.name == "vout"] + [
        Output("acm", "Common-mode gain", None, None, 1.0, "dB"),
        Output("cmrr", "CMRR (10 Hz)", 60, None, 1.0, "dB")]
    s.save(ws, dst, "tb_cmrr")
    # 13.1 to 13.4: the project
    p = Project(GUIDE, GUIDE, "", [
        Step("offset", dst, "tb_offset", "full", "corners"),
        Step("gain", dst, "tb_ol", "full", "corners", {"vos": "offset.vos"}),
        Step("cmrr", dst, "tb_cmrr", "", "corners", {"vos": "offset.vos", "a0": "gain.a0"}),
        Step("offset_mc", dst, "tb_offset", "full", "montecarlo"),
        Step("gain_mc", dst, "tb_ol", "full", "montecarlo", {"vos": "offset_mc.vos"}),
        Step("cmrr_mc", dst, "tb_cmrr", "", "montecarlo", {"vos": "offset_mc.vos", "a0": "gain_mc.a0"}),
    ])
    p.save(ws)
    return p
