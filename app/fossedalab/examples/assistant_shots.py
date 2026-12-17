"""The tutorial chapter on the AI assistant (15-assistant.html): a real session with
FOSSEDAlab's MCP server, its numbers, and its pictures.

The server is started as an assistant starts it (``fossedalab mcp`` over stdio)
and asked what the chapter's example asks: the op-amp's corners, to explain the
spread of the phase margin. The pictures:

  assistant_session.png   what the assistant sent and what it got back (the
                          person's request, the tool calls and their answers),
                          drawn as a terminal; nothing in it is made up but
                          the request's wording
  assistant_record.png    Help > Assistant record, with the record that session left
  assistant_roster.png    the supervisor's roster with made-up students: one has
                          that record, one a record cut short, one none

Run by ``fossedalab shots`` (examples/shots.py, at the end), or on its own on a
display (a fresh workspace with the op-amp example, no layout):

    python3 -m fossedalab.examples.assistant_shots WORKDIR IMGDIR
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from fossedalab.workspace import Workspace

REQUEST = "Run the corners of my op-amp and explain why the phase margin changes from corner to corner."
NOTE = "Run the corners of opamp_tut/tb_opamp_ac and explain the spread of the phase margin."
CLIENT = {"name": "claude-code", "version": "2.1"}


def _msg(i, method, **params):
    m = {"jsonrpc": "2.0", "method": method, "params": params}
    if i is not None:
        m["id"] = i
    return m


def _call(i, tool, **args):
    return _msg(i, "tools/call", name=tool, arguments=args)


def session(ws_root: Path, messages: list, flags=()) -> dict:
    """One server session: the replies by id. Never reaches a real Library Manager."""

    ipc = tempfile.mkdtemp(prefix="fl-ipc-")
    env = dict(os.environ, FOSSEDALAB_IPC_DIR=ipc)
    for v in ("FOSSEDALAB_COURSES", "FOSSEDALAB_WORKSPACE"):
        env.pop(v, None)
    msgs = [_msg(1, "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo=CLIENT),
            _msg(None, "notifications/initialized"), *messages]
    try:
        r = subprocess.run([sys.executable, "-m", "fossedalab", "-w", str(ws_root), "mcp", *flags],
                           input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True,
                           text=True, env=env, timeout=1800)
    finally:
        shutil.rmtree(ipc, ignore_errors=True)
    out = {}
    for ln in r.stdout.splitlines():
        if ln.strip():
            d = json.loads(ln)
            out[d.get("id")] = d
    return out


def _texts(reply) -> list[str]:
    return [c["text"] for c in reply["result"]["content"] if c.get("type") == "text"]


def _json_parts(reply) -> list[dict]:
    parts = []
    for t in _texts(reply):
        try:
            parts.append(json.loads(t))
        except ValueError:
            pass
    return parts


def run_session(ws: Workspace, lib: str = "opamp_tut") -> dict:
    """The chapter's example, as an assistant does it; what it got back."""

    tb = "tb_opamp_ac"
    rep = session(ws.root, [_msg(2, "tools/list"), _call(3, "add_note", text=NOTE),
                            _call(4, "run_corners", lib=lib, cell=tb, wait=900)])
    other = Workspace(Path(tempfile.mkdtemp(prefix="fl-tools-")) / "fossedalab")    # not in the record
    other.init(ws.pdk_name)
    edit = session(other.root, [_msg(2, "tools/list")], flags=("--allow-edit",))
    shutil.rmtree(other.root.parent, ignore_errors=True)
    status, result = _json_parts(rep[4])[:2]
    learn = next((t[len("learn: "):] for t in _texts(rep[4]) if t.startswith("learn: ")), "")
    return {
        "tools_default": len(rep[2]["result"]["tools"]),
        "tools_edit": len(edit[2]["result"]["tools"]),
        "note_answer": _texts(rep[3]),
        "status": status, "result": result, "learn": learn,
        "testbench": f"{lib}/{tb}",
    }


