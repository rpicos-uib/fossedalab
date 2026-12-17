"""GUI tools (step 6): show the person what the assistant is talking about, in their
running Library Manager. The server never starts a GUI program itself: it asks a
Library Manager that shows this workspace (ipc.ask), and says so when there is none.

    reveal_cell      select a cell in the Library Manager and bring it to the front
    open_view        open a view in xschem, KLayout, Magic or the editor, on the person's display
    open_simenv      a testbench's Simulation Environment, on a setup and a tab
    refresh_manager  read the workspace again (after changes made outside the GUI)

They change no file, so they are offered by default.
"""

from __future__ import annotations

import os

from .. import ipc, simenv
from ..workspace import KIND_BY_NAME, Workspace
from .protocol import Tool, ToolError
from .tools_read import CELL, LIB, _cell

TABS = ["Analyses", "Design variables", "Views", "Outputs", "Corners", "Parametric sweep", "Monte Carlo", "Results"]
OPENERS = ["xschem", "klayout", "magic", "editor"]


def manager_for(ws: Workspace) -> dict:
    """The running Library Manager that shows ``ws``; ToolError, in words, if none does."""

    mine = os.path.realpath(ws.root)
    found = ipc.managers()
    for m in found:
        if os.path.realpath(m.get("workspace", "")) == mine:
            return m
    if found:
        raise ToolError("the Library Manager that is running shows another workspace "
                        f"({', '.join(m.get('workspace', '?') for m in found)}), not {ws.root}. Ask the person to "
                        "open this one in it (File > Open workspace...), or tell them where to look instead.")
    raise ToolError("no Library Manager is running for this user, so nothing can be shown on the screen. Ask the "
                    f"person to start it (the command fossedalab, or FOSSEDAlab in the menu) on {ws.root}, "
                    "or tell them where to look instead (the 'learn' line says where).")


def register(server, ctx) -> None:
    ws: Workspace = ctx.ws

    def tell(msg: dict) -> dict:
        m = manager_for(ws)
        if not ipc.send({**msg, "ws": str(ws.root)}, modes=(m["mode"],)):
            raise ToolError("the Library Manager did not answer: it may be busy or closing")
        return m

    def reveal_cell(lib: str, cell: str):
        _cell(ws, lib, cell)
        tell({"cmd": "reveal", "lib": lib, "cell": cell})
        return f"{lib}/{cell} is selected in the Library Manager, with its views on the right."

    def open_view(lib: str, cell: str, view: str, tool: str = ""):
        _cell(ws, lib, cell)
        have = [v for v in ws.views(lib, cell) if v.kind == view or v.path.name == view]
        if not have:
            kinds = sorted({v.kind for v in ws.views(lib, cell)})
            raise ToolError(f"{lib}/{cell} has no {view} view (it has: {', '.join(kinds) or 'none'})")
        if tool and tool not in OPENERS:
            raise ToolError(f"tool must be one of {', '.join(OPENERS)}")
        tell({"cmd": "open_view", "lib": lib, "cell": cell, "view": view, "tool": tool})
        v = sorted(have, key=lambda v: v.path.stem != cell)[0]
        return (f"Asked the Library Manager to open {v.path.name}"
                + (f" in {tool}" if tool else "") + " on the person's screen.")

    def open_simenv(lib: str, cell: str, setup: str = "", tab: str = ""):
        _cell(ws, lib, cell)
        if not ws.view_path(lib, cell, "schematic").is_file():
            raise ToolError(f"{lib}/{cell} has no schematic: the Simulation Environment works on a testbench")
        if setup and setup not in simenv.Setup.names(ws, lib, cell):
            raise ToolError(f"{lib}/{cell} has no setup '{setup}' (it has: "
                            + ", ".join(n or "default" for n in simenv.Setup.names(ws, lib, cell)) + ")")
        tell({"cmd": "open_simenv", "lib": lib, "cell": cell, "setup": setup, "tab": tab})
        return (f"The Simulation Environment of {lib}/{cell} is open"
                + (f", setup '{setup}'" if setup else "") + (f", tab {tab}" if tab else "") + ".")

    def refresh_manager():
        tell({"cmd": "refresh"})
        return "The Library Manager read the workspace again."

    server.add(Tool("reveal_cell",
                    "Select a cell in the person's running Library Manager and bring the window to the front, to "
                    "show them where it is. Needs a Library Manager open on this workspace.",
                    reveal_cell, {"lib": LIB, "cell": CELL}, ["lib", "cell"], read_only=True))
    server.add(Tool("open_view",
                    "Open a cell's view on the person's screen, through their Library Manager: a schematic or "
                    "symbol in xschem, a layout in KLayout (or Magic), anything else in the editor.",
                    open_view,
                    {"lib": LIB, "cell": CELL,
                     "view": {"type": "string",
                              "description": "the view's kind (" + ", ".join(sorted(KIND_BY_NAME)) + ") or file name"},
                     "tool": {"type": "string", "enum": OPENERS, "description": "default: the view's usual tool"}},
                    ["lib", "cell", "view"], read_only=True))
    server.add(Tool("open_simenv",
                    "Open a testbench's Simulation Environment on the person's screen, on a setup and a tab "
                    "(e.g. Results after a run, Corners to show the corner table), through their Library Manager. "
                    "An open one comes to the front; it reloads a setup changed by update_setup.",
                    open_simenv,
                    {"lib": LIB, "cell": {"type": "string", "description": "the testbench cell"},
                     "setup": {"type": "string", "description": "a named setup (default: the default setup)"},
                     "tab": {"type": "string", "enum": TABS}},
                    ["lib", "cell"], read_only=True))
    server.add(Tool("refresh_manager",
                    "Make the person's Library Manager read the workspace again (it also does so by itself "
                    "after every change the assistant makes).",
                    refresh_manager, {}, [], read_only=True))
