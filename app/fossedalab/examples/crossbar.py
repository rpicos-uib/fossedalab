"""The memristor tutorial's worked example: crossbars in openMemristorPDK.

    fossedalab example crossbar [--lib xbar_tut]

writes the reference library of the memristor track:

    tb_memristor        one Au/TiO2/Au memristor driven by a sine: the pinched
                        I-V loop (setup: amplitude and frequency, corners)
    crossbar2x2         2 x 2 crossbar: schematic, symbol, layout
    crossbar4x4         4 x 4 crossbar: schematic, symbol, layout
    tb_crossbar4x4_wr   write cell (1,1) with the V/2 scheme, then read the
                        rows one by one (setups: the default on the schematic,
                        "layout" on the extracted view of the 4 x 4)

The layouts are the PDK's own reference cells (libs.ref): the tutorial asks
the students to draw them, so these are the solution. The tutorial's numbers
and screenshots come from this library.

The V/2 scheme: during the write (TW seconds) BE1 is at vw and TE1 at 0, so
cell (1,1) sees vw; every other line is at vw/2, so the cells in row 1 and in
column 1 see vw/2 (half selected) and the others 0. Then each row in turn is
read at vr (TR seconds), with every column at 0: the current into each TE is
the current of one cell of that row.

The testbenches hold only the circuit: the models (the PDK's, added by
FOSSEDAlab), the design variables (vw, vr; the sine's amp), the analysis, the
measurements and the corners are all in the Simulation Environment's setup,
so nothing is typed into xschem. The times are numbers: ngspice cannot use a
.param in its control commands.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import analyses as an
from .. import hierarchy, pdks, templates, views, xschemfile
from ..simenv import Corner, Output, Setup
from ..workspace import Workspace


@dataclass(frozen=True)
class Kit:
    """The example in one PDK: its memristor, the reference cells' names."""

    title: str
    device: str                    # the memristor's symbol
    model: str                     # its model (.model name in the PDK's model library)
    ref_gds: str                   # the reference cells' layout, in the PDK
    cells: dict                    # our cell -> the PDK's reference cell


OPENMEMRISTOR = Kit("openMemristorPDK", "openmemristorpdk_pr/memristor_tio2_au.sym", "memristor_tio2_au",
                    "libs.ref/openmemristorpdk_pr/gds/openmemristorpdk_pr.gds",
                    {"crossbar2x2": "crossbar2x2_tio2_au", "crossbar4x4": "crossbar4x4_tio2_au"})
KITS = (OPENMEMRISTOR,)
KIT = OPENMEMRISTOR

# The write/read testbench's design variables: write and read voltages
WR_VARS = {"vw": "1.0", "vr": "0.05"}
TW, TR = 0.9, 0.5           # write time, and the time each row is read (s)
SINE_VARS = {"amp": "1.0"}
FREQ = 1.0                  # the sine's frequency (Hz): two periods are simulated


def use(ws: Workspace) -> Kit:
    """The kit for the workspace's PDK: the one whose memristor symbol the PDK has
    (the PDK's name is the one given when it was added, so it is not checked)."""

    global KIT
    paths = hierarchy.search_path(ws)
    for k in KITS:
        if hierarchy.resolve_symbol(k.device, paths) is not None:
            KIT = k
            return k
    raise ValueError(f"the crossbar example needs openMemristorPDK; {ws.pdk_name} has no "
                     f"{OPENMEMRISTOR.device}")


def _builder(paths) -> xschemfile.SchematicBuilder:
    return xschemfile.SchematicBuilder(lambda ref: hierarchy.resolve_symbol(ref, paths))


def _tran(step: str, stop: str) -> an.Analysis:
    a = an.Analysis.new("tran")
    a.params.update({"tstep": step, "tstop": stop})
    return a


def _graph(x: int, y: int, w: int, h: int, props: dict[str, str]) -> str:
    body = "\n".join(f"{k}={v}" for k, v in props.items())
    return f"B 2 {x} {y} {x + w} {y + h} {{flags=graph\n{body}}}"


# --- one memristor ---------------------------------------------------------------------------

