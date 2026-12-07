# renpy-mcp in-game bridge.
#
# This file is copied into <game>/game/ by the renpy-mcp launcher and removed
# again when the game is stopped. It does nothing unless the launcher started
# the game with RENPY_MCP_PORT and RENPY_MCP_TOKEN in the environment.
#
# Protocol: newline-delimited JSON over a localhost TCP socket.
#   request  {"id": 1, "token": "...", "cmd": "state", "args": {...}}
#   response {"id": 1, "ok": true, "result": {...}}  or  {"id": 1, "ok": false, "error": "..."}
#
# Threading: the socket runs on background threads. Every call into the Ren'Py
# API is handed to the main thread with renpy.invoke_in_main_thread, which runs
# the function inside the current interaction. If that function returns a value
# other than None, the interaction ends with that value - this is how the bridge
# picks menu choices, answers renpy.input and ends say statements.
#
# The code is kept compatible with Python 2.7 (Ren'Py 7) and Python 3 (Ren'Py 8).

init -999 python:
    import os as _rmcp_os
    import sys as _rmcp_sys
    import types as _rmcp_types

    # Runtime state lives in a sys.modules entry, never in the store, so that
    # sockets, locks and queues are never pickled into save files.
    if "_renpy_mcp_runtime" not in _rmcp_sys.modules:
        _rmcp_modname = "_renpy_mcp_runtime"
        if _rmcp_sys.version_info[0] < 3:
            # Ren'Py 7 compiles .rpy files with unicode literals; Python 2
            # module names must be byte strings.
            _rmcp_modname = _rmcp_modname.encode("ascii")
        _rmcp_sys.modules["_renpy_mcp_runtime"] = _rmcp_types.ModuleType(_rmcp_modname)
    _rmcp_rt = _rmcp_sys.modules["_renpy_mcp_runtime"]

    # Inside the store, list/dict/set are Ren'Py's revertable subclasses, so
    # isinstance checks against plain Python containers must use builtins.
    try:
        import builtins as _rmcp_b
    except ImportError:
        import __builtin__ as _rmcp_b
    try:
        _rmcp_strtypes = (_rmcp_b.basestring,)
    except AttributeError:
        _rmcp_strtypes = (_rmcp_b.str,)

    _rmcp_rt.enabled = bool(_rmcp_os.environ.get("RENPY_MCP_PORT")) and bool(_rmcp_os.environ.get("RENPY_MCP_TOKEN"))


init -999 python hide:
    if _rmcp_rt.enabled and not getattr(_rmcp_rt, "initialized", False):
        import collections
        import time

        _rmcp_rt.initialized = True
        _rmcp_rt.version = 1
        _rmcp_rt.started_at = time.time()
        _rmcp_rt.interact_seq = 0
        _rmcp_rt.current_label = None
        _rmcp_rt.label_history = collections.deque(maxlen=500)
        _rmcp_rt.visited = set()
        _rmcp_rt.transcript = collections.deque(maxlen=2000)
        _rmcp_rt.transcript_seq = 0
        _rmcp_rt.errors = collections.deque(maxlen=100)
        _rmcp_rt.error_seq = 0
        _rmcp_rt.fast = _rmcp_os.environ.get("RENPY_MCP_FAST", "1") == "1"
        _rmcp_rt.on_error = _rmcp_os.environ.get("RENPY_MCP_ON_ERROR", "ignore")
        _rmcp_rt.fast_applied = False
        _rmcp_rt.server = None


