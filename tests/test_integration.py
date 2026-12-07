"""End-to-end tests against a real Ren'Py SDK.

Set RENPY_SDK to an extracted Ren'Py SDK. On Linux without a display the
games run under xvfb-run. Tests are skipped when no SDK is available.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from renpy_mcp.explorer import explore, play_until_decision
from renpy_mcp.launcher import BRIDGE_FILENAME, launch, run_renpy_command

SDK = os.environ.get("RENPY_SDK")
FIXTURE = Path(__file__).parent / "fixtures" / "testgame"

pytestmark = pytest.mark.skipif(not SDK, reason="set RENPY_SDK to run the Ren'Py integration tests")


@pytest.fixture()
def game(tmp_path):
    root = tmp_path / "testgame"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("*.rpyc", "cache", "saves"))
    session = launch(str(root), sdk_path=SDK, reset_saves=True)
    try:
        assert session.client.call("state", settle=True)["kind"] == "main_menu"
        session.client.call("start_game")
        yield session
    finally:
        session.stop()


def test_play_through_dialogue_input_and_menu(game):
    c = game.client
    st = c.call("state", settle=True)
    assert st["kind"] == "say"
    assert st["dialogue"] == {"who": "Eileen", "what": "Welcome to the test game.", "nvl": False}

    res = c.call("advance")
    assert res["state"]["kind"] == "input"
    assert res["state"]["input"]["prompt"] == "What is your name?"

    res = c.call("input", text="Claude")
    assert res["state"]["dialogue"]["what"] == "Nice to meet you, Claude."

    res = c.call("advance")
    menu = res["state"]["menu"]
    assert [m["text"] for m in menu] == ["The library", "The garden"]  # locked door hidden (if has_key)

    res = c.call("choose", text="garden")
    assert res["state"]["label"] == "garden"
    assert c.call("get_var", names=["player_name"])["values"]["player_name"] == "Claude"


def test_errors_are_recorded_and_game_continues(game):
    c = game.client
    c.call("jump", label="buggy")
    result = play_until_decision(c)
    assert result["stop_reason"] == "main_menu"
    errors = c.call("errors")["errors"]
    assert len(errors) == 1
    assert "undefined_variable" in errors[0]["message"]
    assert errors[0]["label"] == "buggy"
    said = [t["what"] for t in result["transcript"] if t["type"] == "say"]
    assert "The game kept going after the error." in said


def test_save_load_rollback_and_variables(game):
    c = game.client
    c.call("set_var", name="has_key", value=True)
    c.call("jump", label="crossroads")
    assert c.call("state", settle=True)["kind"] == "menu"
    c.call("save", slot="t")
    res = c.call("choose", text="locked door")
    assert res["state"]["label"] == "secret"
    res = c.call("load", slot="t")
    assert res["state"]["kind"] == "menu"
    c.call("choose", text="Go home")
    res = c.call("rollback")
    assert res["state"]["kind"] == "menu"
    assert c.call("eval", expr="has_key")["value"] is True


def test_screenshot(game):
    import base64

    res = game.client.call("screenshot", width=320, height=180)
    png = base64.b64decode(res["png_base64"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_explore_finds_endings_error_and_unreached_label(game):
    report = explore(game.client, max_depth=6, max_nodes=40)
    endings = {e["ending_label"] for e in report["endings"]}
    assert {"ending_home", "ending_secret"} <= endings
    assert any("undefined_variable" in e["message"] for e in report["errors"])
    assert any(e["path"][-1] == "Trigger a bug" for e in report["errors"])
    assert "never_reached" in report["coverage"]["unvisited"]
    assert "library" in report["coverage"]["visited"]


def test_bridge_removed_after_stop(tmp_path):
    root = tmp_path / "testgame"
    shutil.copytree(FIXTURE, root)
    session = launch(str(root), sdk_path=SDK, reset_saves=True)
    assert (root / "game" / BRIDGE_FILENAME).exists()
    session.stop()
    assert not (root / "game" / BRIDGE_FILENAME).exists()
    assert not (root / "game" / (BRIDGE_FILENAME + "c")).exists()


def test_lint(tmp_path):
    root = tmp_path / "testgame"
    shutil.copytree(FIXTURE, root)
    code, out = run_renpy_command(str(root), ["lint"], sdk_path=SDK)
    assert "lint report" in out


def test_the_question_main_menu(tmp_path):
    """The SDK's sample game: real GUI, main menu and buttons."""
    src = Path(SDK) / "the_question"
    root = tmp_path / "the_question"
    shutil.copytree(src, root, ignore=shutil.ignore_patterns("*.rpyc", "cache", "saves"))
    session = launch(str(root), sdk_path=SDK, reset_saves=True)
    try:
        c = session.client
        st = c.call("state", buttons=True, settle=True)
        assert st["kind"] == "main_menu"
        assert "Start" in [b["text"] for b in st["buttons"]]
        res = c.call("click", text="Start")
        assert res["state"]["kind"] == "say"
        result = play_until_decision(c)
        assert result["state"]["kind"] == "menu"
    finally:
        session.stop()


def test_mcp_stdio_server(tmp_path):
    """Drive the real MCP server over stdio like an MCP client would."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    root = tmp_path / "testgame"
    shutil.copytree(FIXTURE, root)

    def payload(result):
        assert not getattr(result, "is_error", getattr(result, "isError", False)), result
        for block in result.content:
            if getattr(block, "type", None) == "text":
                return json.loads(block.text)
        return None

    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "renpy_mcp"], env=dict(os.environ))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as s:
                await s.initialize()
                tools = {t.name for t in (await s.list_tools()).tools}
                assert {"launch_game", "get_state", "advance", "choose", "explore_branches", "screenshot"} <= tools
                launched = payload(await s.call_tool("launch_game", {"path": str(root), "sdk_path": SDK, "reset_saves": True}))
                assert launched["state"]["kind"] == "main_menu"
                started = payload(await s.call_tool("click_button", {"text": "Start"}))
                assert started["state"]["dialogue"]["who"] == "Eileen"
                adv = payload(await s.call_tool("advance", {}))
                assert adv["state"]["kind"] == "input"
                adv = payload(await s.call_tool("enter_text", {"text": "MCP"}))
                assert "MCP" in adv["state"]["dialogue"]["what"]
                shot = await s.call_tool("screenshot", {"max_width": 320})
                assert any(getattr(b, "type", None) == "image" for b in shot.content)
                payload(await s.call_tool("stop_game", {}))

    asyncio.run(run())
