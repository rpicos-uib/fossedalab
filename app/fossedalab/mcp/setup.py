"""``fossedalab mcp --print-setup``: the commands that connect an assistant to this
server, for wherever it runs (a course server, a Podman install, from another
computer over ssh). Runs inside the image, like every command: what it needs from
the host comes from fossedalab-run (FOSSEDALAB_PREFIX, the host's path of the
install, and FOSSEDALAB_SETUP_ENV, the settings given in the environment).
"""

from __future__ import annotations

import json
import os
import shlex
import socket
from pathlib import Path


def _runner() -> str:
    prefix = os.environ.get("FOSSEDALAB_PREFIX") or str(Path(__file__).resolve().parents[3])
    return str(Path(prefix) / "bin" / "fossedalab-run")


def _env() -> dict[str, str]:
    out = {}
    for item in os.environ.get("FOSSEDALAB_SETUP_ENV", "").split():
        k, _, v = item.partition("=")
        if k and v:
            out[k] = v
    return out


def print_setup(ws_root: Path, flags: list[str]) -> str:
    runner, env = _runner(), _env()
    ws = str(ws_root)
    server = [runner, "fossedalab", "mcp", "-w", ws, *flags]
    q = shlex.join
    env_opts = " ".join(f"-e {shlex.quote(f'{k}={v}')}" for k, v in env.items())
    host = socket.gethostname().split(".")[0] or "HOST"
    remote = q((["env", *(f"{k}={v}" for k, v in env.items())] if env else []) + server)
    desktop = {"mcpServers": {"fossedalab": {"command": runner, "args": server[1:], **({"env": env} if env else {})}}}
    lines = [
        "# FOSSEDAlab's MCP server for the workspace " + ws + (" (" + " ".join(flags) + ")" if flags else ""),
        "",
        "# Claude Code on this computer (once; --scope user: from any folder):",
        "claude mcp add --scope user fossedalab " + (env_opts + " " if env_opts else "") + "-- " + q(server),
        "",
        f"# Claude Code on another computer, through ssh to this one ('{host}' is this computer's",
        "# name: use the one ssh knows it by; ssh must log in without asking for a password):",
        f"claude mcp add --scope user fossedalab -- ssh -T -o BatchMode=yes {shlex.quote(host)} {shlex.quote(remote)}",
        "",
        "# Claude Desktop on this computer: add to claude_desktop_config.json",
        json.dumps(desktop, indent=2),
        "",
        "# Then, in Claude Code: /mcp shows 'fossedalab' connected. To change it: claude mcp remove fossedalab "
        "--scope user, then add it again.",
    ]
    if not flags:
        lines.append("# Read and run only. To let it change setups: fossedalab mcp --allow-edit --print-setup")
    return "\n".join(lines)
