# Design: several PDKs in FOSSEDAlab

Status: agreed (2026-12-02). Done: step 1 (IHP description), step 2 (workspaces, import),
step 3 (the PDK of a workspace and of a course; sky130A description), step 4 (corners and Monte
Carlo from the description; gf180mcuD and ihp-sg13cmos5l), step 5 (DRC/LVS/PEX per PDK,
`selftest --pdk`, *Help > PDKs*), step 6 (`pdk-detect` and *Tools > Add a PDK*,
*Replace devices*, tutorial chapter 14). Detected descriptions of the image's PDKs pass the
self-test as they are (gf180mcuD: plus a `drc_waive` line).

Findings while doing 4–5 (image 2026.07):
* sky130A: `run_lvs.py` looks for its deck in the wrong folder, so the description runs
  `sky130.lvs` itself; xschem's netlists need `convert_subckts=true` and `scale=true`.
* gf180mcuD: all devices share `sm141064.ngspice`, so families are `known_only`. Its
  statistical switches gave no spread in ngspice: no Monte Carlo for now. DRC density
  rules are off by default (as for IHP).
* Self-test of a lone standard cell: sky130 needs `lvs_sub` (no substrate tap); gf180's
  tap-distance rules DF.13/14_MV are waived.

## What students and teachers should be able to do

* Start a **new workspace for another PDK** (sky130A, gf180mcuD,
  ihp-sg13cmos5l, ...) and use the whole flow in it: schematic, simulation
  environment (corners, Monte Carlo, sweeps), layout, DRC, LVS, PEX.
* Have several workspaces and switch between them.
* **Import libraries** from another workspace, or from any folder, browsing for
  them. This is also how a design moves to another PDK: create a new workspace
  for that PDK and import the libraries into it.
* A teacher can **add a PDK** that FOSSEDAlab does not know yet (any open_pdks
  style tree) with a wizard that detects most of it, and say which PDK a course
  uses.

IHP SG13G2 stays the default: an existing workspace keeps working without
changes.

## The model: one PDK per workspace, fixed when it is created

A workspace (the folder with `fossedalab.lib`, its libraries, `sim/`,
`verif/`) is the design project. Its PDK is chosen when it is created and
written in the first line of `fossedalab.lib`:

```
PDK sky130A
DEFINE work      libs/work
DEFINE inv130    libs/inv130
INCLUDE /home/teacher/course/fossedalab.lib
```

Rules:

1. **The PDK is fixed.** The program offers no way to change it. To use another
   PDK, the user creates a new workspace and imports the libraries. A file
   without a `PDK` line is an IHP SG13G2 workspace, so every existing workspace
   means what it meant before.
2. The PDK's read-only device libraries (`sky130_fd_pr`, standard cells,
   example testbenches) appear in the Library Manager under "PDK sky130A
   (read only)", as the IHP ones do now. Only that PDK's libraries are there.
3. Everything in the workspace runs with its PDK: xschem, ngspice, KLayout,
   magic. One workspace, one PDK means one set of settings per process, as now.
4. An `INCLUDE`d file whose `PDK` line names another PDK is not loaded. The
   Library Manager shows it as "other PDK (sky130A), not used".
5. **Courses:** a course fixes its PDK, and its students' course workspaces get
   it when they are created.

Note on the word: FOSSEDAlab's "Projects" are chains of simulations (the op-amp
characterisation). The thing that has a PDK is the **workspace**. The program
says "workspace" everywhere so the two are not confused.

## Workspaces: new, open, recent

New items in the *File* menu:

* **New workspace...**: a dialog with
  * Name.
  * Folder: `~/fossedalab-workspaces/<name>` by default, with *Browse...*. (Not
    `~/fossedalab-<name>`: that is how course workspaces are named.)
  * **PDK:** a list of the known PDKs, each with what it supports. The selected
    one is shown read-only afterwards.
  * *Import libraries after creating it*: a checkbox that opens the import
    dialog below.
* **Open workspace...**: browse to a folder that has a `fossedalab.lib`.
* **Recent workspaces:** a submenu with the last ones opened. It is remembered
  in the preferences, and the last one used opens at start-up.

