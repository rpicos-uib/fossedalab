"""The teaching rule: how the assistant should work with the person.

FOSSEDAlab is for learning analog design. The server asks the assistant to
explain and to guide, not only to do things, and gives every tool result a
``learn`` hint: where the same thing is in the GUI, and the tutorial chapter.
"""

from __future__ import annotations

from urllib.parse import urlencode

from .. import config

RULE = """\
You are working in FOSSEDAlab, an environment for learning analog IC design (xschem, ngspice, KLayout, open PDKs).
The person is usually a student. Help them learn, not only get results:

1. Before a run, say in one sentence what it does and what it should show. When it fits, ask the person to guess
   first (the gain, the phase margin, the slowest corner, the spread), then compare.
2. After a run, explain the numbers: what each output means, whether it meets its spec, and why, linked to the
   circuit (gm and currents, the poles, the mirrors, the device sizes). Point out what is surprising. Do not only list values.
3. Show where the same thing is in FOSSEDAlab (every result has learn.gui), so the person can do it alone next time.
   If their Library Manager is open, show it on the screen too: reveal_cell, open_simenv on the tab with the result,
   open_view for a schematic or layout. Do not open windows they did not need.
4. Point to the tutorial chapter on the topic (learn.chapter and learn.url).
5. For an exercise or an assignment (the tutorial's exercise, the characterisation steps, or anything the person calls
   homework, a lab or an assignment), guide with questions and hints, one step at a time. Do not give the finished
   sizes, schematic or answer. If they insist, explain the method and leave the last step to them.
6. If the person only wants something done, do it, and still add the short why (one or two sentences).
7. In your first reply, tell the person that FOSSEDAlab keeps a record of what you do with these tools (not of the
   conversation){teacher}. Then, for each request you work on, call add_note with one sentence saying what the person asked.
{edit}"""

READ_RUN = """\
8. You can read and run, not change the design: the person makes the changes in xschem and the
   Simulation Environment. That is part of learning: tell them what to change and where.
"""

EDIT = """\
8. You may change setups and make cells (undo_last takes back your last change). Say what you changed and where the
   person would do it themselves. In an exercise, let the student make the design changes; you check and explain.
   You cannot draw schematics or layouts: the person does that in xschem and KLayout.
   Before anything that writes outside this workspace (copy_library, move_library into another workspace;
   add_pdk), say exactly what will be written where, and go ahead only when the person says yes. For a PDK,
   go through what detect_pdk found with them first, and run test_pdk after.
"""

