# FOSSEDAlab

A library-based design environment for teaching analog IC design with free
tools and the IHP SG13G2 open PDK: a Library Manager (libraries → cells →
views) that opens each view in the right program, cross-links schematic ↔
layout ↔ hierarchy, runs simulation/DRC/LVS/PEX, and a supervisor mode to
follow every student from one window. Plus the install scripts for a
Scientific Linux 7 server and a WordPress plugin with the tutorial.

*FOSSEDAlab was called FOSSLab until December 2026.* What existed before keeps
working: `/etc/fosslab.conf` and `FOSSLAB_*` settings (read as `FOSSEDALAB_*`),
the `fosslab*` commands and `python3 -m fosslab`, workspaces `~/fosslab` with
their `fosslab.lib`, and the plugin's `[fosslab_tutorial]` shortcodes. Updating a
server: `sudo bash install/install.sh 40` writes `/etc/fossedalab.conf` from the
old file (settings renamed, values kept, so the install folder, groups and the
students' workspace names stay as they were).

**Tutorial:** https://memristors.uib.es/index.php/education/fosslab/ (an op-amp in IHP SG13G2 from schematic to
post-layout simulation, corners and Monte Carlo, with FOSSEDAlab).

**Projects** chain simulations: each step is a testbench, one of its setups and
an analysis (nominal, corners, Monte Carlo), and its design variables can take
earlier steps' outputs (corner by corner, Monte Carlo run by run on the same
chips, or statistics). Steps run in dependency order and only when something
changed (`projects/<name>.project.json`; menu *Projects*, `fossedalab project`).

