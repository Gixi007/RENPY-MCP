"""TCP client for the in-game bridge (renpy_mcp_bridge.rpy)."""

from __future__ import annotations

import itertools
import json
import socket
import threading
import time
from typing import Any


class BridgeError(RuntimeError):
    """The bridge answered with an error, or could not be reached."""


class BridgeClient:
    def __init__(self, port: int, token: str, host: str = "127.0.0.1") -> None:
        self.host = host
        self.port = port
        self.token = token
        self._sock: socket.socket | None = None
        self._file = None
        self._lock = threading.Lock()
        self._ids = itertools.count(1)

    # -- connection -------------------------------------------------------

    def _connect(self, timeout: float) -> None:
        self.close()
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock = sock
        self._file = sock.makefile("rwb")

    def close(self) -> None:
        for obj in (self._file, self._sock):
            try:
                if obj is not None:
                    obj.close()
            except OSError:
                pass
        self._sock = None
        self._file = None

    # -- requests ---------------------------------------------------------

    def call(self, cmd: str, timeout: float = 15.0, **args: Any) -> dict:
        """Send one command and return its result dict (raises BridgeError)."""
        args.setdefault("timeout", timeout)
        msg = {"id": next(self._ids), "token": self.token, "cmd": cmd, "args": args}
        data = (json.dumps(msg) + "\n").encode("utf-8")
        # The bridge may wait up to `timeout` twice (command + settle).
        sock_timeout = timeout * 2 + 5
        with self._lock:
            last_exc: Exception | None = None
            for attempt in range(2):
                try:
                    if self._sock is None:
                        self._connect(timeout=5)
                    assert self._sock is not None and self._file is not None
                    self._sock.settimeout(sock_timeout)
                    self._file.write(data)
                    self._file.flush()
                    line = self._file.readline()
                    if not line:
                        raise ConnectionError("bridge closed the connection")
                    reply = json.loads(line.decode("utf-8"))
                    break
                except (OSError, ConnectionError, ValueError) as exc:
                    last_exc = exc
                    self.close()
                    # Only retry if the request could not have been delivered.
                    if attempt == 0 and isinstance(exc, (ConnectionRefusedError, BrokenPipeError, ConnectionResetError)):
                        continue
                    raise BridgeError(f"cannot talk to the game bridge: {exc}") from exc
            else:  # pragma: no cover - loop always breaks or raises
                raise BridgeError(f"cannot talk to the game bridge: {last_exc}")
        if not reply.get("ok"):
            raise BridgeError(reply.get("error") or "unknown bridge error")
        return reply.get("result") or {}

    def wait_ready(self, timeout: float = 60.0, is_alive=None) -> dict:
        """Wait until the game has finished its init phase and answers."""
        deadline = time.monotonic() + timeout
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if is_alive is not None and not is_alive():
                raise BridgeError("the game process exited before the bridge came up")
            try:
                res = self.call("ping", timeout=5)
                if not res.get("init_phase"):
                    # Make sure the main thread processes requests too.
                    return self.call("info", timeout=10)
            except BridgeError as exc:
                last_err = exc
            time.sleep(0.25)
        raise BridgeError(f"timed out waiting for the game bridge: {last_err}")