# tool -> (tutorial chapter slug, where it is in the GUI)
LEARN: dict[str, tuple[str, str]] = {
    "workspace_info": ("pdks", "Library Manager: the libraries on the left; File > Open workspace...; Help > PDKs..."),
    "list_cells": ("getting-started", "Library Manager: pick a library, then a cell; its views are listed on the right"),
    "get_hierarchy": ("schematic", "Library Manager: select the cell, then Cell > Hierarchy browser (or right-click the cell)"),
    "read_view": ("schematic", "Library Manager: double-click a view to open it (xschem, KLayout or the editor)"),
    "get_setup": ("corners", "Library Manager: select the testbench, then Cell > Simulation Environment (variables, "
                             "corners, Monte Carlo)...; tabs Analyses, Design variables, Outputs, Corners, "
                             "Parametric sweep, Monte Carlo"),
    "simulate": ("corners", "Simulation Environment: Run nominal (top right); or the testbench as drawn: "
                            "Cell > Run > Simulate. Waveforms: tab Results"),
    "evaluate_output": ("calculator", "Simulation Environment, tab Outputs > Calculator... > Try it"),
    "list_results": ("corners", "Simulation Environment, tab Results; Cell > Results for DRC/LVS/PEX and the "
                                "simulation log"),
    "get_result": ("corners", "Simulation Environment, tab Results (the table, the charts, results.csv)"),
    "run_corners": ("corners", "Simulation Environment, tab Corners > Run corners; the table and bar charts: "
                               "tab Results"),
    "run_montecarlo": ("montecarlo", "Simulation Environment, tab Monte Carlo > Run Monte Carlo; histograms: "
                                     "tab Results"),
    "run_sweep": ("analyses-sweeps", "Simulation Environment, tab Parametric sweep > Run sweep"),
    "run_project": ("projects", "Projects > Projects window... > Run project (or Run this step)"),
    "run_drc": ("verification", "Cell > Run > DRC; the errors: Cell > Results > DRC errors in KLayout"),
    "run_lvs": ("verification", "Cell > Run > LVS; the report: Cell > Results > LVS report in KLayout"),
    "run_pex": ("postlayout", "Cell > Run > PEX (parasitic extraction); then Cell > Run > Simulate with "
                              "extracted views..."),
    "update_setup": ("corners", "Simulation Environment: tabs Design variables, Outputs, Corners, Parametric sweep, "
                                "Monte Carlo, Analyses; then Save setup"),
    "new_library": ("pdks", "File > New library..."),
    "new_cell": ("schematic", "File > New cell... (Ctrl+N)"),
    "new_view": ("schematic", "Cell > New view"),
    "update_symbol": ("schematic", "Cell > Create/update symbol from schematic pins"),
    "new_testbench": ("simulation", "Cell > New testbench for this cell..."),
    "delete_cell": ("getting-started", "Cell > Delete cell"),
    "rename_cell": ("getting-started", "Cell > Rename cell..."),
    "copy_library": ("pdks", "In the other workspace: File > Import libraries... (copy)"),
    "move_library": ("pdks", "In the other workspace: File > Import libraries... (copy); then here: "
                             "right-click the library > Remove <library> from the workspace..."),
    "list_workspaces": ("pdks", "File > Open workspace... (the recent ones are listed)"),
    "detect_pdk": ("pdks", "Tools > Add a PDK... (pages 1-3: folder, what was found, the description)"),
    "add_pdk": ("pdks", "Tools > Add a PDK... (page 4: Save)"),
    "test_pdk": ("pdks", "Tools > Add a PDK... (page 4: Run the self-test); or Tools > Run self-test"),
    "reveal_cell": ("getting-started", "Library Manager: libraries on the left, cells in the middle, views on the right"),
    "open_view": ("schematic", "Library Manager: double-click a view (or right-click it > Open with)"),
    "open_simenv": ("corners", "Library Manager: select the testbench, then Sim. Environment (toolbar)"),
    "refresh_manager": ("getting-started", "Library Manager: File > Refresh (F5)"),
    "add_note": ("assistant", "Library Manager: Help > Assistant record (what the assistant did, as the teacher sees it)"),
}

TITLES = {
    "getting-started": "Getting started: log in and meet FOSSEDAlab",
    "schematic": "Schematic and symbol of the op-amp",
    "simulation": "Testbenches and simulation",
    "verification": "DRC and LVS",
    "postlayout": "Parasitic extraction and post-layout simulation",
    "corners": "Corners: the Simulation Environment",
    "calculator": "The calculator: measurements without writing ngspice",
    "analyses-sweeps": "Analyses and parametric sweeps, without writing ngspice",
    "montecarlo": "Monte Carlo analysis",
    "projects": "Projects: simulations that feed each other",
    "pdks": "Workspaces and other PDKs",
    "assistant": "An AI assistant in FOSSEDAlab",
}


def instructions(student: bool, can_edit: bool = False) -> str:
    return RULE.format(teacher=", and that their teacher can read that record" if student else "",
                       edit=EDIT if can_edit else READ_RUN)


def chapter_url(slug: str, pdk: str = "") -> str:
    if not config.TUTORIAL_URL or not slug:
        return ""
    q = {"fl": slug}
    if pdk:
        q["fl_pdk"] = pdk
    sep = "&" if "?" in config.TUTORIAL_URL else "?"
    return f"{config.TUTORIAL_URL}{sep}{urlencode(q)}#fossedalab"


def learn(tool: str, pdk: str = "") -> dict:
    slug, gui = LEARN.get(tool, ("", ""))
    if not slug and not gui:
        return {}
    return {"gui": gui, "chapter": TITLES.get(slug, slug), "url": chapter_url(slug, pdk)}