def summary(d: dict) -> dict:
    """The numbers the chapter quotes."""

    rows = d["result"]["rows"]
    lo = min(rows, key=lambda r: r["pm"])
    hi = max(rows, key=lambda r: r["pm"])
    tt = next(r for r in rows if r["run"] == "tt_27C")
    return {"pm_min": lo["pm"], "pm_min_corner": lo["run"], "ugf_at_pm_min": lo["ugf"],
            "pm_max": hi["pm"], "pm_max_corner": hi["run"], "ugf_at_pm_max": hi["ugf"],
            "pm_tt": tt["pm"], "ugf_tt": tt["ugf"], "yield": d["result"]["yield"],
            "runs": d["result"]["runs"], "tools_default": d["tools_default"], "tools_edit": d["tools_edit"],
            "fails_ugf": sum("ugf" in r.get("fails", []) for r in rows)}


# --- the session as a terminal -------------------------------------------------------------

BG, FG, DIM, YOU, TOOL, OK, BAD = "#1e2229", "#d6dbe2", "#8c95a3", "#f0c674", "#81a2be", "#8fbf7f", "#e07a6f"


def _font(size: int, bold: bool = False):
    for f in ("DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf",):
        for d in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu"):
            if Path(d, f).is_file():
                return ImageFont.truetype(str(Path(d, f)), size)
    return ImageFont.load_default()


def session_lines(d: dict) -> list[tuple[str, str]]:
    """(colour, text) lines: what was asked, the calls, the answers (shortened)."""

    s, r = d["status"], d["result"]
    L = [(YOU, "> " + REQUEST), ("", ""),
         (TOOL, f'add_note  text="{NOTE}"')]
    L += [(DIM, "  -> " + t) for t in d["note_answer"]]
    L += [("", ""), (TOOL, f"run_corners  lib={d['testbench'].split('/')[0]}  cell={d['testbench'].split('/')[1]}"),
          (DIM, f"  -> job {s['state']}: {s['what']}, {s['progress']} runs in {s['elapsed_s']} s,"
                f" yield {r['yield'] * 100:.0f}%"),
          (DIM, f"     {'corner':<10}{'A0 (dB)':>9}{'UGF (MHz)':>11}{'PM (deg)':>10}   specs")]
    for row in r["rows"]:
        fails = row.get("fails", [])
        L.append((BAD if fails else OK,
                  f"     {row['run']:<10}{row['a0']:>9.2f}{row['ugf']:>11.2f}{row['pm']:>10.2f}   "
                  + ("fails " + ", ".join(fails) if fails else "met")))
    if d["learn"]:
        L.append((DIM, "  -> learn: " + d["learn"]))
    return L