**The calculator** (Simulation Environment, *Outputs > Calculator...*) writes ngspice
measurements from plain choices: what to measure (unity-gain frequency, phase and
gain margins, slew rate, settling, overshoot, delay, noise at a frequency, ...),
the signal (the testbench's nets and sources) and a few numbers; *Try it* runs the
testbench once and shows the value (`calculator.py`).

**Analyses and parametric sweeps** (Simulation Environment, tabs *Analyses* and
*Parametric sweep*): op, dc, ac, tran and noise as forms, from which the
`.control` block is written (or imported from the testbench's own); and sweeps of
design variables or the temperature (list, linear, logarithmic; nested; optionally
at every corner), each output plotted against the swept variable
(`analyses.py`; `fossedalab analyses`, `fossedalab sweep`).

**Workspaces and PDKs.** Each workspace has one PDK, chosen when it is created
(*File > New workspace*, `fossedalab -w FOLDER init --pdk sky130A`) and fixed from
then on: IHP SG13G2 by default, or any PDK described in `share/pdks/*.toml`
(shipped: ihp-sg13g2, ihp-sg13cmos5l, sky130A, gf180mcuD; see `docs/design-pdk.md`).
`fossedalab selftest --pdk NAME` runs an inverter of the PDK through every flow (corners and
Monte Carlo included; gf180mcuD has no Monte Carlo yet); *Help > PDKs* shows the results. To move a design to
another PDK, create a workspace for it and *Import libraries* (copy, renamed if
needed; or link / include read only within the same PDK). A course fixes the PDK
of its students' workspaces. `fossedalab pdks` lists what is known.

```
fossedalab/
  runtime/fossedalab-run      host wrapper: runs any tool inside the IIC-OSIC-TOOLS image
  runtime/container-env.sh rebuilds the image's environment for the real user and $HOME
  bin/                     xschem, klayout, ngspice, ... fossedalab: symlinks to fossedalab-run
  libexec/                 commands inside the image (fossedalab, fossedalab-supervisor)
  app/fossedalab/             the manager (Python 3 + Tk, runs inside the image)
    workspace.py           design database: fossedalab.lib, libs/<lib>/<cell>/<cell>.<view>
    xschemfile.py          read xschem files; symbols from pins; schematics from netlists
    hierarchy.py           design tree, resolving symbols like xschem does
    templates.py           new views, testbenches, GDS helpers
    tools.py               launch xschem/KLayout/Magic/editor set up for the workspace + IHP
    flows.py               netlist, simulate, DRC, LVS, PEX, Verilog-A (OpenVAF)
    views.py               which view of each cell a testbench simulates (schematic,
                           extracted, Verilog-A; the place to add digital views)
    course.py              courses: teachers, students, settings (one text file each)
    simenv.py              Simulation Environment: design variables, views,
                           outputs with specs, corners, Monte Carlo; saved in
                           <tb>.simenv.json (named setups: <tb>.<name>.simenv.json)
    project.py             projects: steps in order, outputs of some as inputs of others
    calculator.py          ngspice measurements from plain choices (the calculator)
    analyses.py            analyses as forms (-> .control block) and parametric sweeps
    pdks.py                PDK descriptions (share/pdks/*.toml): paths, corners, DRC/LVS
    pdkdetect.py           a first description of a new PDK (fossedalab pdk-detect, Tools > Add a PDK)
    replace.py             another PDK's devices -> this PDK's, in imported libraries
    libimport.py           several workspaces (recent, last opened) and importing libraries
                           (copy with renaming, link, include)
    examples/              the tutorial's op-amp: generator (opamp.py), layout script
                           with IHP PCells (opamp_layout.py), Verilog-A models
    gui/                   Library Manager, Simulation Environment, Projects, hierarchy
                           browser, flow window, roster
    integrations/          FOSSEDAlab menu for xschem (Tcl), KLayout cell selection
    selftest.py            every tool and the whole flow on a real IHP inverter
  share/klayout/pymacros/  FOSSEDAlab menu for KLayout
  share/pdks/              one TOML file per PDK (docs/design-pdk.md)
  docs/                    design notes
  install/                 SL7 install (install.sh, fossedalab.conf), fossedalab-course
                           (applies courses on the server: plain bash, any Linux)
  wordpress/               the tutorial plugin (build_zip.sh -> upload to WordPress)
  tests/                   run_all.sh: self-test, xschem/KLayout integration, GUI smoke
```

## How it fits together

Every program runs inside one image (IIC-OSIC-TOOLS 2026.07: xschem 3.4.8RC,
KLayout 0.30.9, ngspice-46, Magic 8.3.678, OpenVAF, Netgen, the IHP PDK),
through Apptainer on the server (Podman also works, for a workstation).
`fossedalab-run` starts it as the calling user, with their real home, so files
belong to the student. Settings the image keeps in its read-only `/headless`
home (KLayout config, data dirs) are moved to the user's home; the first
KLayout start gets the image's curated `klayoutrc`.

Cross-linking: the manager writes `<workspace>/.fossedalab/xschemrc`
(IHP's xschemrc + the workspace libraries + `integrations/xschem_fossedalab.tcl`),
which adds a FOSSEDAlab menu to xschem and makes xschem's own Simulate use
`sim/<lib>/<cell>`. KLayout loads `share/klayout/pymacros/fossedalab.py` from
`KLAYOUT_PATH`. Both menus call the `fossedalab` command (`open --file X --view
layout`, `hier --gui`, `lvs --show`, ...), which talks to a running manager
over a local socket (`reveal`, `refresh`).

Supervision: teachers (group `fossedalab-staff`) get read access to each
student's `~/fossedalab` through ACLs (set by `add_students.sh`, kept up to date
by the wrapper at every `fossedalab` start). `fossedalab-supervisor` lists the
students (group `fossedalab`) and opens any workspace read only; flows the
teacher runs there write to the teacher's own workspace.

## Installing on a Scientific Linux 7 server (step by step)

You need: the `fossedalab/` folder on the server, a sudoer account, internet
access (yum repositories and Docker Hub) and about 45 GB of free disk
during the image build (15 GB afterwards). It also works on EL8/9/10.

### 0. Before you start

Each user's design workspace will be `~/fossedalab`, so the install folder
must **not** be `~/fossedalab`. Move it, e.g.:

```bash
mv ~/fossedalab ~/fossedalab-src
cd ~/fossedalab-src            # every command below runs from here
df -h /opt                  # room for the image?
```

### 1. Edit the configuration

```bash
vi install/fossedalab.conf
```

| Line | What to put |
|---|---|
| `FOSSEDALAB_TEACHERS="rodrigo"` | your user name (and other teachers', space separated) |
| `FOSSEDALAB_IMAGE=/opt/fossedalab/images/...sif` | a disk with room if `/opt` is small, e.g. `/data/fossedalab/iic-osic-tools_2026.07.sif` |
| `FOSSEDALAB_TUTORIAL_URL=` | the tutorial page (default: https://memristors.uib.es/index.php/education/fosslab/) |
| `FOSSEDALAB_INSTALL_X2GO=yes` | `no` if students only use `ssh -X` |

### 2. System packages and permissions (about 10 min)

```bash
sudo bash install/install.sh 10 20
```

SL7 and EPEL 7 are end-of-life and their normal repositories give 404: the
script points them at the archives (`ftp.scientificlinux.org/.../obsolete/`,
`archives.fedoraproject.org`) and keeps the originals as `*.repo.fossedalab-orig`.
It installs Apptainer + apptainer-suid, ACL tools, fonts, xauth, X2Go and XFCE.

If the output warns about `namespace.unpriv_enable=1` (only matters when
apptainer-suid could not be installed):

```bash
sudo grubby --update-kernel=ALL --args=namespace.unpriv_enable=1
sudo reboot
```

### 3. The tool image (about 1 hour)

Run it inside `screen` so a dropped connection does not stop it
(`screen -S FOSS`; detach `Ctrl-a d`, reattach `screen -r FOSS`):

```bash
sudo bash install/install.sh 30
```

It downloads IIC-OSIC-TOOLS 2026.07 (all the EDA tools + the IHP SG13G2 PDK)
and turns it into one `.sif` file, then runs a command inside it to prove
Apptainer works.

Not enough space or bandwidth on the server? Build the image on any machine
with Apptainer (e.g. Rocky: `sudo dnf install epel-release apptainer`) and copy it:

```bash
install/build_sif.sh 2026.07
scp iic-osic-tools_2026.07.sif server:/opt/fossedalab/images/
```

then run step 30 on the server anyway (it finds the file and only checks it).

### 4. FOSSEDAlab, groups and teachers

```bash
sudo bash install/install.sh 40 50
```

Step 40 installs FOSSEDAlab into `/opt/fossedalab`, `/etc/fossedalab.conf`, the
system-wide PATH and the desktop menu entries. Step 50 creates the groups
`fossedalab` (students) and `fossedalab-staff` (teachers) and adds you to the latter.

**Log out and log in again** (new group, new PATH).

### 5. Check everything works (about 1 minute)

As yourself, without sudo:

```bash
bash install/60_check.sh
```

Every line must say `[PASS]`, ending with `ALL PASSED`: every tool, and the
full IHP flow on an inverter (simulation, DRC, LVS, PEX, post-layout simulation).

### 6. Create a course and add the students

Courses are managed from the Supervisor (`fossedalab-supervisor`, menu
*Courses*); each course has its teachers, its students, its own Unix groups
(`fl-<id>` students, `fl-<id>-t` teachers) and a workspace per student,
`~/fossedalab-<id>`, that only that course's teachers can see.

1. *Courses > New course (wizard)...*: id (e.g. `micro-2026`), title,
   teachers, students (*Import CSV...* or *Paste a list...*: `user,Full Name`
   per line), teachers' access (read, or read+write), and whether the students
   get the tutorial's op-amp as a library (none, one shared read-only copy, or
   a copy of their own). It is saved as a draft in
   `~/.config/fossedalab/courses/<id>.course`.
2. The *Apply* dialog shows what will change and the command to run, as
   yourself, in a terminal on the server:
   ```bash
   sudo /opt/fossedalab/bin/fossedalab-course apply ~/.config/fossedalab/courses/micro-2026.course
   ```
   Missing accounts are created with a random first password (shown to the
   course's teachers in *Courses > Students*, to be changed at the first
   login); existing accounts, local or LDAP, are only added. Removing a
   student keeps their account and work. Safe to repeat.
3. Restart the Supervisor: the course appears in its *Course* selector.

Load, save, duplicate (next year's edition) and archive courses from the same
menu; `fossedalab-course list | show ID | archive ID` on the server. A course is a
plain text file, so it can also be written by hand (see `app/fossedalab/course.py`).
The previous single-course setup (`add_students.sh`, group `fossedalab`) still
works; step 50 turns its students into the course `default`, whose students
keep `~/fossedalab`.

### 7. Use it

- Students connect with X2Go (session type XFCE) or `ssh -X`, and run
  `fossedalab` (or *Development > FOSSEDAlab Library Manager*).
- You: `fossedalab` (your workspace), `fossedalab-supervisor` (Student selector +
  Roster), `fossedalab example opamp` (the tutorial's reference library).
- A student in several courses switches with *File > Course*.
- *Courses > Edit system configuration...* edits a copy of `/etc/fossedalab.conf`
  and gives the command that installs it (`sudo fossedalab-course system-config`).
- Look: *Tools > Interface > New / Classical* switches every open window at
  once and is remembered per user (`~/.config/fossedalab/gui.json`);
  `FOSSEDALAB_UI=new|classic` overrides it.

### If something fails

- Everything is logged in `/var/log/fossedalab-install.log`; any step can be
  re-run alone, e.g. `sudo bash install/install.sh 40`.
- `apptainer exec` fails with a user-namespace error: see step 2.
- No windows appear: `echo $DISPLAY` must be set (X2Go or `ssh -X`).
- `sudo bash install/uninstall.sh` removes FOSSEDAlab (never accounts or workspaces).

## Develop / test on a workstation with Podman

```
export FOSSEDALAB_RUNTIME=podman FOSSEDALAB_CONF=/nonexistent
bin/fossedalab                       # the Library Manager on ~/fossedalab
bin/fossedalab selftest
tests/run_all.sh                  # everything, on private Xvfb displays
```

## On your own Linux computer

Without a server: FOSSEDAlab and the tools run on your computer, in the
IIC-OSIC-TOOLS image with Podman. One script does it all, as yourself (it asks
for sudo only to install Podman and git if they are missing):

```bash
curl -fsSL https://raw.githubusercontent.com/rpicos-uib/fossedalab/main/install/personal.sh | bash
```

It puts FOSSEDAlab in `~/fossedalab-app`, writes `~/.fossedalab.conf`, adds
FOSSEDAlab to the PATH in `~/.bashrc`, downloads the tools' image (about 15 GB,
the first time only), runs the self-test (`--no-test` skips it), installs the
tutorial's op-amp in `~/fossedalab`, and prints how to connect an AI assistant.
Run it again to update. Then, in a new terminal: `fossedalab`.
Needs 30 GB free and 8 GB of RAM (16 GB better).

The first start is slow, once: Podman prepares the image for your user (it can
take several minutes, even when the image is already downloaded). FOSSEDAlab
says so and shows a clock meanwhile; later starts take seconds. To see what a
start does and how long each part takes, add `--verbose`
(`fossedalab --verbose`, `fossedalab-run -v TOOL ...`, `personal.sh --verbose`)
or set `FOSSEDALAB_VERBOSE=1`. The messages go to stderr.

To skip that preparation altogether, put `FOSSEDALAB_PODMAN_AS=root` in
`~/.fossedalab.conf`: the tools then run as the container's root, which on your
disk is you (the files you make are still yours), and the first start is as fast
as the others. The default, `user`, runs them with your own ids.

## On your own Windows 11 PC (WSL2)

**Untested:** not yet tried on a Windows PC.
Not needed to use a course server: X2Go has a Windows client (tutorial, chapter 1).
This is for working without a server. FOSSEDAlab runs in WSL2, Windows' own
Linux, whose WSLg shows Linux windows on the Windows desktop; the tools run in
the IIC-OSIC-TOOLS image with Podman, as on a Linux workstation.

Needs: Windows 11 with virtualization on (Task Manager > Performance > CPU:
"Virtualization: Enabled"), 30 GB free on C: (the image alone takes about 15 GB),
8 GB of RAM (16 GB better).

1. WSL and Ubuntu. In PowerShell as administrator, then restart Windows:
   ```
   wsl --install -d Ubuntu-24.04
   ```
   Open *Ubuntu 24.04* from the Start menu, choose a user name and password. If WSL
   was already installed: `wsl --update` in PowerShell.
2. Podman and git, and a check that Linux windows appear (`xeyes` opens a window):
   ```
   sudo apt update
   sudo apt install -y podman git x11-apps
   xeyes
   ```
3. FOSSEDAlab, and its settings. `install/personal.sh` (previous section) does
   this step and the next two; by hand (the workspace will be `~/fossedalab`,
   so the program goes to another folder):
   ```
   git clone https://github.com/rpicos-uib/fossedalab.git ~/fossedalab-app
   cat > ~/.fossedalab.conf <<'CONF'
   FOSSEDALAB_RUNTIME=podman
   FOSSEDALAB_BINDS="/home /mnt/wslg"
   CONF
   cat >> ~/.bashrc <<'RC'
   export FOSSEDALAB_CONF=$HOME/.fossedalab.conf
   export PATH=$HOME/fossedalab-app/bin:$PATH
   RC
   source ~/.bashrc
   ```
   (`/mnt/wslg` holds WSLg's display socket: the tools in the container need it.)
4. The tool image (about 15 GB; from 20 minutes to an hour):
   ```
   podman pull docker.io/hpretl/iic-osic-tools:latest
   ```
5. Check, then start:
   ```
   fossedalab selftest
   fossedalab
   ```

Keep the designs in the Linux home (`~/fossedalab`), not under `/mnt/c`: much
faster. Windows sees them in the Explorer at `\\wsl$\Ubuntu-24.04\home\<user>`.
To update: `cd ~/fossedalab-app && git pull` (and `podman pull` again for a new image).
No windows? `echo $DISPLAY` must say `:0`; run `wsl --update` and
`wsl --shutdown` in PowerShell, then open Ubuntu again. WSL takes at most half
the RAM: for big Monte Carlo runs, raise it in `%UserProfile%\.wslconfig`
(`[wsl2]` then `memory=12GB`).

## Use FOSSEDAlab from an AI assistant (MCP)

`fossedalab mcp` serves a workspace to an AI assistant (Claude Code, Claude
Desktop or any MCP client) over stdio. With Claude Code, on the server:

```bash
claude mcp add fossedalab -- /opt/fosslab/bin/fossedalab-run fossedalab mcp -w ~/fossedalab
```

`fossedalab mcp --print-setup` prints the exact commands for the computer it
runs on (with its paths and settings): for Claude Code there, for Claude Code
on another computer through ssh (the server runs here, the assistant on your
laptop), and for Claude Desktop. Add `--allow-edit` before `--print-setup` to
get them with that option. Through ssh:

```bash
claude mcp add --scope user fossedalab -- ssh -T -o BatchMode=yes SERVER /opt/fosslab/bin/fossedalab-run fossedalab mcp -w '~/fossedalab'
```

(ssh must log in without asking for a password. To see what the assistant
shows on the screen, open the Library Manager on the server, e.g. in X2Go.)

- **Read and run by default.** The assistant sees the libraries, cells,
  hierarchy, schematics and setups, runs a testbench (the nominal run with its
  outputs and specs, or the testbench as drawn), tries a measurement, runs
  corners, Monte Carlo, sweeps, projects, DRC, LVS and PEX, and reads the
  results with their charts. Long runs are background jobs, one at a time,
  that it can follow and cancel. It changes nothing
  unless the server is started with `--allow-edit`: then it can change a
  testbench's setup (variables, outputs and specs, corners, Monte Carlo,
  sweeps, analyses) and make libraries, cells, views, symbols and
  testbenches, and `undo_last` takes back its last change (it refuses if the
  files were changed since). It can also copy libraries into another of
  the person's workspaces with the same PDK. `--allow-destructive` also
  allows deleting and renaming cells and moving libraries. It looks at a new
  PDK's folder and runs a PDK's self-test by default; saving a new PDK
  description (for this user only, never for students) needs `--allow-pdk`
  as well. Before writing outside the workspace it must say what goes where
  and wait for a yes. It never draws schematics or layouts, and never
  installs the exercise's solution.
- **On the screen.** With a Library Manager open on the same workspace, the
  assistant can show things there: select a cell, open a schematic or layout,
  or open a testbench's Simulation Environment on a setup and tab (it never
  starts programs by itself). An open Simulation Environment loads a setup the
  assistant changed when it gets the focus, and asks first if it has unsaved
  edits.
- **A learning tool.** The server asks the assistant to explain each run,
  to point to the menu that does the same and to the tutorial chapter, and to
  guide exercises with hints instead of solving them.
- **A record.** Every call is written to `.fossedalab/assistant/log.jsonl` in
  the workspace (tools, runs, files changed; not the conversation). The first
  result of every session says so. Students are told that their teacher can
  read it: the supervisor's roster has an *Assistant* column and an
  *Assistant record* tab, and says "record changed" if a student's record was
  cut short or edited. Students see the same text in *Help > Assistant
  record*.
- **Exams.** `assistant off` in a course file (Supervisor > Courses: *Allow
  the AI assistant*) turns the server off for that course's students until it
  is turned on again.
- **Tutorial.** The chapter *An AI assistant in FOSSEDAlab*
  (`15-assistant.html`) shows the set-up, an example (the op-amp's corners and
  its phase margin), the record and the exam switch.

## The tutorial's example

`fossedalab example opamp` writes the reference library `opamp_tut`: a two-stage
Miller op-amp in IHP SG13G2 (A0 57.6 dB, UGF 16.2 MHz, PM 60.4 deg, 91 uW),
its DRC/LVS-clean layout drawn from IHP PCells, testbenches with their
Simulation Environment setups (15 corners, Monte Carlo), the project
`opamp_char` (offset in a follower, then the open-loop gain with the input
corrected by that offset, corner by corner and chip by chip), the project
`opamp_full` (the whole datasheet in twelve steps: power, gain and phase/gain
margins, CMRR, PSRR, noise, input common-mode range, output swing, slew rate,
over corners and mismatch; `examples/opamp_char.py`), and a Verilog-A
view of the op-amp with the setup `model` of `tb_opamp_ac` that simulates it
instead of the transistors (`--solution` adds the exercise's two-pole view
`opamp_2pole.va` and its setup `model_2pole`).

`fossedalab example opamp-supervisor`, for teachers, writes the same library as
the tutorial's own workspace has it, with the walkthroughs the students do by
hand already done: the setups `forms` (the AC with 20 points, a noise analysis
and the output `vn1k`) and `sweep` (ibias from 4u to 12u at -40, 27 and 125 C) of
`tb_opamp_ac` (chapter 8b), the Monte Carlo statistics in the setup `model`
(chapter 10), and the project `my_datasheet` with `tb_offset`, `tb_ol` and
`tb_cmrr` (chapter 13; in the library, not in `work`). It runs nothing; run
them and they give the tutorial's numbers (`tests/test_example_supervisor.py`).

### Retaking the tutorial's screenshots

On the machine where FOSSEDAlab is installed (e.g. the course server), as a
normal user: in the Library Manager, *Tools > Retake tutorial screenshots...*,
or `fossedalab shots [--out ~/fossedalab-shots] [--live]`. It rebuilds the op-amp
from scratch in that folder (never in `~/fossedalab`), runs every flow, takes
every screenshot from the real programs (`<out>/screenshots/`) and lists every
number the chapters quote next to this machine's value (about 10 minutes).
By default it uses a private virtual display; `--live` uses yours (the
pictures then show your X2Go desktop; do not touch the mouse meanwhile).

To put the new pictures straight into the plugin of a git clone and rebuild
its zip: `bash tests/server_shots.sh [--live]` from the clone.

## Tested

- On this workstation (Rocky 10, Podman, image 2026.07): `tests/run_all.sh`
  passes: 8 tools, the full flow on a real IHP inverter (schematic, symbol,
  testbench, simulation, DRC, LVS, PEX, post-layout simulation), the xschem
  and KLayout menus, the Tk windows and the supervisor, and the op-amp
  example (DRC, LVS, corners, Monte Carlo, Verilog-A model and its Monte Carlo,
  project opamp_char: chaining, same chips, re-runs only of what changed).
- On a Scientific Linux 7.9 container (bash 4.2, yum): install steps 10, 20, 40, 50
  and `add_students.sh` (SL7 and EPEL 7 repositories repointed to their
  archives; Apptainer 1.3.2 + apptainer-suid, X2Go, XFCE installed; ACLs give
  teachers read-only access), and the Apptainer branch of `fossedalab-run` with a
  small stand-in image (user, home, working dir, DISPLAY, binds, inherited ACLs).
- Courses: `tests/test_courses.sh` applies, changes, re-applies, archives
  and migrates courses as root (accounts, groups, ACLs, shared and per-student
  example library, who may apply) in throwaway CentOS 7 (bash 4.2), Rocky
  Linux 9 and Ubuntu 24.04 containers; `tests/test_courses_gui.py` drives the
  Supervisor's course windows.
- Not tested yet: the Windows 11 (WSL2) procedure above.
- Not tested here: the real 15 GB image under Apptainer on SL7's 3.10 kernel
  (step 30) and step 60. Run `install.sh 30 60` on the server; step 60 is
  the self-test above.

## License

Copyright 2026 R. Picos (Universitat de les Illes Balears).

Licensed under the Apache License, Version 2.0: see [LICENSE](LICENSE).
The tools FOSSEDAlab runs (xschem, ngspice, KLayout, Magic, OpenVAF, ...), the
IIC-OSIC-TOOLS image and the IHP SG13G2 PDK keep their own licenses.
