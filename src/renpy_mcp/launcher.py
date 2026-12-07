"""Find, start and stop Ren'Py games with the bridge injected."""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .client import BridgeClient, BridgeError

BRIDGE_FILENAME = "zz_renpy_mcp_bridge.rpy"


class LaunchError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Locating games and the SDK


def bridge_source() -> str:
    return resources.files("renpy_mcp").joinpath("bridge/renpy_mcp_bridge.rpy").read_text(encoding="utf-8")


def find_game_root(path: str | os.PathLike) -> Path:
    """Return the directory that contains game/ (a project or a built game).

    Accepts the root itself, its game/ directory, or an executable inside it.
    """
    p = Path(path).expanduser().resolve()
    if p.is_file():
        p = p.parent
    if p.name == "game" and p.is_dir():
        p = p.parent
    # macOS: Foo.app/Contents/Resources/autorun/game
    for candidate in (p, p / "Contents" / "Resources" / "autorun"):
        if (candidate / "game").is_dir():
            return candidate
    raise LaunchError(f"{p} does not look like a Ren'Py game: no game/ directory found")


def find_sdk(sdk_path: str | None = None) -> Path | None:
    """The Ren'Py SDK directory from the argument or RENPY_SDK, if any."""
    raw = sdk_path or os.environ.get("RENPY_SDK")
    if not raw:
        return None
    sdk = Path(raw).expanduser().resolve()
    if not (sdk / "renpy.py").is_file() or not (sdk / "renpy").is_dir():
        raise LaunchError(f"{sdk} is not a Ren'Py SDK (renpy.py not found)")
    return sdk


def _built_game_launcher(root: Path) -> list[str] | None:
    """The command that starts a distributed (built) game, if root is one."""
    if not (root / "lib").is_dir():
        return None
    if sys.platform.startswith("win"):
        exes = sorted(x for x in root.glob("*.exe") if not x.stem.endswith("-32"))
        if exes:
            return [str(exes[0])]
    else:
        scripts = sorted(root.glob("*.sh"))
        if scripts:
            return ["/bin/sh", str(scripts[0])]
        if sys.platform == "darwin" and root.name == "autorun":
            app = root.parent.parent.parent
            macos = app / "Contents" / "MacOS"
            exes = [x for x in macos.iterdir() if x.is_file()] if macos.is_dir() else []
            if exes:
                return [str(exes[0])]
    return None


def _sdk_launcher(sdk: Path) -> list[str]:
    if sys.platform.startswith("win"):
        exe = sdk / "renpy.exe"
        if exe.is_file():
            return [str(exe)]
    sh = sdk / "renpy.sh"
    if sh.is_file():
        return ["/bin/sh", str(sh)]
    return [sys.executable, str(sdk / "renpy.py")]


