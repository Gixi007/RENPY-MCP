"""MCP server that lets an AI agent launch, play and test Ren'Py games."""

from __future__ import annotations

import argparse
import base64
import io
import threading
from typing import Any

try:  # mcp >= 2
    from mcp.server.mcpserver import Image, MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server, Image  # type: ignore[no-redef]

from . import __version__
from .client import BridgeError
from .explorer import explore, play_until_decision
from .launcher import GameSession, LaunchError, launch, run_renpy_command

INSTRUCTIONS = """\
Play and test Ren'Py visual novels.

Typical loop: launch_game -> get_state -> (advance | choose | enter_text | click_button) ...
Every action returns the new state once the game is waiting on something again:
  kind = say (dialogue: call advance), menu (call choose), input (call enter_text),
  main_menu (call start_game or click_button), screen (call list_buttons + click_button).
For testing use play_until_choice, explore_branches, label_coverage, get_errors,
save_game/load_game to branch, and get_variables/set_variable to inspect or force state.
Script errors do not stop the game by default; they are recorded (see get_errors).
"""

mcp = _Server("renpy-mcp", instructions=INSTRUCTIONS)

_lock = threading.Lock()
_session: GameSession | None = None


def _require() -> GameSession:
    if _session is None:
        raise RuntimeError("no game is running: call launch_game first")
    if not _session.alive():
        tail = _session.log_tail(30)
        tb = _session.traceback_text()
        msg = f"the game process has exited (code {_session.process.returncode}).\n{tail}"
        if tb:
            msg += f"\n--- traceback.txt ---\n{tb[-2000:]}"
        raise RuntimeError(msg)
    return _session


def _call(cmd: str, timeout: float = 15.0, **args: Any) -> dict:
    session = _require()
    try:
        return session.client.call(cmd, timeout=timeout, **args)
    except BridgeError as exc:
        if not session.alive():
            _require()  # raises with the exit details
        raise RuntimeError(str(exc)) from exc


def _compact_state(state: dict | None) -> dict | None:
    """Drop empty fields so replies stay short."""
    if not state:
        return state
    return {k: v for k, v in state.items() if v not in (None, [], {}) or k in ("kind",)}


def _action_reply(res: dict) -> dict:
    out = {k: v for k, v in res.items() if k not in ("state", "new_transcript")}
    lines = [t for t in res.get("new_transcript") or [] if t.get("type") in ("say", "label", "error", "choice")]
    if lines:
        out["happened"] = lines
    out["state"] = _compact_state(res.get("state"))
    return out


# ---------------------------------------------------------------------------
# Lifecycle


@mcp.tool()
def launch_game(
    path: str,
    sdk_path: str | None = None,
    headless: bool | None = None,
    fast: bool = True,
    on_error: str = "ignore",
    mute: bool = True,
    isolate_saves: bool = True,
    reset_saves: bool = False,
) -> dict:
    """Start a Ren'Py game with the renpy-mcp bridge injected and wait until it is ready.

    path: the game folder (the one containing game/), its game/ folder, or its executable.
    sdk_path: Ren'Py SDK folder, needed for source projects without a bundled engine
      (defaults to the RENPY_SDK environment variable). Built games run with their own engine.
    headless: run on a virtual display (Linux, needs xvfb-run). Default: only if there is no display.
    fast: instant text and no transitions. on_error: "ignore" (record and continue) or "screen"
      (show Ren'Py's error screen). mute: no audio. isolate_saves: keep saves/persistent data in
      a separate folder so the player's own saves are untouched; reset_saves wipes that folder first.
    """
    global _session
    with _lock:
        if _session is not None:
            _session.stop()
            _session = None
        try:
            _session = launch(
                path, sdk_path=sdk_path, headless=headless, fast=fast, on_error=on_error,
                mute=mute, isolate_saves=isolate_saves, reset_saves=reset_saves,
            )
        except LaunchError as exc:
            raise RuntimeError(str(exc)) from exc
        state = _session.client.call("state", settle=True)
        return {
            "game": _session.info,
            "root": str(_session.root),
            "savedir": str(_session.savedir) if _session.savedir else None,
            "log": str(_session.log_path),
            "state": _compact_state(state),
        }


