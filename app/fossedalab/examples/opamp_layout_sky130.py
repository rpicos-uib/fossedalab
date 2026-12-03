"""Layout of the tutorial op-amp in SkyWater SKY130, drawn with the PDK's
KLayout PCells (library skywater130, which needs gdsfactory).

Run by KLayout, which provides the PCells (KLAYOUT_PATH must hold the PDK's
libs.tech/klayout, as FOSSEDAlab sets it for a SKY130 workspace):

    klayout -zz -n sky130A -r opamp_layout_sky130.py -rd out=opamp.gds

or from Python: ``opamp_layout_sky130.build(Path("opamp.gds"))``.

The plan is the one of the IHP layout (examples/opamp_layout.py), adapted to
what SKY130's PCells draw:

  * one transistor per row, stacked: M8, M5, M7, the input pair M1, M2, the
    PMOS mirror M3, M4 and M6 on top; each in its own guard ring (a p-tap
    ring to VSS around the NMOS, an n-tap ring to VDD in the N-well of the
    PMOS), which also keeps every transistor close to a tap;
  * the PCell brings every source and drain up to a Metal1 strip, and every
    gate to a Metal1 pad above the fingers; the drains are joined by a Metal2
    bar across the lower part of the strips, the sources by another across
    the upper part, the gates by a Metal1 bar over their pads;
  * every terminal runs to the right on Metal2 to a routing channel of
    vertical Metal3 trunks, one per net, with a Via2 where it belongs;
  * the Miller capacitor (MIM between Metal3 and Metal4) sits right of the
    channel and joins the trunks on Metal4;
  * the pins are Metal3 labels on the trunks of INP, INN, OUT, IBIAS, VDD, VSS.

The device sizes come from examples/opamp.py (MOS, and the kit's cc_side).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Layers (sky130A.lyp): (layer, datatype)
L = {
    "li1": (67, 20), "mcon": (67, 44), "met1": (68, 20), "via": (68, 44), "met2": (69, 20),
    "via2": (69, 44), "met3": (70, 20), "met3.pin": (70, 16), "met3.label": (70, 5),
    "via3": (70, 44), "met4": (71, 20), "capm": (89, 44), "tap": (65, 44),
}

NETS = ["VDD", "VSS", "IBIAS", "INP", "INN", "tail", "n1", "out1", "OUT"]
PINS = ["INP", "INN", "OUT", "IBIAS", "VDD", "VSS"]

# rows, bottom to top: (device, D, G, S); the ring of an NMOS is VSS, of a PMOS VDD
ROWS = [
    ("M8", "IBIAS", "IBIAS", "VSS"),
    ("M5", "tail", "IBIAS", "VSS"),
    ("M7", "OUT", "IBIAS", "VSS"),
    ("M1", "n1", "INN", "tail"),
    ("M2", "out1", "INP", "tail"),
    ("M3", "n1", "n1", "VDD"),
    ("M4", "out1", "n1", "VDD"),
    ("M6", "OUT", "out1", "VDD"),
]

# geometry (nm)
CUT = {"mcon": 170, "via": 150, "via2": 200, "via3": 200}
PAD = {"via": 450, "via2": 500, "via3": 600}    # metal around a via, both sides
GRW = 340            # guard ring width
BAR_W = 450          # Metal2 bars and stubs
TRUNK_W = 500        # Metal3 trunks
TRUNK_PITCH = 1500
ROW_GAP = 2000
NP_GAP = 2500        # extra room from the NMOS rows to the N-wells


def build(gds: Path) -> Path:
    """Generate the layout with KLayout (which provides SKY130's PCells)."""

    gds = Path(gds)
    cmd = ["klayout", "-zz", "-n", "sky130A", "-r", str(Path(__file__).resolve()), "-rd", f"out={gds}"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0 or not gds.is_file():
        raise RuntimeError(f"layout generation failed:\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return gds


def _generate(out: str) -> None:
    import pya

    sys.path.insert(0, str(HERE.parent.parent))
    from fossedalab.examples.opamp import MOS, SKY130

    lib = pya.Library.library_by_name("skywater130")
    if lib is None:
        raise RuntimeError("KLayout has no SKY130 PCells (library skywater130: is gdsfactory installed, "
                           "and the PDK's libs.tech/klayout in KLAYOUT_PATH?)")
    ly = pya.Layout()
    ly.dbu = 0.001
    ly.technology_name = "sky130A"
    top = ly.create_cell("opamp")
    li = {k: ly.layer(*v) for k, v in L.items()}

    def box(layer, x1, y1, x2, y2):
        top.shapes(li[layer]).insert(pya.Box(int(min(x1, x2)), int(min(y1, y2)), int(max(x1, x2)), int(max(y1, y2))))

    def pcell(name, params, x, y):
        cid = ly.add_pcell_variant(lib, lib.layout().pcell_id(name), params)
        top.insert(pya.CellInstArray(cid, pya.Trans(int(x), int(y))))
        return ly.cell(cid)

    def merged(cell, layer, x, y):
        """The merged shapes of a layer of a placed PCell: (boxes, other polygons' bboxes)."""
        idx = ly.find_layer(*L[layer])
        if idx is None:
            return [], []
        r = pya.Region(cell.begin_shapes_rec(idx)).merged().moved(x, y)
        boxes = sorted((p.bbox() for p in r.each() if p.is_box()), key=lambda b: (b.left, b.bottom))
        rings = [p.bbox() for p in r.each() if not p.is_box()]
        return boxes, rings

    def via(kind, x, y, lower, upper):
        """A single via centred at (x, y), with square pads on both metals."""
        h, p = CUT[kind] // 2, PAD[kind] // 2
        box(kind, x - h, y - h, x + h, y + h)
        box(lower, x - p, y - p, x + p, y + p)
        box(upper, x - p, y - p, x + p, y + p)

    stubs = {n: [] for n in NETS}     # net -> (y, x_start) of the Metal2 stubs to the channel
    m4_stubs = {n: [] for n in NETS}  # net -> (y, x_end) of the Metal4 stubs from the capacitor
    rows = []
    right_edge = 0
    x0 = 3000
    y = 0
    for name, d_net, g_net, s_net in ROWS:
        kind, w, l_, ng = MOS[name]
        params = {"w": w / ng, "l": float(l_), "nf": ng, "gate_con_pos": "top",
                  "bulk": "guard ring", "grw": GRW / 1000}
        cell = pcell("nfet" if kind == "n" else "pfet", params, x0, y)
        m1, _ = merged(cell, "met1", x0, y)
        _, ring = merged(cell, "tap", x0, y)
        ring = ring[0]
        wf = round(w / ng * 1000)
        strips = [b for b in m1 if b.height() > wf // 2]           # sources and drains, left to right
        gpads = [b for b in m1 if b.height() <= wf // 2]           # gate pads above the fingers
        sources, drains = strips[0::2], strips[1::2]
        x_out = ring.right + 800                                   # where the stubs start
        rows.append((name, y, ring))

        # drains: a Via1 on each strip, a Metal2 bar across, low; sources: the same, high
        for strips_, net, yy in ((drains, d_net, y + wf // 4), (sources, s_net, y + 3 * wf // 4)):
            for s in strips_:
                via("via", s.center().x, yy, "met1", "met2")
            box("met2", strips_[0].center().x - PAD["via"] // 2, yy - BAR_W // 2, x_out, yy + BAR_W // 2)
            stubs[net].append((yy, x_out))

        # gates: the pads are at two heights; a Metal1 bar over the upper ones, the
        # lower ones joined to it, the bar out to the right
        gtop = max(b.top for b in gpads)
        gbot = gtop - 230
        for b in gpads:
            if b.top < gbot:
                box("met1", b.left, b.top - 10, b.right, gbot + 10)
        box("met1", gpads[0].left, gbot, x_out + PAD["via"] // 2, gtop)
        gy = (gbot + gtop) // 2
        via("via", x_out, gy, "met1", "met2")
        stubs[g_net].append((gy, x_out))

        # the ring: contacts along its bottom side, a Metal1 bar to the right
        ry = ring.bottom + GRW // 2
        xc = ring.left + 400
        while xc + 400 < ring.right:
            box("mcon", xc - 85, ry - 85, xc + 85, ry + 85)
            xc += 600
        box("met1", ring.left + 200, ry - 150, x_out + PAD["via"] // 2, ry + 150)
        via("via", x_out, ry, "met1", "met2")
        stubs["VSS" if kind == "n" else "VDD"].append((ry, x_out))

        right_edge = max(right_edge, x_out + 600)
        y += ring.top + ROW_GAP - ring.bottom             # the next ring starts ROW_GAP above this one
        if name == "M2":
            y += NP_GAP

    # --- routing channel: one vertical Metal3 trunk per net -------------------------------
    x_trunk = {n: right_edge + 1500 + i * TRUNK_PITCH for i, n in enumerate(NETS)}
    chan_right = max(x_trunk.values()) + 1500

    # --- Miller capacitor right of the channel: top plate (Metal4) out1, bottom (Metal3) OUT
    cx0, cy0 = chan_right + 4000, 8000
    cap = pcell("mim_cap", {"w": SKY130.cc_side, "l": SKY130.cc_side}, cx0, cy0)
    m4, _ = merged(cap, "met4", cx0, cy0)
    plate = max(m4, key=lambda b: b.width())                  # the top plate
    strap = min(m4, key=lambda b: b.width())                  # the bottom plate's Metal4 strap
    # top plate: a Metal4 stub left from its middle
    m4_stubs["out1"].append((plate.center().y, plate.left + 1000))
    # bottom plate: down from the strap, then left under the capacitor
    by = cy0 - 3000
    box("met4", strap.left, by - 300, strap.right, strap.bottom + 100)
    m4_stubs["OUT"].append((by, strap.right))

    # Metal4 stubs to their trunk, Via3 down to Metal3
    for net, items in m4_stubs.items():
        for sy, sx in items:
            x = x_trunk[net]
            box("met4", x - PAD["via3"] // 2, sy - 300, sx, sy + 300)
            via("via3", x, sy, "met3", "met4")

    # Metal2 stubs to their trunk, Via2 up to Metal3; then the trunks
    for net in NETS:
        ys = [sy for sy, _ in stubs[net]] + [sy for sy, _ in m4_stubs[net]]
        if not ys:
            continue
        x = x_trunk[net]
        for sy, sx in stubs[net]:
            box("met2", sx, sy - BAR_W // 2, x + PAD["via2"] // 2, sy + BAR_W // 2)
            via("via2", x, sy, "met2", "met3")
        y1, y2 = min(ys) - PAD["via3"] // 2, max(ys) + PAD["via3"] // 2
        if net in PINS:
            y2 = max(y2, y1 + 3000)
        box("met3", x - TRUNK_W // 2, y1, x + TRUNK_W // 2, y2)
        if net in PINS:
            top.shapes(li["met3.pin"]).insert(pya.Box(x - TRUNK_W // 2, y2 - 1000, x + TRUNK_W // 2, y2))
            top.shapes(li["met3.label"]).insert(pya.Text(net, pya.Trans(x, y2 - 500)))

    ly.write(out)
    print(f"written {out}: {top.bbox()}")


if __name__ == "__main__" and "out" in globals():
    _generate(globals()["out"])
