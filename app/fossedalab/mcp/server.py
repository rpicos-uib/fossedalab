"""``fossedalab mcp``: FOSSEDAlab as an MCP server for AI assistants.

Every tool call is recorded (record.py), the first result of a session
carries the notice, the assistant gets the teaching rule (teaching.py), and a
course can turn the server off for an exam (``assistant off``).
"""

from __future__ import annotations

import io
import os
import sys
from dataclasses import dataclass, field

from .. import __version__
from ..workspace import Workspace
from . import record, teaching, tools_edit, tools_gui, tools_jobs, tools_pdk, tools_read, tools_run
from .jobs import Jobs
from .protocol import Server, Tool, ToolError, text


@dataclass
class Context:
    ws: Workspace
    flags: dict = field(default_factory=dict)
    student: bool = False
    notice: str = ""
    blocked: str = ""           # why every tool refuses ('' = it works)
    record: record.Record | None = None
    told: bool = False          # the notice went out in a tool result
    jobs: Jobs | None = None    # background runs (one at a time)
    client: dict = field(default_factory=dict)   # the client's name and version (initialize)
    answer: object = None       # tools_jobs: a job's result if it ends within 'wait', else its status


def build(ws: Workspace, allow_edit: bool = False, allow_destructive: bool = False,
          allow_pdk: bool = False) -> tuple[Server, Context]:
    ctx = Context(ws, {"allow_edit": allow_edit, "allow_destructive": allow_destructive and allow_edit,
                       "allow_pdk": allow_pdk and allow_edit})
    ctx.student = record.is_student()
    ctx.notice = record.notice(ctx.student)
    off = record.assistant_off()
    if off:
        ctx.blocked = (f"The AI assistant is turned off for course {off['id']} ({off['title']}) by your teacher. "
                       "FOSSEDAlab's tools are not available to it now.")
    elif not ws.exists():
        ctx.blocked = (f"{ws.root} is not a FOSSEDAlab workspace. Start the server with -w <workspace>, "
                       "or create one with: fossedalab -w <dir> init")
    else:
        ctx.record = record.Record(ws.root)
        why = ctx.record.writable()
        if why:
            ctx.blocked = f"FOSSEDAlab keeps a record of the assistant's work and {why}, so its tools are off."
            ctx.record = None

    def on_initialize(params: dict) -> str:
        client = params.get("clientInfo") or {}
        ctx.client = client
        if ctx.record:
            ctx.record.start(client, ctx.flags)
        elif ctx.blocked and ws.exists():
            try:                      # an exam-time attempt is worth a line in the record
                r = record.Record(ws.root)
                if not r.writable():
                    r.start(client, ctx.flags, blocked=ctx.blocked)
            except OSError:
                pass
        if ctx.blocked:
            return ctx.blocked
        return teaching.instructions(ctx.student, ctx.flags["allow_edit"])

    def call_hook(tool: Tool, args: dict, content: list, is_error: bool) -> list:
        if ctx.record:
            first = next((c.get("text", "") for c in content if c.get("type") == "text"), "")
            ctx.record.write("tool", tool=tool.name, args=args, ok=not is_error,
                             **({"error": first[:300]} if is_error else {}))
        if not is_error and tool.name in teaching.LEARN:
            hint = teaching.learn(tool.name, ws.pdk_name if ws.exists() else "")
            if hint:
                content = content + [text("learn: " + " | ".join(f"{k}: {v}" for k, v in hint.items() if v))]
        if not ctx.told:
            ctx.told = True
            content = [text(ctx.notice)] + content
        return content

    server = Server("fossedalab", __version__, on_initialize, call_hook)

    if ctx.blocked:
        def refuse(**_):
            raise ToolError(ctx.blocked)
        server.add(Tool("workspace_info", "FOSSEDAlab's tools are not available now: call this to see why.", refuse))
        return server, ctx

    def add_note(note: str) -> str:
        if not note.strip():
            raise ToolError("add_note: the note is empty")
        assert ctx.record is not None
        ctx.record.write("note", text=note.strip())
        return "noted in the record"

    tools_read.register(server, ctx)
    tools_run.register(server, ctx)
    ctx.jobs = ctx.jobs or Jobs(ws.setup_dir / "jobs")
    tools_jobs.register(server, ctx)
    do = None
    if ctx.flags["allow_edit"]:
        do = tools_edit.register(server, ctx, destructive=ctx.flags["allow_destructive"])
    tools_pdk.register(server, ctx, allow=ctx.flags["allow_pdk"], record_change=do)
    tools_gui.register(server, ctx)
    server.add(Tool("add_note",
                    "Write one sentence into FOSSEDAlab's record of this session: what the person asked you to do. "
                    "Call it for each new request. The record is part of the workspace (students: their teacher "
                    "reads it).",
                    lambda text: add_note(text),        # the argument is called "text"
                    {"text": {"type": "string", "description": "what the person asked, in one sentence"}},
                    ["text"], read_only=False))
    return server, ctx


def main(ws: Workspace, allow_edit: bool = False, allow_destructive: bool = False, allow_pdk: bool = False) -> int:
    # stdout carries JSON-RPC only: keep the real one, and send everything else
    # (print, child processes) to stderr.
    out = io.TextIOWrapper(os.fdopen(os.dup(1), "wb"), encoding="utf-8", line_buffering=False)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    inp = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    server, ctx = build(ws, allow_edit, allow_destructive, allow_pdk)
    print(f"fossedalab mcp: workspace {ws.root}" + (f" -- {ctx.blocked}" if ctx.blocked else ""), file=sys.stderr)
    try:
        server.serve(inp, out)
    finally:
        if ctx.jobs:
            ctx.jobs.shutdown()          # the client went away: stop what runs
    return 0