The title bar and the status line show the workspace name and its PDK. The
default workspace `~/fossedalab` and the course workspaces stay as they are.

## Importing libraries (Library > Import libraries...)

1. **Source:**
   * *From a workspace...*: browse to its folder or its `fossedalab.lib`, or
     pick one from the recent list.
   * *From a folder...*: a library folder (`<cell>/<cell>.sch|.sym|.gds...`) or a
     folder that holds several.
2. **The source's libraries** in a checklist. For each one:
   * how many cells it has;
   * the PDK it uses, read from the source's `PDK` line or detected from the
     device symbols its schematics use (`sg13g2_pr/...`, `sky130_fd_pr/...`);
   * whether its name is already taken here (the user can rename it).
3. **How:**
   * *Copy* (the default): an independent copy under `libs/`.
   * *Link*: a `DEFINE` to the original folder. Changes are shared with the
     source, and the library is read-only if the user can't write there.
   * *Include the whole file* (`INCLUDE`): for a teacher's shared libraries.
4. **When the PDKs differ:**
   * Copy is the only option, and the dialog says the cells' devices belong to
     the other PDK and must be replaced.
   * After the import, the cells with foreign devices are listed with a
     "Wrong PDK" mark, and the hierarchy check (Check) names each device to
     replace.
   * A **device replacement** helper is a later step: a table mapping, for
     example, `sg13g2_pr/sg13_lv_nmos` to `sky130_fd_pr/nfet_01v8`, with W/L
     scaled by a factor. It is applied to the schematics of the imported
     libraries.
   * Layouts (GDS) of another PDK are never copied (different layers); the
     dialog says so.
   * Simulation setups, Verilog-A models, notes and SPICE views are copied.

Same as a command:

```
fossedalab import-lib ~/fossedalab opamp_tut [--as opamp130] [--link | --include]
fossedalab import-lib ~/old_designs/filters --list
```

## The PDK description file

One TOML file per PDK. Python 3.12 in the image reads TOML without extra
packages, and teachers can edit TOML by hand. Paths are relative to the PDK
folder (`$PDK_ROOT/<name>`, the open_pdks layout:
`libs.tech/<tool>`, `libs.ref/<library>/<format>`).

Example for sky130A, with values read from the 2026.07 image:

```toml
name   = "sky130A"
title  = "SkyWater SKY130 (130 nm)"
root   = "$PDK_ROOT/sky130A"
vdd    = 1.8
std_cells = "sky130_fd_sc_hd"         # STD_CELL_LIBRARY
env    = { }                           # extra variables (gf180mcuD: GF_PDK_OPTION = "D")
devices = ["sky130_fd_pr/"]            # symbol prefixes: used to detect a library's PDK

[xschem]
rc = "libs.tech/xschem/xschemrc"
libraries = [
  { name = "sky130_fd_pr",    dir = "libs.tech/xschem/sky130_fd_pr",   about = "Primitive devices" },
  { name = "sky130_stdcells", dir = "libs.tech/xschem/sky130_stdcells", about = "Standard cells (symbols)",
    layout = "libs.ref/sky130_fd_sc_hd/gds/sky130_fd_sc_hd.gds" },
  { name = "sky130_tests",    dir = "libs.tech/xschem/sky130_tests",   about = "Example testbenches", examples = true },
]

[ngspice]
init_dir = "libs.tech/ngspice"         # SPICE_USERINIT_DIR
# Line a new testbench gets (the Simulation Environment changes the section).
models = ".lib {root}/libs.tech/combined/sky130.lib.spice tt"

# One family per model file whose section the corners choose.
[[ngspice.family]]
name     = "mos"
lib      = 'sky130\.lib\.spice'        # regex on the .lib line
sections = ["tt", "ss", "ff", "sf", "fs"]
typical  = "tt"
# Monte Carlo: section for each kind of variation ({s} = the corner's section)
montecarlo = { mismatch = "{s}_mm", process = "mc", both = "mc" }

[klayout]
tech = "sky130A"                       # the .lyt name, for the layout editor
# {gds} {cell} {cdl} {out}: filled in by the flow. Reports are read from
# KLayout's .lyrdb / .lvsdb files, the same for every PDK.
drc = "klayout -b -r {root}/libs.tech/klayout/drc/sky130A_mr.drc -rd input={gds} -rd topcell={cell} -rd report={out}/drc.lyrdb"
lvs = "python3 {root}/libs.tech/klayout/lvs/run_lvs.py --layout={gds} --netlist={cdl} --top_lvl={cell} --run_dir={out}"

[magic]
rc = "libs.tech/magic/sky130A.magicrc"  # PEX and the magic layout editor
```