def tb_memristor_schematic(ws: Workspace, paths, tb: str = "tb_memristor") -> str:
    b = _builder(paths)
    b.device(KIT.device, 500, -300, {"name": "N1", "model": KIT.model}, {"BE": "be", "TE": "GND"})
    b.device("devices/vsource.sym", 250, -300, {"name": "V1", "value": f"SIN(0 {{amp}} {FREQ:g})"},
             {"p": "be", "m": "GND"})
    b.lines.append("T {One memristor, a sine across it: the pinched I-V loop} 100 -560 0 0 0.4 0.4 {}")
    b.lines.append("T {Models, analysis, measurements and corners: in the Simulation Environment} "
                   "100 -100 0 0 0.3 0.3 {}")
    b.lines.append(_graph(700, -560, 600, 340, {
        "y1": "-1e-4", "y2": "1e-4", "divy": "4", "subdivy": "1", "x1": "-1", "x2": "1", "divx": "4",
        "subdivx": "1", "node": '"i(V1) -1 *"', "color": "4", "sweep": "be", "dataset": "-1",
        "unitx": "1", "sim_type": "tran", "autoload": "1", "rawfile": f"[fossedalab_simdir]/{tb}.raw"}))
    return b.text()


# the current into the memristor: V1's current, which ngspice counts into its + pin
I_MEM = "let i = -i(V1)"


def sine_setup() -> Setup:
    fam = "device"
    return Setup(
        variables=dict(SINE_VARS),
        analyses=[_tran(f"{0.5e-3 / FREQ:g}", f"{2 / FREQ:g}")],      # two periods
        outputs=[
            Output("ipk", "Peak current", None, None, 1e6, "uA", f"{I_MEM}; meas tran ipk max i"),
            # the memory: at the same voltage, the current on the way up and on the way down
            Output("i_up", "Current at 0.5 V, rising", None, None, 1e6, "uA",
                   f"{I_MEM}; meas tran i_up find i when v(be)=0.5 rise=1"),
            Output("i_down", "Current at 0.5 V, falling", None, None, 1e6, "uA",
                   f"{I_MEM}; meas tran i_down find i when v(be)=0.5 fall=1"),
        ],
        wave="-i(V1)",
        corners=[Corner(f"{s}_27", True, {fam: s}, 27) for s in ("TT", "FF", "SS")],
    )


# --- the crossbars ----------------------------------------------------------------------------

def crossbar_schematic(paths, n: int) -> str:
    """n x n memristors: row i between BEi and the n TE lines (cell (i, j): BEi to TEj)."""

    b = _builder(paths)
    for i in range(1, n + 1):
        for j in range(1, n + 1):
            b.device(KIT.device, 300 + 260 * (j - 1), -200 - 160 * (n - i),
                     {"name": f"N{i}{j}", "model": KIT.model}, {"BE": f"BE{i}", "TE": f"TE{j}"})
    for k, net in enumerate([f"BE{i}" for i in range(1, n + 1)] + [f"TE{j}" for j in range(1, n + 1)]):
        b.pin("iopin", 60, -200 - 60 * k, net)
    b.lines.append(f"T {{{n} x {n} crossbar: cell (i, j) joins BEi to TEj}} 60 {-280 - 160 * n} 0 0 0.4 0.4 {{}}")
    return b.text()


def _ports(n: int) -> list[str]:
    return [f"BE{i}" for i in range(1, n + 1)] + [f"TE{j}" for j in range(1, n + 1)]


# --- write and read ----------------------------------------------------------------------------

def _t(x: float) -> str:
    return f"{x:.9g}"           # 1 us edges after 1 s: 1.400001


def _wr_sources(n: int) -> list[tuple[str, str, str]]:
    """(source, net, value) of the V/2 write, then the row-by-row read (1 us edges)."""

    e = 1e-6
    out = [("VBE1", "be1", f"PWL(0 {{vw}} {_t(TW)} {{vw}} {_t(TW + e)} {{vr}} {_t(TW + TR)} {{vr}} "
                           f"{_t(TW + TR + e)} 0)")]
    for i in range(2, n + 1):
        a, b = TW + (i - 1) * TR, TW + i * TR
        out.append((f"VBE{i}", f"be{i}", f"PWL(0 {{vw/2}} {_t(TW)} {{vw/2}} {_t(TW + e)} 0 {_t(a)} 0 "
                                         f"{_t(a + e)} {{vr}} {_t(b)} {{vr}} {_t(b + e)} 0)"))
    out.append(("VTE1", "te1", "0"))
    for j in range(2, n + 1):
        out.append((f"VTE{j}", f"te{j}", f"PWL(0 {{vw/2}} {_t(TW)} {{vw/2}} {_t(TW + e)} 0)"))
    return out


def _read_at(i: int) -> str:
    """The middle of row i's read time: when cell (i, j) is measured through TEj."""
    return _t(TW + (i - 0.5) * TR)


