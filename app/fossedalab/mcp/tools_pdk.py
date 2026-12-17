"""Describing a new PDK (Tools > Add a PDK... in the Library Manager), for the assistant.

    detect_pdk   read only, always offered: what pdk-detect finds in a folder,
                 the description it would write, and what to check
    add_pdk      only with --allow-edit --allow-pdk, never for students: saves the
                 description for this user (~/.config/fossedalab/pdks/<name>.toml)
    test_pdk     the self-test of a PDK, as a background job (a run: always offered)

Cautions, all enforced here:
- add_pdk writes one file, outside the workspace, for this user only. It never
  writes to /etc (for everybody, the administrator copies the file) and never
  replaces a description FOSSEDAlab already has (shipped, the administrator's, or
  the user's own).
- It never changes a workspace's PDK: a workspace has one PDK; a new one gets a
  new workspace (File > New workspace...), made by the person.
- Students cannot add PDKs: in a course the teacher chooses the PDK.
- The description is checked (it parses, names the folder, and that folder is a
  PDK) before it is saved; undo_last removes it again.
- What is found can be wrong: the answer says so, and test_pdk says what works.
"""

from __future__ import annotations

import json
import sys
import tempfile
import tomllib
from pathlib import Path

from .. import flows, pdkdetect, pdks
from .protocol import Tool, ToolError
from .tools_jobs import WAIT

NAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")


def user_dir() -> Path:
    return pdks.search_dirs()[0]           # ~/.config/fossedalab/pdks


def _name(name: str) -> str:
    name = (name or "").strip()
    if not name or not set(name) <= NAME_CHARS or name.startswith("."):
        raise ToolError("the PDK's name may hold letters, digits, - _ and . only (e.g. my-pdk-1v8)")
    if name in pdks.names():
        try:
            src = pdks.get(name).source
        except (KeyError, ValueError):
            src = None
        raise ToolError(f"FOSSEDAlab already knows a PDK called {name}" + (f" ({src})" if src else "")
                        + ": choose another name. An existing description is never replaced from here.")
    return name


def _folder(folder: str) -> Path:
    p = Path(folder).expanduser()
    if not p.is_dir():
        raise ToolError(f"{folder}: no such folder")
    if not (p / "libs.tech").is_dir():
        raise ToolError(f"{folder} is not a PDK in the open_pdks layout (it has no libs.tech folder)")
    known = {}
    for n in pdks.names():
        try:
            known[pdks.get(n).root.resolve()] = n
        except (KeyError, ValueError):
            pass
    if p.resolve() in known:
        raise ToolError(f"{folder} is already described as the PDK {known[p.resolve()]}: "
                        "a workspace for it is made with File > New workspace... (choose that PDK)")
    return p


def _found(f: pdkdetect.Found) -> dict:
    d = f.data
    xs, ng, kl = d.get("xschem", {}), d.get("ngspice", {}), d.get("klayout", {})
    fams = ng.get("family", [])
    return {
        "schematics (xschem)": xs.get("rc", "") or "not found",
        "device libraries": [lib["name"] for lib in xs.get("library", [])],
        "models and corners": {fm["name"]: fm.get("sections", []) for fm in fams},
        "monte_carlo": fams[0].get("montecarlo", {}) if fams else {},
        "layout (KLayout tech)": kl.get("tech", "") or "not found",
        "drc": bool(kl.get("drc")), "lvs": bool(kl.get("lvs")),
        "pex": "from LVS (no parasitics)" if d.get("pex", {}).get("from") == "lvs"
               else (d.get("magic", {}).get("rc", "") or "not found"),
        "selftest cell": d.get("selftest", {}).get("layout_cell", ""),
        "vdd": d.get("vdd"),
    }