The IHP file says the same things FOSSEDAlab now hardcodes: three families
(`cornerMOS(lv|hv).lib` with `mos_tt...`, `cornerCAP.lib`, `cornerRES.lib`),
the Monte Carlo suffixes `_mismatch`/`_stat`, and `run_drc.py`/`run_lvs.py`.
Writing it first, and checking that every test still gives the same numbers,
proves the format.

Where they live, first found wins:

| Place | Who writes it |
|---|---|
| `~/.config/fossedalab/pdks/*.toml` | the user (trying a PDK out) |
| `<course>/pdks/*.toml` | the course's teachers |
| `/etc/fossedalab/pdks/*.toml` | the administrator |
| `$PREFIX/share/pdks/*.toml` | shipped: ihp-sg13g2, ihp-sg13cmos5l, sky130A, gf180mcuD |

A folder under `$PDK_ROOT` with no description gets a **detected** one: the
xschemrc, the magicrc, the `.lyt` and the `.lib` sections are found by name.
DRC and LVS stay "not set up" until someone writes the commands. Such a PDK
can be used for schematics and simulation straight away.

## How a tool runs with the workspace's PDK

Everything runs in the same container: every PDK is already in the image.
Each process started for the workspace gets the variables `sak-pdk` would set,
taken from the description:

```
PDK, PDKPATH, SPICE_USERINIT_DIR, KLAYOUT_PATH, STD_CELL_LIBRARY, + env
```

* **xschem:** the workspace's generated `.fossedalab/xschemrc` sources its PDK's
  xschemrc instead of IHP's. Nothing else changes.
* **ngspice:**
  * Jobs run with the PDK's `SPICE_USERINIT_DIR`.
  * Corners and Monte Carlo replace sections using the PDK's families instead
    of the IHP regexes (`simenv.set_section`).
  * The Simulation Environment's corner columns and Monte Carlo choices come
    from the PDK.
  * New testbenches get the PDK's `models` line.
* **KLayout:**
  * `KLAYOUT_PATH` and `-t <tech>` come from the PDK.
  * DRC and LVS run the PDK's command templates.
  * Their reports are parsed as now.
* **magic (PEX):** the PDK's magicrc.

`runtime/container-env.sh` sets `PDK` once at start-up. It will take the PDK
from the workspace being opened, so a terminal opened from FOSSEDAlab is set up
for it too.

In code, `config.PDK`/`config.pdk()`/`IHP_*` become a `Pdk` object (new
`pdks.py`):

```python
ws.pdk                           # pdks.get(<the PDK line>, default "ihp-sg13g2")
ws.pdk.path("libs.tech", "xschem")
ws.pdk.env()                     # variables for a subprocess
ws.pdk.libraries()               # read-only Library objects (was _pdk_libraries)
ws.pdk.family_for(lib_line)      # corner families
pdks.detect_library(lib)         # which PDK a library's schematics use
```

## Other user interface

* **Help > PDKs:** for each known PDK, which parts are set up:

  | PDK | Schematic | Simulation | Corners/MC | Layout | DRC | LVS | PEX |
  |---|---|---|---|---|---|---|---|
  | ihp-sg13g2 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
  | sky130A | ✓ | ✓ | ✓ | ✓ | (to test) | (to test) | (to test) |

  Each mark comes from a check, `fossedalab selftest --pdk sky130A`. The check
  builds an inverter from the PDK's devices, simulates it at every corner, and
  runs DRC and LVS on one of the PDK's standard cells. The same table appears
  in *New workspace*.