init -999 python:

    def _rmcp_log(kind, **data):
        rt = _rmcp_rt
        rt.transcript_seq += 1
        data["seq"] = rt.transcript_seq
        data["type"] = kind
        data["label"] = rt.current_label
        rt.transcript.append(data)

    def _rmcp_plain(s):
        """Text with Ren'Py text tags removed."""
        if s is None:
            return None
        try:
            s = renpy.substitute(s, translate=False)
        except Exception:
            pass
        try:
            return renpy.filter_text_tags(s, allow=[])
        except Exception:
            return s

    def _rmcp_jsonable(value, depth=0):
        if depth > 6:
            return "<%s>" % type(value).__name__
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, _rmcp_strtypes):
            return value
        if isinstance(value, _rmcp_b.dict):
            out = {}
            for k, v in list(value.items())[:500]:
                out[str(k)] = _rmcp_jsonable(v, depth + 1)
            return out
        if isinstance(value, (_rmcp_b.list, _rmcp_b.tuple, _rmcp_b.set, _rmcp_b.frozenset)):
            return [_rmcp_jsonable(v, depth + 1) for v in list(value)[:500]]
        try:
            return "<%s %s>" % (type(value).__name__, repr(value)[:200])
        except Exception:
            return "<%s>" % type(value).__name__

    # ------------------------------------------------------------------
    # Callbacks installed into the game.

    def _rmcp_label_callback(name, abnormal):
        rt = _rmcp_rt
        rt.current_label = name
        rt.visited.add(name)
        rt.label_history.append(name)
        if not name.startswith("_"):
            _rmcp_log("label", name=name)

    def _rmcp_start_interact():
        rt = _rmcp_rt
        rt.interact_seq += 1
        if rt.fast and not rt.fast_applied:
            rt.fast_applied = True
            try:
                _preferences.text_cps = 0
                _preferences.transitions = 0
                _preferences.afm_enable = False
            except Exception:
                pass

    def _rmcp_character_callback(event, interact=True, **kwargs):
        if event != "begin":
            return
        try:
            who_expr = store._last_say_who
            what = store._last_say_what
            who = None
            if who_expr is not None:
                try:
                    who = getattr(renpy.ast.eval_who(who_expr), "name", who_expr)
                except Exception:
                    who = who_expr
            _rmcp_log("say", who=_rmcp_plain(who) if who is not None else None, what=_rmcp_plain(what))
        except Exception:
            pass

    def _rmcp_exception_handler(*args):
        rt = _rmcp_rt
        te = args[0] if len(args) == 1 else args
        try:
            short, full, traceback_fn = te[0], te[1], te[2]
        except Exception:
            short, full, traceback_fn = str(te), str(te), None
        rt.error_seq += 1
        err = {
            "seq": rt.error_seq,
            "label": rt.current_label,
            "message": (short or "").strip().splitlines()[-1] if short else "",
            "short": short,
            "full": full,
            "traceback_file": traceback_fn,
        }
        rt.errors.append(err)
        _rmcp_log("error", message=err["message"])
        if rt.on_error == "screen":
            return False
        return True  # same as pressing "Ignore" on the error screen

    # ------------------------------------------------------------------
    # State inspection (main thread only).

    def _rmcp_screen(name):
        try:
            return renpy.get_screen(name)
        except Exception:
            return None

    def _rmcp_scope(screen):
        try:
            return screen.scope or {}
        except Exception:
            return {}

    def _rmcp_shown_screens():
        names = []
        try:
            sl = renpy.display.core.scene_lists()
            for layer in list(renpy.config.layers) + list(getattr(renpy.config, "top_layers", [])):
                for sle in sl.layers.get(layer, []):
                    d = sle.displayable
                    sn = getattr(d, "screen_name", None)
                    if sn:
                        names.append(" ".join(sn))
        except Exception:
            pass
        return names

    def _rmcp_menu_items():
        screen = _rmcp_screen("choice")
        if screen is None:
            return None, None
        items = _rmcp_scope(screen).get("items") or []
        out = []
        for i, item in enumerate(items):
            action = getattr(item, "action", None)
            try:
                sensitive = bool(renpy.is_sensitive(action)) if action is not None else False
            except Exception:
                sensitive = action is not None
            out.append({
                "index": i,
                "text": _rmcp_plain(getattr(item, "caption", None)),
                "chosen": bool(getattr(item, "chosen", False)),
                "enabled": sensitive,
            })
        return out, items

    def _rmcp_input_widget():
        screen = _rmcp_screen("input")
        if screen is None:
            return None, None
        widget = None
        try:
            widget = renpy.get_widget("input", "input")
        except Exception:
            pass
        return screen, widget

    def _rmcp_widget_text(widget, depth=0):
        """Collect the text shown inside a widget (e.g. a button's label)."""
        if widget is None or depth > 12:
            return []
        out = []
        text = getattr(widget, "text", None)
        if isinstance(text, (_rmcp_b.list, _rmcp_b.tuple)):
            for t in text:
                if isinstance(t, _rmcp_strtypes):
                    out.append(t)
        try:
            children = widget.visit() or []
        except Exception:
            children = []
        for c in children:
            out.extend(_rmcp_widget_text(c, depth + 1))
        return out

    def _rmcp_buttons():
        result = []
        try:
            focuses = list(renpy.display.focus.focus_list)
        except Exception:
            focuses = []
        seen = set()
        for f in focuses:
            w = f.widget
            action = getattr(w, "action", None)
            if action is None or id(w) in seen:
                continue
            seen.add(id(w))
            try:
                sensitive = bool(renpy.is_sensitive(action))
            except Exception:
                sensitive = True
            screen = None
            try:
                if f.screen is not None:
                    screen = " ".join(f.screen.screen_name)
            except Exception:
                pass
            result.append({
                "text": _rmcp_plain(" ".join(_rmcp_widget_text(w)).strip()) or None,
                "screen": screen,
                "enabled": sensitive,
                "rect": [f.x, f.y, f.w, f.h],
                "_widget": w,
            })
        for i, b in enumerate(result):
            b["index"] = i
        return result

    def _rmcp_dialogue():
        screen = _rmcp_screen("say")
        if screen is not None:
            scope = _rmcp_scope(screen)
            return {"who": _rmcp_plain(scope.get("who")), "what": _rmcp_plain(scope.get("what")), "nvl": False}
        screen = _rmcp_screen("nvl")
        if screen is not None:
            dialogue = _rmcp_scope(screen).get("dialogue") or []
            if dialogue:
                last = dialogue[-1]
                return {
                    "who": _rmcp_plain(getattr(last, "who", None)),
                    "what": _rmcp_plain(getattr(last, "what", None)),
                    "nvl": True,
                    "page": [{"who": _rmcp_plain(getattr(d, "who", None)), "what": _rmcp_plain(getattr(d, "what", None))} for d in dialogue],
                }
        return None

    def _rmcp_kind(mode, menu, input_screen, dialogue, main_menu):
        if main_menu:
            return "main_menu"
        if menu is not None:
            return "menu"
        if input_screen is not None:
            return "input"
        if mode in ("say", "nvl") or (dialogue is not None and mode not in ("with", "pause")):
            return "say"
        if mode in ("with", "pause"):
            return mode
        if mode in ("screen", "imagemap"):
            return "screen"
        return mode or "unknown"

    def _rmcp_location():
        try:
            fn, line = renpy.get_filename_line()
            return "%s:%s" % (fn, line)
        except Exception:
            return None

    def _rmcp_state(args=None):
        args = args or {}
        rt = _rmcp_rt
        try:
            mode = renpy.get_mode()
        except Exception:
            mode = None
        main_menu = bool(getattr(store, "main_menu", False))
        menu, _items = _rmcp_menu_items()
        input_screen, input_widget = _rmcp_input_widget()
        dialogue = _rmcp_dialogue()
        state = {
            "kind": _rmcp_kind(mode, menu, input_screen, dialogue, main_menu),
            "mode": mode,
            "label": rt.current_label,
            "location": _rmcp_location(),
            "main_menu": main_menu,
            "dialogue": dialogue,
            "menu": menu,
            "screens": _rmcp_shown_screens(),
            "interaction": rt.interact_seq,
            "error_count": rt.error_seq,
            "transcript_seq": rt.transcript_seq,
        }
        if input_screen is not None:
            scope = _rmcp_scope(input_screen)
            state["input"] = {
                "prompt": _rmcp_plain(scope.get("prompt")),
                "value": getattr(input_widget, "content", None),
            }
        if rt.errors:
            last = rt.errors[-1]
            state["last_error"] = {"seq": last["seq"], "message": last["message"], "label": last["label"]}
        if args.get("buttons"):
            state["buttons"] = [dict((k, v) for k, v in b.items() if k != "_widget") for b in _rmcp_buttons()]
        return state

    # ------------------------------------------------------------------
    # Commands (main thread). A command returns a dict, or _RMCPEnd to end
    # the current interaction with a value.

    class _RMCPEnd(object):
        def __init__(self, value, result):
            self.value = value
            self.result = result

    def _rmcp_cmd_state(args):
        return _rmcp_state(args)

    def _rmcp_cmd_advance(args):
        st = _rmcp_state()
        if st["kind"] in ("menu", "input", "main_menu"):
            raise Exception("cannot advance: the game is waiting on a %s (use choose / input / start_game)" % st["kind"])
        if st["kind"] == "screen":
            raise Exception("cannot advance: a screen is waiting for input (use buttons / click)")
        _rmcp_log("advance")
        return _RMCPEnd(True, {"advanced": True})

    def _rmcp_cmd_choose(args):
        menu, items = _rmcp_menu_items()
        if menu is None:
            raise Exception("no menu is being shown")
        index = args.get("index")
        text = args.get("text")
        if index is None and text is not None:
            wanted = text.strip().lower()
            for m in menu:
                if (m["text"] or "").strip().lower() == wanted:
                    index = m["index"]
                    break
            if index is None:
                for m in menu:
                    if wanted in (m["text"] or "").lower():
                        index = m["index"]
                        break
        if index is None or not (0 <= int(index) < len(items)):
            raise Exception("no such choice: index=%r text=%r (choices: %r)" % (index, text, [m["text"] for m in menu]))
        index = int(index)
        if not menu[index]["enabled"]:
            raise Exception("choice %d is disabled" % index)
        _rmcp_log("choice", index=index, text=menu[index]["text"])
        value = renpy.run(items[index].action)
        if value is None:
            return {"chosen": menu[index]}
        return _RMCPEnd(value, {"chosen": menu[index]})

    def _rmcp_cmd_input(args):
        screen, widget = _rmcp_input_widget()
        if screen is None:
            raise Exception("no input is being shown")
        text = args.get("text", "")
        _rmcp_log("input", text=text)
        return _RMCPEnd(text, {"entered": text})

    def _rmcp_cmd_buttons(args):
        return {"buttons": [dict((k, v) for k, v in b.items() if k != "_widget") for b in _rmcp_buttons()]}

    def _rmcp_cmd_click(args):
        buttons = _rmcp_buttons()
        index = args.get("index")
        text = args.get("text")
        target = None
        if index is not None:
            if 0 <= int(index) < len(buttons):
                target = buttons[int(index)]
        elif text is not None:
            wanted = text.strip().lower()
            for b in buttons:
                if (b["text"] or "").strip().lower() == wanted:
                    target = b
                    break
            if target is None:
                for b in buttons:
                    if wanted in (b["text"] or "").lower():
                        target = b
                        break
        if target is None:
            raise Exception("no such button: index=%r text=%r (buttons: %r)" % (index, text, [b["text"] for b in buttons]))
        if not target["enabled"]:
            raise Exception("button %r is disabled" % target["text"])
        info = dict((k, v) for k, v in target.items() if k != "_widget")
        _rmcp_log("click", text=info["text"], screen=info["screen"])
        value = renpy.run(target["_widget"].action)
        if value is None:
            return {"clicked": info}
        return _RMCPEnd(value, {"clicked": info})

    def _rmcp_cmd_start_game(args):
        label = args.get("label") or "start"
        _rmcp_log("start_game", target=label)
        if getattr(store, "main_menu", False):
            renpy.run(Start(label))
        else:
            renpy.jump(label)
        return {"started": label}

    def _rmcp_cmd_jump(args):
        label = args["label"]
        if not renpy.has_label(label):
            raise Exception("no such label: %r" % label)
        _rmcp_log("jump", target=label)
        if getattr(store, "main_menu", False):
            renpy.jump_out_of_context(label)
        renpy.jump(label)

    def _rmcp_cmd_rollback(args):
        steps = int(args.get("steps", 1))
        _rmcp_log("rollback", steps=steps)
        renpy.rollback(force=True, checkpoints=steps)
        return {"rolled_back": False, "note": "nothing to roll back to"}

    def _rmcp_cmd_save(args):
        slot = args.get("slot") or "renpy-mcp"
        try:
            renpy.take_screenshot()
        except Exception:
            pass
        renpy.save(slot, extra_info=args.get("note", "renpy-mcp"))
        return {"saved": slot}

    def _rmcp_cmd_load(args):
        slot = args["slot"]
        if not renpy.can_load(slot):
            raise Exception("no save in slot %r" % slot)
        _rmcp_log("load", slot=slot)
        renpy.load(slot)

    def _rmcp_cmd_delete_save(args):
        renpy.unlink_save(args["slot"])
        return {"deleted": args["slot"]}

    def _rmcp_cmd_list_saves(args):
        out = []
        try:
            for name, extra, screenshot, mtime in renpy.list_saved_games(regexp=args.get("regexp", r"."), fast=False):
                out.append({"slot": name, "note": extra, "mtime": mtime})
        except Exception:
            for name in renpy.list_saved_games(regexp=args.get("regexp", r"."), fast=True):
                out.append({"slot": name})
        return {"saves": out}

    def _rmcp_cmd_get_var(args):
        names = args.get("names") or [args["name"]]
        out = {}
        for n in names:
            try:
                out[n] = _rmcp_jsonable(renpy.python.py_eval(n))
            except Exception as e:
                out[n] = {"error": "%s: %s" % (type(e).__name__, e)}
        return {"values": out}

    def _rmcp_cmd_set_var(args):
        name = args["name"]
        store.__dict__["_rmcp_tmp_value"] = args.get("value")
        try:
            renpy.python.py_exec("%s = _rmcp_tmp_value" % name)
        finally:
            store.__dict__.pop("_rmcp_tmp_value", None)
        return {"name": name, "value": _rmcp_jsonable(renpy.python.py_eval(name))}

    def _rmcp_cmd_eval(args):
        return {"value": _rmcp_jsonable(renpy.python.py_eval(args["expr"]))}

    def _rmcp_cmd_exec(args):
        renpy.python.py_exec(args["code"])
        return {"ok": True}

    def _rmcp_cmd_store(args):
        """Snapshot of game variables (store), skipping Ren'Py internals."""
        prefix = args.get("prefix") or ""
        out = {}
        skip_types = (_rmcp_types.FunctionType, _rmcp_types.ModuleType, type)
        for k, v in list(store.__dict__.items()):
            if k.startswith("_") or not k.startswith(prefix):
                continue
            if isinstance(v, skip_types) or callable(v):
                continue
            mod = getattr(type(v), "__module__", "") or ""
            if mod.startswith("renpy.") and not isinstance(v, (_rmcp_b.list, _rmcp_b.dict, _rmcp_b.set)):
                continue
            out[k] = _rmcp_jsonable(v)
        return {"variables": out}

    def _rmcp_cmd_screenshot(args):
        import base64
        w = int(args.get("width") or renpy.config.screen_width)
        h = int(args.get("height") or renpy.config.screen_height)
        data = renpy.screenshot_to_bytes((w, h))
        return {"png_base64": base64.b64encode(data).decode("ascii"), "width": w, "height": h}

    def _rmcp_cmd_labels(args):
        rt = _rmcp_rt
        include_internal = bool(args.get("include_internal"))
        labels = sorted(l for l in renpy.get_all_labels() if include_internal or not l.startswith("_"))
        seen_ever = [l for l in labels if renpy.seen_label(l)]
        session = [l for l in labels if l in rt.visited]
        return {
            "labels": labels,
            "visited_this_session": session,
            "seen_ever": seen_ever,
            "unvisited": [l for l in labels if l not in rt.visited],
            "coverage": (float(len(session)) / len(labels)) if labels else 1.0,
            "current": rt.current_label,
        }

    def _rmcp_cmd_transcript(args):
        since = int(args.get("since", 0))
        limit = int(args.get("limit", 200))
        items = [t for t in _rmcp_rt.transcript if t["seq"] > since]
        return {"entries": items[-limit:], "last_seq": _rmcp_rt.transcript_seq}

    def _rmcp_cmd_errors(args):
        since = int(args.get("since", 0))
        return {"errors": [e for e in _rmcp_rt.errors if e["seq"] > since], "last_seq": _rmcp_rt.error_seq}

    def _rmcp_cmd_info(args):
        return {
            "bridge_version": _rmcp_rt.version,
            "renpy_version": renpy.version_only,
            "game_name": getattr(renpy.config, "name", None),
            "game_version": getattr(renpy.config, "version", None),
            "screen_size": [renpy.config.screen_width, renpy.config.screen_height],
            "fast": _rmcp_rt.fast,
            "on_error": _rmcp_rt.on_error,
            "python": _rmcp_sys.version.split()[0],
        }

    def _rmcp_cmd_set_options(args):
        rt = _rmcp_rt
        if "on_error" in args:
            rt.on_error = args["on_error"]
        if "fast" in args:
            rt.fast = bool(args["fast"])
            try:
                _preferences.text_cps = 0 if rt.fast else renpy.config.default_text_cps or 0
                _preferences.transitions = 0 if rt.fast else 2
            except Exception:
                pass
        return {"fast": rt.fast, "on_error": rt.on_error}

    def _rmcp_cmd_quit(args):
        renpy.quit()

    _rmcp_commands = {
        "state": _rmcp_cmd_state,
        "advance": _rmcp_cmd_advance,
        "choose": _rmcp_cmd_choose,
        "input": _rmcp_cmd_input,
        "buttons": _rmcp_cmd_buttons,
        "click": _rmcp_cmd_click,
        "start_game": _rmcp_cmd_start_game,
        "jump": _rmcp_cmd_jump,
        "rollback": _rmcp_cmd_rollback,
        "save": _rmcp_cmd_save,
        "load": _rmcp_cmd_load,
        "list_saves": _rmcp_cmd_list_saves,
        "delete_save": _rmcp_cmd_delete_save,
        "get_var": _rmcp_cmd_get_var,
        "set_var": _rmcp_cmd_set_var,
        "eval": _rmcp_cmd_eval,
        "exec": _rmcp_cmd_exec,
        "store": _rmcp_cmd_store,
        "screenshot": _rmcp_cmd_screenshot,
        "labels": _rmcp_cmd_labels,
        "transcript": _rmcp_cmd_transcript,
        "errors": _rmcp_cmd_errors,
        "info": _rmcp_cmd_info,
        "set_options": _rmcp_cmd_set_options,
        "quit": _rmcp_cmd_quit,
    }

    # Commands that move the game forward. After one of these the bridge waits
    # until the game settles on something that needs a decision before replying.
    _rmcp_progress_commands = set(["advance", "choose", "input", "click", "start_game", "jump", "rollback", "load"])


