"""Tests that need no Ren'Py SDK."""

from pathlib import Path

import pytest

from renpy_mcp.explorer import _group, _last_label
from renpy_mcp.launcher import LaunchError, bridge_source, find_game_root, renpy_command

FIXTURE = Path(__file__).parent / "fixtures" / "testgame"


def test_find_game_root_accepts_root_game_dir_and_files():
    assert find_game_root(FIXTURE) == FIXTURE.resolve()
    assert find_game_root(FIXTURE / "game") == FIXTURE.resolve()
    assert find_game_root(FIXTURE / "game" / "script.rpy") == FIXTURE.resolve()


def test_find_game_root_rejects_non_games(tmp_path):
    with pytest.raises(LaunchError):
        find_game_root(tmp_path)


def test_source_project_needs_sdk(monkeypatch):
    monkeypatch.delenv("RENPY_SDK", raising=False)
    with pytest.raises(LaunchError, match="sdk_path"):
        renpy_command(FIXTURE.resolve(), None)


def test_built_game_uses_its_own_launcher(tmp_path):
    (tmp_path / "game").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "MyGame.sh").write_text("#!/bin/sh\n")
    (tmp_path / "MyGame.exe").write_text("")
    cmd = renpy_command(tmp_path, None)
    assert str(tmp_path) == cmd[-1]
    assert any("MyGame" in part for part in cmd)


def test_bridge_is_packaged_and_inert_without_env():
    src = bridge_source()
    assert "RENPY_MCP_PORT" in src and "RENPY_MCP_TOKEN" in src
    assert "_rmcp_rt.enabled" in src


def test_group_keeps_shortest_path_and_counts():
    items = [
        {"path": ["a", "b", "c"], "ending_label": "x"},
        {"path": ["a"], "ending_label": "x"},
        {"path": ["b"], "ending_label": "y"},
    ]
    grouped = {g["ending_label"]: g for g in _group(items, key=lambda e: e["ending_label"])}
    assert grouped["x"]["times"] == 2 and grouped["x"]["path"] == ["a"]
    assert grouped["y"]["times"] == 1


def test_last_label_skips_main_menu_labels():
    t = [{"type": "label", "name": "ending_good"}, {"type": "say"}, {"type": "label", "name": "main_menu"}]
    assert _last_label(t, None) == "ending_good"