* **Tools > Add a PDK... (the "new PDK" interface):** a wizard in four steps.
  1. **Folder:** pick a folder under `$PDK_ROOT`, or anywhere else, in the
     open_pdks layout.
  2. **What was found:** xschemrc, device libraries, model `.lib` files with their
     sections, `.lyt`, DRC/LVS decks, magicrc, standard cells. Each comes with a
     field to correct it.
  3. **Corners:** the sections read from the chosen model file. The user picks
     which ones are corners and which are Monte Carlo.
  4. **Test:** runs the selftest above and shows the table row. **Save** writes
     the TOML file (for me / for the course / for the system).
* **Course settings:** the course's PDK, chosen when the course is created and
  fixed afterwards, like a workspace's.

## Command line

```
fossedalab pdks                             # known PDKs and what each supports
fossedalab pdk-detect /foss/pdks/X          # writes a first description to stdout (step 6)
fossedalab -w ~/fossedalab-workspaces/inv130 init --pdk sky130A
fossedalab -w ~/fossedalab-workspaces/inv130 ...   # any command, in that workspace
fossedalab import-lib SOURCE [LIB...] [--as NAME] [--link | --include]
fossedalab selftest --pdk sky130A
```

## Plan, in steps that each leave everything working

1. **`Pdk` object and IHP description.** Replace every hardcoded IHP path and
   regex with the object loaded from `ihp-sg13g2.toml`. The whole test suite and
   the tutorial numbers must stay identical.
2. **Workspaces and import, still IHP only.** These are useful even before
   there is a second PDK:
   * *New / Open / Recent workspace*.
   * `fossedalab -w`.
   * *Import libraries* (copy, link, include) with browsing.
3. **The PDK of a workspace.** The `PDK` line, `ws.pdk`, the environment of each
   process, the xschem rc, the Library Manager's PDK node, *New workspace* with
   PDK, the course PDK, and the "other PDK" checks in import and INCLUDE.
4. **Simulation per PDK.** Families and Monte Carlo from the description; the
   sky130A and gf180mcuD files; an inverter testbench for each at every corner.
5. **DRC/LVS/PEX per PDK.** Command templates; selftest `--pdk`; the
   *Help > PDKs* table.