def draw_session(d: dict, path: Path, width: int = 1180) -> None:
    import textwrap
    f, fb = _font(15), _font(15, bold=True)
    cw = f.getbbox("M")[2]
    cols = (width - 40) // cw
    lines: list[tuple[str, str]] = []
    for colour, text in session_lines(d):
        wrapped = textwrap.wrap(text, cols, subsequent_indent="     ") or [""]
        lines += [(colour, w) for w in wrapped]
    lh = 21
    im = Image.new("RGB", (width, 46 + lh * len(lines) + 20), BG)
    dr = ImageDraw.Draw(im)
    dr.rectangle((0, 0, width, 30), fill="#2b3038")
    for i, c in enumerate(("#e06c60", "#e5c07b", "#98c379")):
        dr.ellipse((14 + 22 * i, 9, 26 + 22 * i, 21), fill=c)
    dr.text((width // 2, 15), "AI assistant with FOSSEDAlab's MCP server", font=f, fill=DIM, anchor="mm")
    y = 44
    for colour, text in lines:
        dr.text((20, y), text, font=fb if colour in (YOU, TOOL) else f, fill=colour or FG)
        y += lh
    im.save(path, optimize=True)


# --- the record, and the supervisor's roster -----------------------------------------------

STUDENTS = ("ann", "bob", "eve")             # made-up students


def roster(root, ws: Workspace, work: Path):
    """The supervisor's roster with made-up students: ann has the session's record,
    bob the same record cut short after the supervisor saw it, eve none."""

    from fossedalab.gui.supervisor import RosterWindow
    from fossedalab.mcp import record
    homes = work / "homes"
    shutil.rmtree(homes, ignore_errors=True)
    for u in STUDENTS:
        w = homes / u / "fossedalab"
        (w / "libs" / "work").mkdir(parents=True)
        (w / "fossedalab.lib").write_text("DEFINE work libs/work\n")
    for u in ("ann", "bob"):
        dst = record.log_path(homes / u / "fossedalab")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(record.log_path(ws.root), dst)
    teacher = Workspace(work / "teacher" / "fossedalab")
    shutil.rmtree(teacher.root / ".fossedalab" / "supervisor", ignore_errors=True)   # a first look
    if not (teacher.root / "fossedalab.lib").exists():
        teacher.init()
    ros = RosterWindow(root, teacher, on_open=lambda u: None)
    ros.geometry("1320x600+0+0")

    def cut_bob():
        b = record.log_path(homes / "bob" / "fossedalab")
        data = b.read_bytes()
        b.write_bytes(data[: data.rindex(b"\n", 0, len(data) - 1) + 1])   # its last line gone
        ros.refresh()

    return ros, cut_bob


def take(ws: Workspace, work: Path, img: Path, root, grab_tk, pump) -> dict:
    """Everything: the session, its numbers (returned, for results.json) and the pictures."""

    from fossedalab.gui import assistant_record
    d = run_session(ws)
    draw_session(d, img / "assistant_session.png")
    print("  shot assistant_session", flush=True)
    w = assistant_record.open_window(root, ws.root, student=True)
    w.geometry("1000x560+0+0")
    pump(root, 1.0)
    grab_tk(w, "assistant_record", root)
    w.destroy()
    old = os.environ.get("FOSSEDALAB_ROSTER")
    os.environ["FOSSEDALAB_ROSTER"] = ";".join(f"{u}:{work / 'homes' / u}" for u in STUDENTS)
    try:
        ros, cut_bob = roster(root, ws, work)
        pump(root, 2.5)                 # the supervisor's first look: both records seen
        cut_bob()
        pump(root, 2.5)
        ros.tree.selection_set("ann")
        pump(root, 0.6)
        ros.tabs.select(ros.record)
        pump(root, 0.8)
        grab_tk(ros, "assistant_roster", root)
        ros.destroy()
    finally:
        if old is None:
            os.environ.pop("FOSSEDALAB_ROSTER", None)
        else:
            os.environ["FOSSEDALAB_ROSTER"] = old
    return {**summary(d), "rows": {r["run"]: {k: r[k] for k in ("a0", "ugf", "pm")} for r in d["result"]["rows"]}}


if __name__ == "__main__":                  # on its own: python3 -m fossedalab.examples.assistant_shots WORK IMG
    import time
    from fossedalab.examples import opamp
    from fossedalab.gui import style
    work, img = Path(sys.argv[1]), Path(sys.argv[2])
    img.mkdir(parents=True, exist_ok=True)
    ws = Workspace(work / "fossedalab")
    if not (ws.root / "fossedalab.lib").exists():
        ws.init("ihp-sg13g2")
        opamp.build(ws, "opamp_tut", with_layout=False)
    root = tk.Tk()
    style.apply(root)
    root.withdraw()

    def pump(r, seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            r.update()
            time.sleep(0.02)

    def grab_tk(win, name, r):
        import struct
        win.lift()
        pump(r, 0.8)
        raw = subprocess.run("xwd -root -silent", shell=True, capture_output=True).stdout
        h = struct.unpack(">25I", raw[:100])
        off = h[0] + h[19] * 12
        im = Image.frombuffer("RGB", (h[4], h[5]), raw[off:off + h[12] * h[5]], "raw", "BGRX", h[12], 1)
        x, y = win.winfo_rootx(), win.winfo_rooty()
        im.crop((x, y, x + win.winfo_width(), y + win.winfo_height())).save(img / f"{name}.png", optimize=True)
        print("  shot", name, flush=True)

    nums = take(ws, work, img, root, grab_tk, pump)
    (work / "assistant.json").write_text(json.dumps(nums, indent=1))
    print(json.dumps({k: v for k, v in nums.items() if k != "rows"}, indent=1))
