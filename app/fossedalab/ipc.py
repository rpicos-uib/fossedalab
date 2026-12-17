"""Tiny local messaging so xschem/KLayout menus can talk to a running manager.

The manager listens on /tmp/fossedalab-<uid>-<mode>.sock; ``fossedalab reveal``
sends {"cmd": "reveal", "lib": ..., "cell": ...}. If nobody listens the
caller starts a new manager instead.

``ask`` also reads the manager's answer: the workspace it shows (the MCP
server's GUI tools act only through a manager that shows their workspace).
A message with "ws" is ignored by a manager showing another workspace.
FOSSEDALAB_IPC_DIR moves the sockets (tests: never a real manager).
"""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path
from typing import Callable


MODES = ("main", "supervisor")


def sock_path(mode: str = "main") -> Path:
    return Path(os.environ.get("FOSSEDALAB_IPC_DIR") or "/tmp") / f"fossedalab-{os.getuid()}-{mode}.sock"


def ask(msg: dict, mode: str, timeout: float = 2.0) -> dict | None:
    """Send one message to the manager of ``mode`` and return its answer
    ({"workspace": ..., "mode": ...}), or None if none listens."""

    p = sock_path(mode)
    if not p.exists():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(p))
            s.sendall((json.dumps(msg) + "\n").encode())
            s.shutdown(socket.SHUT_WR)
            buf = b""
            while chunk := s.recv(65536):
                buf += chunk
    except OSError:
        return None
    try:
        return json.loads(buf.decode(errors="replace").splitlines()[0]) if buf.strip() else {}
    except (ValueError, IndexError):
        return {}


def managers() -> list[dict]:
    """The running managers and the workspace each one shows."""

    out = []
    for mode in MODES:
        r = ask({"cmd": "hello"}, mode)
        if r is not None:
            out.append({"mode": mode, **r})
    return out


def send(msg: dict, modes: tuple[str, ...] = MODES) -> bool:
    data = (json.dumps(msg) + "\n").encode()
    for mode in modes:
        p = sock_path(mode)
        if not p.exists():
            continue
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(str(p))
                s.sendall(data)
            return True
        except OSError:
            continue
    return False


class Server:
    def __init__(self, handler: Callable[[dict], None], mode: str = "main",
                 info: Callable[[], dict] | None = None):
        self.handler = handler
        self.mode = mode
        self.info = info                # the answer to every message (what this manager shows)
        self.path = sock_path(mode)
        self.sock: socket.socket | None = None

    def start(self) -> bool:
        if self.path.exists():
            if send({"cmd": "ping"}, modes=(self.mode,)):
                return False            # another manager already listens
            self.path.unlink(missing_ok=True)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.sock.listen(8)
        threading.Thread(target=self._loop, daemon=True).start()
        return True

    def _loop(self) -> None:
        assert self.sock is not None
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                try:
                    conn.settimeout(2)
                    while chunk := conn.recv(65536):
                        buf += chunk
                    if self.info:               # a plain send() has closed already: no harm
                        conn.sendall((json.dumps({"mode": self.mode, **self.info()}) + "\n").encode())
                except OSError:
                    pass
            for line in buf.decode(errors="replace").splitlines():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("cmd") not in ("ping", "hello"):
                    self.handler(msg)

    def stop(self) -> None:
        if self.sock:
            self.sock.close()
        self.path.unlink(missing_ok=True)
