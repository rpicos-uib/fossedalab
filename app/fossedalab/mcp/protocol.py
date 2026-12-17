"""A tools-only MCP server over stdio: JSON-RPC 2.0, one message per line.

Only what a tools server needs: initialize, notifications/initialized, ping,
tools/list and tools/call. No dependency beyond the standard library (the
container has no ``mcp`` package).
"""

from __future__ import annotations

import json
import sys
import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, TextIO

# Newest first. A client asking for one of these gets it; any other gets the newest.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = \
    -32700, -32600, -32601, -32602, -32603


class ToolError(Exception):
    """A tool failed in a way the person should read (shown as isError, not a protocol error)."""


@dataclass
class Tool:
    name: str
    description: str
    func: Callable[..., Any]                 # func(**arguments) -> str | dict | list | Content list
    properties: dict[str, dict] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    read_only: bool = True
    destructive: bool = False

    def listing(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": self.properties,
                            "required": self.required, "additionalProperties": False},
            "annotations": {"readOnlyHint": self.read_only, "destructiveHint": self.destructive,
                            "openWorldHint": False},
        }


def text(s: str) -> dict:
    return {"type": "text", "text": s}


class Server:
    """``call_hook(tool, arguments, result_content, is_error) -> content`` lets the
    FOSSEDAlab layer record each call and add the notice; ``on_initialize(params)``
    returns the instructions."""

    def __init__(self, name: str, version: str,
                 on_initialize: Callable[[dict], str] | None = None,
                 call_hook: Callable[[Tool, dict, list, bool], list] | None = None):
        self.name, self.version = name, version
        self.tools: dict[str, Tool] = {}
        self.on_initialize = on_initialize
        self.call_hook = call_hook
        self._out: TextIO | None = None
        self._lock = threading.Lock()

    def add(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    # --- messages ------------------------------------------------------------------

    def send(self, msg: dict) -> None:
        assert self._out is not None
        with self._lock:
            self._out.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self._out.flush()

    def _reply(self, mid, result=None, error: tuple[int, str] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": mid}
        if error:
            msg["error"] = {"code": error[0], "message": error[1]}
        else:
            msg["result"] = result
        self.send(msg)

    def handle(self, msg: Any) -> None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            if isinstance(msg, dict) and "id" in msg:
                self._reply(msg.get("id"), error=(INVALID_REQUEST, "not a JSON-RPC 2.0 message"))
            return
        if "method" not in msg:
            return                       # a response to us: we send no requests
        method, mid, params = msg["method"], msg.get("id"), msg.get("params") or {}
        notification = "id" not in msg
        try:
            if method == "initialize":
                result = self._initialize(params)
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [t.listing() for t in self.tools.values()]}
            elif method == "tools/call":
                result = self._call(params)
            elif method.startswith("notifications/"):
                return
            else:
                if not notification:
                    self._reply(mid, error=(METHOD_NOT_FOUND, f"method not found: {method}"))
                return
        except _ParamsError as e:
            if not notification:
                self._reply(mid, error=(INVALID_PARAMS, str(e)))
            return
        except Exception as e:           # a bug in the server: say so, keep serving
            traceback.print_exc(file=sys.stderr)
            if not notification:
                self._reply(mid, error=(INTERNAL_ERROR, f"{type(e).__name__}: {e}"))
            return
        if not notification:
            self._reply(mid, result)

    def _initialize(self, params: dict) -> dict:
        asked = params.get("protocolVersion", "")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        result = {"protocolVersion": version,
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": self.name, "version": self.version}}
        if self.on_initialize:
            instructions = self.on_initialize(params)
            if instructions:
                result["instructions"] = instructions
        return result

    def _call(self, params: dict) -> dict:
        name = params.get("name")
        args = params.get("arguments") or {}
        tool = self.tools.get(name)
        if tool is None:
            raise _ParamsError(f"unknown tool: {name}")
        if not isinstance(args, dict):
            raise _ParamsError("arguments must be an object")
        problem = check_arguments(tool, args)
        if problem:
            content, is_error = [text(problem)], True
        else:
            try:
                content, is_error = to_content(tool.func(**args)), False
            except ToolError as e:
                content, is_error = [text(str(e))], True
            except Exception as e:
                traceback.print_exc(file=sys.stderr)
                content, is_error = [text(f"internal error in {name}: {type(e).__name__}: {e}")], True
        if self.call_hook:
            content = self.call_hook(tool, args, content, is_error)
        return {"content": content, "isError": is_error}

    # --- the loop --------------------------------------------------------------------

    def serve(self, inp: TextIO, out: TextIO) -> None:
        self._out = out
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.send({"jsonrpc": "2.0", "id": None,
                           "error": {"code": PARSE_ERROR, "message": "parse error"}})
                continue
            for m in msg if isinstance(msg, list) else [msg]:   # batches (2025-03-26)
                self.handle(m)


class _ParamsError(Exception):
    pass


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
          "object": dict, "array": list}


def check_arguments(tool: Tool, args: dict) -> str:
    """The schema checks a client may have skipped, in words."""

    for r in tool.required:
        if r not in args:
            return f"{tool.name}: missing argument '{r}'"
    for k, v in args.items():
        spec = tool.properties.get(k)
        if spec is None:
            return f"{tool.name}: unknown argument '{k}' (it takes {', '.join(tool.properties) or 'none'})"
        want = _TYPES.get(spec.get("type", ""))
        if want and (not isinstance(v, want) or (spec.get("type") in ("integer", "number")
                                                  and isinstance(v, bool))):
            return f"{tool.name}: '{k}' must be a {spec['type']}"
        if "enum" in spec and v not in spec["enum"]:
            return f"{tool.name}: '{k}' must be one of {', '.join(map(str, spec['enum']))}"
    return ""


def to_content(result: Any) -> list:
    if isinstance(result, str):
        return [text(result)]
    if isinstance(result, list) and result and all(isinstance(c, dict) and "type" in c for c in result):
        return result
    return [text(json.dumps(result, indent=1, ensure_ascii=False, default=str))]