6. **Adding a PDK and moving a design.** `pdk detect`, the wizard, the device
   replacement helper, tutorial chapters ("Several workspaces", "Using another
   PDK") and reference rows.
7. **The tutorial for each PDK** (agreed 2026-12-02). The reader chooses a PDK in
   the WordPress plugin and gets the same tutorial with that PDK's pictures and
   values.
   1. *Per-PDK text, IHP only:*
      * The values in the chapters become placeholders, filled from each PDK's
        results file: device names (`sg13g2_pr/sg13_lv_nmos`), model sections
        (`mos_tt`), supply, measured numbers.
      * The pictures go in `content/img/<pdk>/`.
      * The plugin gets a PDK selector: a choice on the page, remembered in the
        browser, plus a shortcode attribute `pdk="..."` for a fixed one.
      * `fossedalab shots --pdk NAME` writes the results file and the pictures for
        one PDK and checks the numbers against them.
      * Nothing visible changes for IHP.
   2. *sky130A:*
      * The op-amp generator with sky130 devices, sized for 1.8 V; specs chosen
        anew if needed.
      * The schematic, simulation, corner, Monte Carlo, sweep and characterisation
        chapters first.
      * The layout chapters need a sky130 layout generator: IHP's layout script
        uses IHP's KLayout PCells, which sky130A does not ship (magic's device
        generators or gdsfactory instead). Until then they say the layout part
        is shown with IHP.
   * Done (7.1): the plugin reads `content/pdks.json`, `content/values/<pdk>.json`
     (`{{v:key}}`), `content/pdk/<pdk>/<chapter>.html` and `content/img/<pdk>/`, and shows a
     PDK selector when there are several; `fossedalab shots` writes the 63 checked values.
     Decision: the IHP chapters keep their numbers as text. They quote many more numbers
     than the checked ones (model fits, corner tables, sweeps, worked answers), so a
     sky130 version is a chapter of its own (`content/pdk/sky130A/`), written from a sky130
     run, not the IHP text with some numbers swapped.
   * Done (7.2): `examples/opamp.py` takes a kit per PDK (devices, Miller cap, models,
     supply, specs). sky130A: the IHP sizes with a 20 um Miller cap, at 1.8 V and VCM 1.0 V:
     83.7 dB, 17.1 MHz, 61.1 deg, 147 uW (tt, 27 C); like IHP, only the 15 MHz UGF fails, at
     125 C. Specs of its own: power <= 160 uW, A0 >= 75 dB, input range 0.8 / 1.1 V, swing
     0.45 / 1.45 V, noise <= 550 nV/rtHz at 1 kHz (every corner passes, as with IHP). No
     layout, and no exercise solution, for sky130 yet. The IHP example is unchanged.
   * Done (7.3): `fossedalab shots --pdk sky130A` (no layout parts) writes
     `content/values/sky130A.json` and the pictures in `content/img/sky130A/`. The sky130
     chapters (`content/pdk/sky130A/`): overview, getting started, schematic, simulation,
     Verilog-A, corners, calculator, sweeps, Monte Carlo, model Monte Carlo, projects,
     characterisation 13.1-13.6. Shown with IHP, with the note: layout, verification,
     post-layout, exercise. Shared as they are: 13, 14, reference, admin. What differs is
     said in the text: temperature dominates the corners, process spreads less than
     mismatch, CMRR is set by mismatch, the narrower input range.
   * Done (7.4): the SKY130 layout. `examples/opamp_layout_sky130.py` draws the op-amp
     with the PDK's KLayout PCells (library skywater130, gdsfactory): each transistor
     in a guard ring, a 20 µm MIM capacitor; DRC clean, LVS match, 70 devices and 476
     capacitors extracted. Chapters 5-7 have SKY130 versions; only the exercise is
     shown with IHP. Found on the way:
     - SKY130's ngspice models choose their bin from the total W, so `W=8 nf=4` is
       simulated as an 8 µm transistor while each drawn finger is 2 µm: the bias
       currents were 15-20 % off the layout. The SKY130 kit writes each transistor as
       its fingers in parallel (`per_finger`: `W=2 nf=1 mult=4`); schematic and
       post-layout now agree in DC. All SKY130 numbers were retaken.
     - The SKY130 KLayout DRC deck checks nothing unless given `feol`, `beol`
       (and `offgrid`): every SKY130 DRC so far had passed without checking. The
       description and `pdk-detect` now pass them.
     - KLayout's SKY130 LVS deck knows the MIM capacitor as
       `C… sky130_fd_pr__model__cap_mim A=… P=…`, not as xschem's (Netgen's)
       `XC… sky130_fd_pr__cap_mim_m3_1 W=… L=…`: `[klayout.lvs_devices]` in the PDK
       description rewrites those lines of the LVS netlist (`flows.lvs_rewrite`).
   * Done (7.5): the exercise's solution for SKY130 (`Kit.solution`, fitted like IHP's
     from the transistor-level Monte Carlo: FP2 26.89 MHz, GBW 18.97 MHz), and its
     chapter: the SKY130 tutorial has no IHP chapter left. Checking it showed that the
     calibrated model gives half a degree less phase margin than the transistors, in
     both PDKs: the model's ROUT (100 ohm) and the 1 pF load add a pole at 1.6 GHz that
     the exercise's formulas leave out. Question 2 now says so.
   * The SKY130 run of `fossedalab shots --pdk sky130A` takes about 3.5 hours (its
     models simulate much more slowly than IHP's), and that run is the
     strictest test of steps 4–5 on a real design.
   * The videos stay IHP.

sky130A goes first in steps 4–5. It is the PDK with the most outside material
for students, and the one the student's question was most likely about.

## Not in scope

* Installing PDKs (ciel/volare): the image already has four. A PDK outside the
  image works if its folder is bound into the container (`FOSSEDALAB_BINDS`).
* Mixing PDKs inside one workspace or one simulation (multi-die, chiplets).
* Changing a workspace's PDK in place.
* The commercial 0.35 µm process (under NDA): a description could be written
  locally, but none is shipped.