@mcp.tool()
def stop_game() -> dict:
    """Quit the running game and remove the injected bridge file."""
    global _session
    with _lock:
        if _session is None:
            return {"stopped": False, "reason": "no game running"}
        _session.stop()
        _session = None
        return {"stopped": True}


@mcp.tool()
def game_status(log_lines: int = 30) -> dict:
    """Whether a game is running, plus the tail of its console log and any traceback.txt."""
    if _session is None:
        return {"running": False}
    return {
        "running": _session.alive(),
        "exit_code": _session.process.returncode,
        "root": str(_session.root),
        "game": _session.info,
        "log_tail": _session.log_tail(log_lines),
        "traceback": (_session.traceback_text() or "")[-3000:] or None,
    }


# ---------------------------------------------------------------------------
# Looking at the game


@mcp.tool()
def get_state(include_buttons: bool = False, wait: bool = True) -> dict:
    """What the game is showing now: kind (say/menu/input/main_menu/screen/pause), current
    label and file:line, the dialogue line, menu choices, input prompt, and the last error.
    include_buttons also lists every clickable button on screen. wait (default) first lets
    running transitions finish."""
    return _compact_state(_call("state", buttons=include_buttons, settle=wait)) or {}


@mcp.tool()
def screenshot(max_width: int = 1024, quality: int = 75) -> Image:
    """A screenshot of the game window (JPEG, scaled down to max_width pixels)."""
    res = _call("screenshot", timeout=20)
    png = base64.b64decode(res["png_base64"])
    try:
        from PIL import Image as PILImage
    except ImportError:
        return Image(data=png, format="png")
    img = PILImage.open(io.BytesIO(png)).convert("RGB")
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return Image(data=buf.getvalue(), format="jpeg")


@mcp.tool()
def list_buttons() -> dict:
    """Every clickable button on screen (text, screen, enabled, rect) for click_button."""
    return _call("buttons")


@mcp.tool()
def get_transcript(since: int = 0, limit: int = 100) -> dict:
    """Recent events: dialogue lines, labels entered, choices made, inputs, errors.
    Pass since=<last_seq> to get only new entries."""
    return _call("transcript", since=since, limit=limit)


# ---------------------------------------------------------------------------
# Playing


@mcp.tool()
def advance(times: int = 1) -> dict:
    """Continue past the current dialogue line (like clicking). times>1 advances several
    lines but stops early at a menu, input, screen or the main menu."""
    happened: list = []
    res: dict = {}
    for _ in range(max(1, times)):
        res = _call("advance")
        happened.extend(res.get("new_transcript") or [])
        if (res.get("state") or {}).get("kind") not in ("say", "pause", "with"):
            break
    res["new_transcript"] = happened
    return _action_reply(res)


@mcp.tool()
def choose(index: int | None = None, text: str | None = None) -> dict:
    """Pick a menu choice by index (from get_state) or by its text (exact, then substring)."""
    if index is None and text is None:
        raise ValueError("give index or text")
    return _action_reply(_call("choose", index=index, text=text))


@mcp.tool()
def enter_text(text: str) -> dict:
    """Answer a text prompt (renpy.input) with this text."""
    return _action_reply(_call("input", text=text))


@mcp.tool()
def click_button(index: int | None = None, text: str | None = None) -> dict:
    """Click an on-screen button by index (from list_buttons) or text: main menu entries,
    custom screens, imagemaps with actions, etc."""
    if index is None and text is None:
        raise ValueError("give index or text")
    return _action_reply(_call("click", index=index, text=text))


@mcp.tool()
def start_game(label: str = "start") -> dict:
    """From the main menu, start a new game (at `label`, default "start")."""
    return _action_reply(_call("start_game", label=label))


@mcp.tool()
def play_until_choice(max_steps: int = 200, auto_input: str | None = "test") -> dict:
    """Advance automatically until the next menu (or main menu / screen / max_steps).
    Text prompts are answered with auto_input (null = stop at them). Returns the dialogue seen."""
    _require()
    result = play_until_decision(_session.client, max_steps=max_steps, auto_input=auto_input)  # type: ignore[union-attr]
    lines = [t for t in result["transcript"] if t.get("type") in ("say", "label", "error", "input")]
    return {
        "stop_reason": result["stop_reason"],
        "steps": result["steps"],
        "happened": lines,
        "state": _compact_state(result["state"]),
    }