def tb_wr_schematic(ws: Workspace, paths, dut: str, tb: str, n: int = 4) -> str:
    b = _builder(paths)
    b.device(dut, 1400, -500, {"name": "x1"}, {p: p.lower() for p in _ports(n)}, sides=True)
    # one column per kind of line, one source under the other: the PWL values are long
    for name, net, value in _wr_sources(n):
        col, row = (0, int(name[3:]) - 1) if name.startswith("VBE") else (1, int(name[3:]) - 1)
        b.device("devices/vsource.sym", 100 + 750 * col, -800 + 180 * row,
                 {"name": name, "value": value}, {"p": net, "m": "GND"})
    # as New testbench for this cell gives it, without its ngspice block
    b.code(0, 100, "MODELS", ws.pdk.models + "\n", models=True)
    b.lines.append("T {Analysis, measurements and corners: in the Simulation Environment} "
                   "100 0 0 0 0.3 0.3 {}")
    b.lines.append("T {Write cell (1,1) with the V/2 scheme, then read the rows one by one} 100 -900 0 0 0.4 0.4 {}")
    b.lines.append(_graph(1750, -900, 700, 380, {
        "y1": "0", "y2": "6e-4", "divy": "6", "subdivy": "1", "x1": "0", "x2": _t(TW + n * TR), "divx": "6",
        "subdivx": "1", "node": '"i(VTE1)\ni(VTE2)"', "color": "4 7", "dataset": "-1", "unitx": "1",
        "sim_type": "tran", "autoload": "1", "rawfile": f"[fossedalab_simdir]/{tb}.raw"}))
    return b.text()


def wr_setup() -> Setup:
    fam = "device"
    return Setup(
        variables=dict(WR_VARS),
        analyses=[_tran("0.2m", _t(TW + 4 * TR))],
        outputs=[
            Output("i11", "Read current, written cell (1,1)", None, None, 1e6, "uA",
                   f"meas tran i11 find i(VTE1) at={_read_at(1)}"),
            Output("i12", "Read current, half selected (1,2)", None, None, 1e6, "uA",
                   f"meas tran i12 find i(VTE2) at={_read_at(1)}"),
            Output("i21", "Read current, half selected (2,1)", None, None, 1e6, "uA",
                   f"meas tran i21 find i(VTE1) at={_read_at(2)}"),
            Output("i22", "Read current, unselected (2,2)", None, None, 1e6, "uA",
                   f"meas tran i22 find i(VTE2) at={_read_at(2)}"),
            # the written cell against the worst cell that should read 0: a half-selected one
            Output("margin", "Read margin i11/i12", 10, None, 1.0, "", "i11 / i12"),
        ],
        wave="i(VTE1)",
        corners=[Corner(f"{s}_27", True, {fam: s}, 27) for s in ("TT", "FF", "SS")],
    )


def wr_layout_setup(lib: str) -> Setup:
    """The same, with the 4 x 4 simulated from its extracted view (the layout)."""

    s = wr_setup()
    s.set_binding(views.key(lib, "crossbar4x4"), views.Binding(views.EXTRACTED))
    return s


# --- building the library ----------------------------------------------------------------------

def build(ws: Workspace, lib: str = "xbar_tut", with_layout: bool = True) -> list[str]:
    """Create (or refresh) the reference library in ``ws``. Returns what it did."""

    use(ws)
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

    d = cell("tb_memristor")
    (d / "tb_memristor.sch").write_text(tb_memristor_schematic(ws, paths))
    sine_setup().save(ws, lib, "tb_memristor")
    done.append("tb_memristor: one memristor and a sine (setup with corners)")

    for name, n in (("crossbar2x2", 2), ("crossbar4x4", 4)):
        d = cell(name)
        (d / f"{name}.sch").write_text(crossbar_schematic(paths, n))
        templates.update_symbol(ws, lib, name)
        if with_layout:
            pdks.use(ws)
            templates.extract_gds_cell(ws.pdk.path(KIT.ref_gds), KIT.cells[name], d / f"{name}.gds", name)
        done.append(f"{name}: schematic, symbol" + (", layout (the PDK's reference cell)" if with_layout else ""))

    paths = hierarchy.search_path(ws)   # the new symbols are now findable
    d = cell("tb_crossbar4x4_wr")
    (d / "tb_crossbar4x4_wr.sch").write_text(
        tb_wr_schematic(ws, paths, f"{lib}/crossbar4x4/crossbar4x4.sym", "tb_crossbar4x4_wr"))
    wr_setup().save(ws, lib, "tb_crossbar4x4_wr")
    if with_layout:
        wr_layout_setup(lib).save(ws, lib, "tb_crossbar4x4_wr", "layout")
    done.append("tb_crossbar4x4_wr: V/2 write and row-by-row read" +
                (" (setups: schematic, and 'layout' on the extracted 4 x 4)" if with_layout else ""))
    return done