def renpy_command(root: Path, sdk: Path | None) -> list[str]:
    """Command prefix that runs Ren'Py for this game: <prefix> <root> [command] [options]."""
    built = _built_game_launcher(root)
    if sdk is not None:
        return _sdk_launcher(sdk) + [str(root)]
    if built is not None:
        # Pass the base directory explicitly so a following command (run,
        # lint, ...) is not mistaken for it.
        return built + [str(root)]
    raise LaunchError(
        f"{root} is a Ren'Py project without a bundled engine. "
        "Pass sdk_path (or set RENPY_SDK) to the Ren'Py SDK directory."
    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def default_savedir(root: Path) -> Path:
    digest = hashlib.sha1(str(root).encode("utf-8")).hexdigest()[:10]
    return Path(tempfile.gettempdir()) / "renpy-mcp" / "saves" / f"{root.name}-{digest}"


# ---------------------------------------------------------------------------
# Running a game


@dataclass
class GameSession:
    root: Path
    process: subprocess.Popen
    client: BridgeClient
    log_path: Path
    savedir: Path | None
    command: list[str]
    info: dict = field(default_factory=dict)
    injected: list[Path] = field(default_factory=list)

    def alive(self) -> bool:
        return self.process.poll() is None

    def log_tail(self, lines: int = 40) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        keep = [l for l in text.splitlines() if not l.startswith("ALSA lib")]
        return "\n".join(keep[-lines:])

    def traceback_text(self) -> str | None:
        for base in (self.root, self.savedir):
            if base is None:
                continue
            tb = base / "traceback.txt"
            if tb.is_file():
                return tb.read_text(encoding="utf-8", errors="replace")
        return None

    def stop(self, timeout: float = 5.0) -> None:
        try:
            if self.alive():
                try:
                    self.client.call("quit", timeout=2, wait=False)
                except BridgeError:
                    pass
                try:
                    self.process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    pass
            if self.alive():
                _kill_tree(self.process)
        finally:
            self.client.close()
            remove_bridge(self.root)


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass


def inject_bridge(root: Path) -> Path:
    target = root / "game" / BRIDGE_FILENAME
    target.write_text(bridge_source(), encoding="utf-8")
    return target


def remove_bridge(root: Path) -> None:
    game = root / "game"
    for name in (BRIDGE_FILENAME, BRIDGE_FILENAME + "c"):
        try:
            (game / name).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
    # Ren'Py 8 may also keep compiled files in game/cache/.
    cache = game / "cache"
    if cache.is_dir():
        for f in cache.glob("zz_renpy_mcp_bridge*"):
            try:
                f.unlink()
            except OSError:
                pass


def needs_virtual_display(headless: bool | None) -> bool:
    if headless is not None:
        return headless and sys.platform.startswith("linux")
    return sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")


def launch(
    path: str,
    sdk_path: str | None = None,
    headless: bool | None = None,
    fast: bool = True,
    on_error: str = "ignore",
    mute: bool = True,
    isolate_saves: bool = True,
    reset_saves: bool = False,
    ready_timeout: float = 90.0,
    width: int = 1280,
    height: int = 720,
) -> GameSession:
    root = find_game_root(path)
    sdk = find_sdk(sdk_path)
    cmd = renpy_command(root, sdk)

    savedir: Path | None = None
    if isolate_saves:
        savedir = default_savedir(root)
        if reset_saves and savedir.exists():
            shutil.rmtree(savedir, ignore_errors=True)
        savedir.mkdir(parents=True, exist_ok=True)
        cmd = cmd + ["run", "--savedir", str(savedir)]

    if needs_virtual_display(headless):
        xvfb = shutil.which("xvfb-run")
        if not xvfb:
            raise LaunchError("no display available and xvfb-run is not installed (apt-get install xvfb)")
        cmd = [xvfb, "-a", "-s", f"-screen 0 {width}x{height}x24"] + cmd

    port = free_port()
    token = secrets.token_hex(16)
    env = dict(os.environ)
    env.update(
        RENPY_MCP_PORT=str(port),
        RENPY_MCP_TOKEN=token,
        RENPY_MCP_FAST="1" if fast else "0",
        RENPY_MCP_ON_ERROR=on_error,
    )
    if mute:
        env["SDL_AUDIODRIVER"] = "dummy"
    env.setdefault("XDG_RUNTIME_DIR", tempfile.gettempdir())

    remove_bridge(root)
    injected = inject_bridge(root)

    log_dir = Path(tempfile.gettempdir()) / "renpy-mcp" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{root.name}-{int(time.time())}.log"
    log_file = open(log_path, "wb")

    kwargs: dict = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(root), env=env, stdout=log_file, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs
        )
    except OSError as exc:
        remove_bridge(root)
        raise LaunchError(f"could not start {cmd}: {exc}") from exc
    finally:
        log_file.close()

    session = GameSession(
        root=root, process=proc, client=BridgeClient(port, token), log_path=log_path,
        savedir=savedir, command=cmd, injected=[injected],
    )
    try:
        session.info = session.client.wait_ready(timeout=ready_timeout, is_alive=session.alive)
        # Let the first screen finish its transitions.
        session.client.call("state", settle=True, timeout=15)
    except BridgeError as exc:
        tail = session.log_tail()
        tb = session.traceback_text()
        session.stop()
        msg = f"the game did not come up: {exc}\n--- log ---\n{tail}"
        if tb:
            msg += f"\n--- traceback.txt ---\n{tb[-3000:]}"
        raise LaunchError(msg) from exc
    return session


def run_renpy_command(
    path: str, command: list[str], sdk_path: str | None = None, timeout: float = 600.0, headless: bool | None = None
) -> tuple[int, str]:
    """Run a Ren'Py command-line command (lint, test, ...) and return (exit code, output)."""
    root = find_game_root(path)
    sdk = find_sdk(sdk_path)
    cmd = renpy_command(root, sdk) + command
    if command and command[0] == "test" and needs_virtual_display(headless):
        xvfb = shutil.which("xvfb-run")
        if xvfb:
            cmd = [xvfb, "-a", "-s", "-screen 0 1280x720x24"] + cmd
    env = dict(os.environ)
    env["SDL_AUDIODRIVER"] = "dummy"
    env.setdefault("XDG_RUNTIME_DIR", tempfile.gettempdir())
    remove_bridge(root)
    try:
        proc = subprocess.run(
            cmd, cwd=str(root), env=env, capture_output=True, text=True, errors="replace", timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        return -1, f"timed out after {timeout}s\n{exc.stdout or ''}{exc.stderr or ''}"
    out = (proc.stdout or "") + (proc.stderr or "")
    out = "\n".join(l for l in out.splitlines() if not l.startswith("ALSA lib"))
    return proc.returncode, out