# ---------------------------------------------------------------------------
# Testing tools


@mcp.tool()
def jump_to_label(label: str) -> dict:
    """Jump straight to a script label (works from the main menu too)."""
    return _action_reply(_call("jump", label=label))


@mcp.tool()
def rollback(steps: int = 1) -> dict:
    """Roll back like the mouse wheel / PageUp, `steps` checkpoints."""
    return _action_reply(_call("rollback", steps=steps))


@mcp.tool()
def save_game(slot: str = "renpy-mcp", note: str = "renpy-mcp") -> dict:
    """Save the game to a named slot (e.g. before trying a branch)."""
    return _call("save", slot=slot, note=note)


@mcp.tool()
def load_game(slot: str) -> dict:
    """Load a save slot and return the resulting state."""
    return _action_reply(_call("load", slot=slot))


@mcp.tool()
def list_saves() -> dict:
    """Save slots available to the running game."""
    return _call("list_saves")


@mcp.tool()
def get_variables(names: list[str]) -> dict:
    """Read game variables or expressions such as "trust", "persistent.ending_seen"."""
    return _call("get_var", names=names)


@mcp.tool()
def set_variable(name: str, value: Any) -> dict:
    """Set a game variable (JSON value) to force a route, e.g. set_variable("trust", 10)."""
    return _call("set_var", name=name, value=value)


@mcp.tool()
def dump_variables(prefix: str = "") -> dict:
    """All game (store) variables, optionally only names starting with prefix."""
    return _call("store", prefix=prefix)


@mcp.tool()
def eval_expression(expr: str) -> dict:
    """Evaluate a Python expression in the game's store and return the result."""
    return _call("eval", expr=expr)


@mcp.tool()
def exec_python(code: str) -> dict:
    """Run Python statements in the game's store (for setup and debugging)."""
    return _call("exec", code=code)


@mcp.tool()
def get_errors(since: int = 0) -> dict:
    """Script exceptions raised while playing (message, label, full traceback)."""
    return _call("errors", since=since)


@mcp.tool()
def label_coverage() -> dict:
    """All script labels, which ones were visited this session, and the coverage ratio."""
    return _call("labels")


@mcp.tool()
def explore_branches(
    max_depth: int = 8, max_menus: int = 60, max_steps_per_branch: int = 500, auto_input: str | None = "test"
) -> dict:
    """Automatically try every menu choice from the current point (depth-first, using saves),
    and report endings reached, script errors with the choice path that caused them, stuck
    branches and label coverage. Start from inside the game (not the main menu) for best results."""
    _require()
    return explore(
        _session.client,  # type: ignore[union-attr]
        max_depth=max_depth, max_nodes=max_menus,
        max_steps_per_branch=max_steps_per_branch, auto_input=auto_input,
    )


@mcp.tool()
def set_options(fast: bool | None = None, on_error: str | None = None) -> dict:
    """Change fast mode (instant text, no transitions) or error handling while running."""
    args: dict = {}
    if fast is not None:
        args["fast"] = fast
    if on_error is not None:
        args["on_error"] = on_error
    return _call("set_options", **args)


@mcp.tool()
def lint(path: str, sdk_path: str | None = None) -> dict:
    """Run Ren'Py's lint on a game folder and return the report (no game needs to be running)."""
    code, out = run_renpy_command(path, ["lint"], sdk_path=sdk_path, timeout=300)
    return {"exit_code": code, "report": out[-20000:]}


@mcp.tool()
def run_testcase(path: str, testcase: str | None = None, sdk_path: str | None = None, timeout: int = 600) -> dict:
    """Run the game's own Ren'Py `testcase` blocks (`renpy.sh <game> test [testcase]`)."""
    cmd = ["test"] + ([testcase] if testcase else [])
    code, out = run_renpy_command(path, cmd, sdk_path=sdk_path, timeout=timeout)
    return {"exit_code": code, "passed": code == 0, "output": out[-20000:]}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="renpy-mcp", description="MCP server for playing and testing Ren'Py games")
    parser.add_argument("--version", action="version", version=f"renpy-mcp {__version__}")
    parser.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable-http"])
    args = parser.parse_args(argv)
    try:
        mcp.run(transport=args.transport)
    finally:
        if _session is not None:
            _session.stop()


if __name__ == "__main__":
    main()