init 999 python:

    def _rmcp_install_hooks():
        if getattr(_rmcp_rt, "hooks_installed", False):
            return
        _rmcp_rt.hooks_installed = True
        if hasattr(config, "label_callbacks"):
            config.label_callbacks.append(_rmcp_label_callback)
        else:
            old = config.label_callback

            def chained(name, abnormal):
                _rmcp_label_callback(name, abnormal)
                if old is not None:
                    old(name, abnormal)
            config.label_callback = chained
        config.start_interact_callbacks.append(_rmcp_start_interact)
        config.all_character_callbacks.append(_rmcp_character_callback)
        config.exception_handler = _rmcp_exception_handler

    if _rmcp_rt.enabled:
        _rmcp_install_hooks()


init 999 python hide:
    if _rmcp_rt.enabled and _rmcp_rt.server is None:
        import json
        import socket
        import threading
        import time

        rt = _rmcp_rt
        port = int(_rmcp_os.environ["RENPY_MCP_PORT"])
        token = _rmcp_os.environ["RENPY_MCP_TOKEN"]

        try:
            control_exceptions = tuple(renpy.game.CONTROL_EXCEPTIONS)
        except Exception:
            control_exceptions = ()
        control_exceptions = control_exceptions + (
            renpy.display.core.EndInteraction,
            renpy.game.JumpException,
            renpy.game.JumpOutException,
            renpy.game.FullRestartException,
            renpy.game.UtterRestartException,
            renpy.game.QuitException,
        )

        class Request(object):
            def __init__(self, cmd, args):
                self.cmd = cmd
                self.args = args
                self.event = threading.Event()
                self.reply = None

        def run_on_main(req):
            # Runs inside the current Ren'Py interaction.
            handler = _rmcp_commands.get(req.cmd)
            if handler is None:
                req.reply = {"ok": False, "error": "unknown command %r" % req.cmd}
                req.event.set()
                return None
            try:
                rv = handler(req.args)
            except BaseException as e:
                if isinstance(e, control_exceptions) or not isinstance(e, Exception):
                    # Jump / load / rollback / restart: Ren'Py uses exceptions
                    # (some derived from BaseException) to move the game on.
                    req.reply = {"ok": True, "result": {"control_transfer": True}}
                    req.event.set()
                    raise
                import traceback
                req.reply = {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "traceback": traceback.format_exc()}
                req.event.set()
                return None
            if isinstance(rv, _RMCPEnd):
                req.reply = {"ok": True, "result": rv.result}
                req.event.set()
                return rv.value
            req.reply = {"ok": True, "result": rv if rv is not None else {}}
            req.event.set()
            return None

        def submit(cmd, args, timeout):
            deadline = time.time() + timeout
            while renpy.game.context().init_phase:
                if time.time() > deadline:
                    return {"ok": False, "error": "game is still initializing"}
                time.sleep(0.05)
            req = Request(cmd, args)
            renpy.invoke_in_main_thread(run_on_main, req)
            if not req.event.wait(timeout):
                return {"ok": False, "error": "timed out after %.1fs waiting for the game's main thread (is it inside an interaction?)" % timeout}
            return req.reply

        stable_kinds = ("say", "menu", "input", "screen", "main_menu", "pause")

        def settle(timeout, state_args=None):
            """Poll until the game waits on something that needs a decision."""
            deadline = time.time() + timeout
            reply = None
            while True:
                remaining = max(0.5, deadline - time.time())
                reply = submit("state", state_args or {}, remaining)
                if reply.get("ok") and reply["result"].get("kind") in stable_kinds:
                    reply["result"]["settled"] = True
                    return reply["result"]
                if time.time() >= deadline:
                    if reply.get("ok"):
                        reply["result"]["settled"] = False
                        return reply["result"]
                    return {"settled": False, "error": reply.get("error")}
                time.sleep(0.05)

        def handle(msg):
            if msg.get("token") != token:
                return {"ok": False, "error": "bad token"}
            cmd = msg.get("cmd")
            args = msg.get("args") or {}
            timeout = float(args.get("timeout", 10.0))
            if cmd == "ping":
                return {"ok": True, "result": {"pong": True, "init_phase": bool(renpy.game.context().init_phase)}}
            if cmd == "state" and args.get("settle"):
                return {"ok": True, "result": settle(timeout, args)}
            before = rt.transcript_seq
            reply = submit(cmd, args, timeout)
            if reply.get("ok") and cmd in _rmcp_progress_commands and args.get("wait", True):
                reply["result"]["state"] = settle(timeout)
                reply["result"]["new_transcript"] = [t for t in list(rt.transcript) if t["seq"] > before]
            return reply

        def serve_client(conn):
            f = conn.makefile("rb")
            try:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except Exception as e:
                        reply = {"ok": False, "error": "bad json: %s" % e}
                        msg = {}
                    else:
                        try:
                            reply = handle(msg)
                        except Exception as e:
                            reply = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
                    reply["id"] = msg.get("id")
                    data = json.dumps(reply, default=lambda o: "<%s>" % type(o).__name__) + "\n"
                    conn.sendall(data.encode("utf-8"))
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        def listen():
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", port))
            srv.listen(4)
            while True:
                conn, _addr = srv.accept()
                t = threading.Thread(target=serve_client, args=(conn,))
                t.daemon = True
                t.start()

        thread = threading.Thread(target=listen, name="renpy-mcp-bridge")
        thread.daemon = True
        thread.start()
        rt.server = thread
