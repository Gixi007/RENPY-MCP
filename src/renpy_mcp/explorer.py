"""Automatic play: run to the next decision, and explore every menu branch."""

from __future__ import annotations

import hashlib
import itertools
import json
from typing import Any

from .client import BridgeClient, BridgeError

# Labels Ren'Py itself calls around the main menu; never a story ending.
SPECIAL_LABELS = {"main_menu", "before_main_menu", "main_menu_screen", "splashscreen", "after_load", "after_warp", "quit"}


def play_until_decision(
    client: BridgeClient,
    max_steps: int = 300,
    auto_input: str | None = "test",
    timeout: float = 15.0,
    state: dict | None = None,
) -> dict[str, Any]:
    """Advance through dialogue until a menu, the main menu, a screen, or max_steps.

    Text prompts are answered with `auto_input` (None means stop at them).
    """
    transcript: list[dict] = []
    steps = 0
    stop_reason = None
    if state is None:
        state = client.call("state", timeout=timeout)
    while True:
        kind = state.get("kind")
        if kind == "menu":
            stop_reason = "menu"
            break
        if kind == "main_menu":
            stop_reason = "main_menu"
            break
        if kind == "screen":
            stop_reason = "screen"
            break
        if steps >= max_steps:
            stop_reason = "max_steps"
            break
        try:
            if kind == "input":
                if auto_input is None:
                    stop_reason = "input"
                    break
                res = client.call("input", text=auto_input, timeout=timeout)
            else:
                res = client.call("advance", timeout=timeout)
        except BridgeError as exc:
            stop_reason = f"error: {exc}"
            break
        transcript.extend(res.get("new_transcript") or [])
        state = res.get("state") or client.call("state", timeout=timeout)
        steps += 1
    return {"state": state, "transcript": transcript, "steps": steps, "stop_reason": stop_reason}


def _last_label(transcript: list[dict], fallback: str | None) -> str | None:
    for entry in reversed(transcript):
        if entry.get("type") == "label" and entry.get("name") not in SPECIAL_LABELS:
            return entry.get("name")
    return fallback


def _signature(client: BridgeClient, state: dict, timeout: float) -> str:
    variables = client.call("store", timeout=timeout).get("variables", {})
    payload = json.dumps(
        [state.get("location"), [m.get("text") for m in state.get("menu") or []], variables],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def explore(
    client: BridgeClient,
    max_depth: int = 8,
    max_nodes: int = 60,
    max_steps_per_branch: int = 500,
    auto_input: str | None = "test",
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Depth-first exploration of every enabled menu choice from the current point.

    At each menu the game is saved; every choice is tried after loading that
    save. Menus reached with identical variables are explored only once.
    Returns endings, errors (with the choice path that triggered them),
    branches that got stuck, and label coverage.
    """
    report: dict[str, Any] = {
        "endings": [],
        "errors": [],
        "stuck": [],
        "depth_limited": [],
        "menus_explored": 0,
        "menus_merged": 0,
        "truncated": False,
    }
    slots: list[str] = []
    counter = itertools.count()
    seen: set[str] = set()
    error_seq = client.call("errors", timeout=timeout).get("last_seq", 0)

    def collect_errors(path: list[str]) -> None:
        nonlocal error_seq
        res = client.call("errors", since=error_seq, timeout=timeout)
        for err in res.get("errors", []):
            report["errors"].append(
                {"path": list(path), "label": err.get("label"), "message": err.get("message"), "detail": err.get("short")}
            )
        error_seq = res.get("last_seq", error_seq)

    def record_outcome(result: dict, path: list[str], depth: int) -> None:
        state = result["state"]
        kind = state.get("kind")
        collect_errors(path)
        if kind == "menu":
            if depth >= max_depth:
                report["depth_limited"].append({"path": path, "label": state.get("label")})
            else:
                visit(state, path, depth)
        elif kind == "main_menu":
            report["endings"].append(
                {"path": path, "ending_label": _last_label(result["transcript"], state.get("label")), "steps": result["steps"]}
            )
        else:
            report["stuck"].append(
                {
                    "path": path,
                    "reason": result["stop_reason"],
                    "kind": kind,
                    "label": state.get("label"),
                    "location": state.get("location"),
                    "screens": state.get("screens"),
                }
            )

    def visit(state: dict, path: list[str], depth: int) -> None:
        if report["menus_explored"] >= max_nodes:
            report["truncated"] = True
            return
        sig = _signature(client, state, timeout)
        if sig in seen:
            report["menus_merged"] += 1
            return
        seen.add(sig)
        report["menus_explored"] += 1
        slot = f"_renpy_mcp_explore_{next(counter)}"
        client.call("save", slot=slot, note="renpy-mcp explore", timeout=timeout)
        slots.append(slot)
        choices = [m for m in state.get("menu") or [] if m.get("enabled")]
        for i, choice in enumerate(choices):
            if report["truncated"]:
                return
            if i > 0:
                loaded = client.call("load", slot=slot, timeout=timeout)
                state = loaded.get("state") or {}
                if state.get("kind") != "menu":
                    report["stuck"].append({"path": path, "reason": "load did not return to the menu", "kind": state.get("kind")})
                    return
            new_path = path + [choice.get("text") or f"#{choice.get('index')}"]
            try:
                res = client.call("choose", index=choice["index"], timeout=timeout)
            except BridgeError as exc:
                report["stuck"].append({"path": new_path, "reason": f"choose failed: {exc}"})
                continue
            first = res.get("state") or client.call("state", timeout=timeout)
            result = play_until_decision(
                client, max_steps=max_steps_per_branch, auto_input=auto_input, timeout=timeout, state=first
            )
            result["transcript"] = (res.get("new_transcript") or []) + result["transcript"]
            record_outcome(result, new_path, depth + 1)

    try:
        start = play_until_decision(client, max_steps=max_steps_per_branch, auto_input=auto_input, timeout=timeout)
        record_outcome(start, [], 0)
    finally:
        for slot in slots:
            try:
                client.call("delete_save", slot=slot, timeout=timeout)
            except BridgeError:
                pass

    try:
        labels = client.call("labels", timeout=timeout)
        report["coverage"] = {
            "visited": labels.get("visited_this_session"),
            "unvisited": labels.get("unvisited"),
            "ratio": round(labels.get("coverage", 0.0), 3),
        }
    except BridgeError:
        pass
    report["endings"] = _group(report["endings"], key=lambda e: e["ending_label"])
    report["errors"] = _group(report["errors"], key=lambda e: (e["label"], e["message"]))
    report["stuck"] = _group(report["stuck"], key=lambda e: (e.get("reason"), e.get("label"), e.get("location")))
    report["depth_limited"] = _group(report["depth_limited"], key=lambda e: e.get("label"))
    report["summary"] = (
        f"{report['menus_explored']} menus explored, {len(report['endings'])} distinct endings, "
        f"{len(report['errors'])} distinct errors, {len(report['stuck'])} stuck spots"
        + (", stopped early (max_menus reached)" if report["truncated"] else "")
    )
    return report


def _group(items: list[dict], key) -> list[dict]:
    """Merge outcomes reached by several choice paths: keep the shortest path and a count."""
    groups: dict = {}
    for item in items:
        k = json.dumps(key(item), default=str)
        g = groups.get(k)
        if g is None:
            g = groups[k] = dict(item)
            g["times"] = 0
        g["times"] += 1
        if len(item.get("path", [])) < len(g.get("path", [])):
            g["path"] = item["path"]
    return list(groups.values())