def register(server, ctx, allow: bool, record_change=None) -> None:
    """``record_change``: tools_edit's do() (undo copy, record, refresh); given when allow."""

    jobs = ctx.jobs

    def detect_pdk(folder: str, name: str = "", title: str = ""):
        p = _folder(folder)
        nm = _name(name or p.name)
        try:
            f = pdkdetect.detect(p, name=nm)
        except (OSError, ValueError) as e:
            raise ToolError(f"detect_pdk: {e}")
        f.data["title"] = title.strip() or nm
        return {"name": nm, "found": _found(f), "check": f.notes or ["nothing in particular"],
                "description_toml": pdkdetect.to_toml(f),
                "caution": "Everything found can be wrong. Read the description with the person, then "
                           + ("add_pdk saves it (for this user) and test_pdk runs the self-test."
                              if allow else
                              "they save it in the Library Manager: Tools > Add a PDK... (this server "
                              "was not started with --allow-edit --allow-pdk)."),
                "note": "A workspace has one PDK: adding a PDK does not change this workspace."}

    server.add(Tool("detect_pdk",
                    "Look at a PDK folder FOSSEDAlab does not know (open_pdks layout: libs.tech, libs.ref) "
                    "and say what was found: schematics, models and corners, Monte Carlo, layout, DRC, LVS, "
                    "PEX, plus the description it would save and what to check. Changes nothing.",
                    detect_pdk,
                    {"folder": {"type": "string", "description": "the PDK's folder, e.g. ~/pdks/my-pdk"},
                     "name": {"type": "string", "description": "name for it (default: the folder's name)"},
                     "title": {"type": "string", "description": "a longer title"}},
                    ["folder"], read_only=True))

    def test_pdk(name: str, wait: int | None = None):
        if name not in pdks.names():
            raise ToolError(f"unknown PDK '{name}' (known: {', '.join(pdks.names())})")
        jobs.busy_error()

        def body(job):
            tmp = Path(tempfile.mkdtemp(prefix=f"fossedalab-selftest-{name}-"))
            log = job.folder / "selftest.log"
            lines: list[str] = []

            def echo(s: str) -> None:
                lines.append(s)
                job.echo(s)
            try:
                code = flows.run([sys.executable, "-m", "fossedalab", "selftest", "--pdk", name, "--dir", str(tmp)],
                                 cwd=job.folder, log=log, echo=echo)
            except flows.FlowError as e:
                raise RuntimeError(str(e))
            finally:
                import shutil
                shutil.rmtree(tmp, ignore_errors=True)
            out = {"pdk": name, "passed": code == 0,
                   "results": [ln for ln in lines if any(w in ln for w in ("PASS", "FAIL", "SKIP", "ok", "error"))][-40:],
                   "log": str(log)}
            if ctx.record:
                ctx.record.write("result", tool="test_pdk", testbench=name, status="pass" if code == 0 else "fail",
                                 summary="self-test passed" if code == 0 else "self-test failed", job=job.id)
            return [{"type": "text", "text": json.dumps(out, indent=1)}]
        return ctx.answer(jobs.start("selftest", f"self-test of PDK {name}", body), wait)

    server.add(Tool("test_pdk",
                    "Run a PDK's self-test (an inverter or one of its cells through schematic, simulation, "
                    "DRC, LVS and PEX) as a background job, in a temporary folder.",
                    test_pdk,
                    {"name": {"type": "string", "description": "the PDK's name"}, "wait": WAIT},
                    ["name"], read_only=True))

    if not allow:
        return

    def add_pdk(folder: str, name: str = "", title: str = "", description_toml: str = ""):
        if ctx.student:
            raise ToolError("students cannot add PDKs: in a course the teacher chooses the PDK")
        p = _folder(folder)
        nm = _name(name or p.name)
        if description_toml.strip():
            text = description_toml
        else:
            try:
                f = pdkdetect.detect(p, name=nm)
            except (OSError, ValueError) as e:
                raise ToolError(f"add_pdk: {e}")
            f.data["title"] = title.strip() or nm
            text = pdkdetect.to_toml(f)
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ToolError(f"add_pdk: the description is not valid TOML: {e}")
        if data.get("name") != nm:
            raise ToolError(f"add_pdk: the description's name must be {nm} (the file is called so)")
        try:
            pk = pdks.Pdk(data)
        except (KeyError, TypeError, ValueError) as e:
            raise ToolError(f"add_pdk: the description is not valid: {e}")
        if not pk.root.is_dir() or pk.root.resolve() != p.resolve():
            raise ToolError(f"add_pdk: the description's root ({pk.root}) must be the folder {p}")
        path = user_dir() / f"{nm}.toml"
        if path.exists():
            raise ToolError(f"{path} exists already: it is never replaced from here")

        def body():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text.rstrip() + "\n")
            pdks.get.cache_clear()
            if nm not in pdks.names():
                raise ValueError("saved, but FOSSEDAlab does not see it")
            return {"saved": str(path), "pdk": nm,
                    "for everybody": "the administrator runs: sudo mkdir -p /etc/fossedalab/pdks && "
                                     f"sudo cp {path} /etc/fossedalab/pdks/",
                    "next": f"test_pdk name={nm} runs the self-test (it says what works). To design with it, "
                            "the person makes a new workspace: File > New workspace... (choose this PDK)."}
        return record_change("add_pdk", f"new PDK description {nm}", [path], body)

    server.add(Tool("add_pdk",
                    "Save a PDK description for this user only (~/.config/fossedalab/pdks/<name>.toml), like "
                    "Tools > Add a PDK... Run detect_pdk first and go through what it found with the person. "
                    "It never replaces a known PDK, never writes for everybody, and never changes this "
                    "workspace's PDK. undo_last removes it.",
                    add_pdk,
                    {"folder": {"type": "string", "description": "the PDK's folder"},
                     "name": {"type": "string", "description": "name for it (default: the folder's name)"},
                     "title": {"type": "string"},
                     "description_toml": {"type": "string",
                                          "description": "the description, if the person edited the one "
                                                         "detect_pdk proposed (default: that one)"}},
                    ["folder"]))
