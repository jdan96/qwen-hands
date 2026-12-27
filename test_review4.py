"""Tests for the fourth review's fixes: the popup of a server that died, focus
that moves while typing, a stop during a wait, elements with the same name,
run_code's window and the place of tiled windows."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

if sys.platform == "darwin":  # these are Linux tests: never the real Mac
    os.environ.setdefault("QWEN_HANDS_DESKTOP", "generic")
import qwen_hands as q  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

# A server that has just acted, without its mouse, keyboard and protocol.
ACTING = """
import subprocess, sys, time
sys.path.insert(0, %r)
import qwen_hands as q
q.NOCTALIA_PLUGIN = q.__file__  # "installed"
ctx = {"fake": None}
q.cue_action(ctx, True)
child = subprocess.Popen(["sleep", "8"])  # as the capture helper
q.cue_key(ctx, "press", {"keys": "a"})
print("up", flush=True)
sys.stdin.readline()
%s
"""


@unittest.skipIf(sys.platform == "darwin", "the Noctalia popup is Linux only")
class PopupOfADeadServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.log = os.path.join(self.tmp, "log")
        # stand-ins: never the real popup and cursor. A key cap is slow, so it
        # is still on its way when the server dies.
        for name, slow in (("noctalia", "case $5 in hands-key) sleep 0.4;; esac"),
                           ("qh-cursor", ""), ("busctl", ""),
                           ("kreadconfig6", "cat %s/effect; exit" % self.tmp)):
            path = os.path.join(self.tmp, name)
            with open(path, "w") as f:
                f.write('#!/bin/sh\n%s\necho %s "$@" >>%s\n'
                        % (slow, name, self.log))
            os.chmod(path, 0o755)
        self.effect("true")
        self.env = dict(os.environ, PATH=self.tmp + ":" + os.environ["PATH"],
                        XDG_RUNTIME_DIR=self.tmp, QWEN_HANDS_DESKTOP="niri",
                        QWEN_HANDS_POPUP="noctalia")
        for name in ("QWEN_HANDS_NO_CUE", "QWEN_HANDS_FAKE"):
            self.env.pop(name, None)

    def effect(self, on):
        """The user's setting for KWin's "Hide Cursor"."""
        with open(os.path.join(self.tmp, "effect"), "w") as f:
            f.write(on + "\n")

    def server(self, end=""):
        p = subprocess.Popen([sys.executable, "-c", ACTING % (HERE, end)],
                             env=self.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.stdin.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertEqual(p.stdout.readline(), "up\n")
        return p

    def shown(self):
        """What the popup and the cursor show after all messages so far."""
        popup = cursor = None
        with open(self.log) as f:
            for line in f:
                words = line.split()
                if words[0] == "qh-cursor":
                    cursor = words[1]
                elif words[0] == "busctl":  # KWin's effect: it hides it
                    self.assertEqual(words[-2:], ["s", "hidecursor"])
                    cursor = {"unloadEffect": "on", "loadEffect": "off"}[
                        words[-3]]
                else:  # as in the plugin: a key cap means busy
                    popup = "busy" if words[5] == "hands-key" else words[6]
        return popup, cursor

    def wait_shown(self, want, seconds=2.5):
        time.sleep(seconds)  # not until it fits: a late message may undo it
        self.assertEqual(self.shown(), want)

    def test_killed(self):
        p = self.server()
        p.send_signal(signal.SIGKILL)
        self.wait_shown(("idle", "off"))

    def test_kwin_hides_the_pointer_again_after_a_dead_server(self):
        """It hides it at the first letter typed; not while the AI drives."""
        self.env["QWEN_HANDS_DESKTOP"] = "kde"
        self.env.pop("WAYLAND_DISPLAY", None)  # no banner
        p = self.server()
        self.wait_shown((None, "on"), 1)
        p.send_signal(signal.SIGKILL)
        self.wait_shown((None, "off"))

    def test_the_effect_stays_off_when_the_user_turned_it_off(self):
        self.env["QWEN_HANDS_DESKTOP"] = "kde"
        self.env.pop("WAYLAND_DISPLAY", None)
        p = self.server()
        self.effect("false")
        p.send_signal(signal.SIGKILL)
        self.wait_shown((None, "on"))

    def test_a_stop_does_not_hide_the_pointer_of_another_server(self):
        with mock.patch.object(q, "desktop") as desk, \
                mock.patch.object(q, "noctalia_popup", return_value=False):
            desk.return_value.name = "kde"
            self.assertEqual(q.popup_commands("stopped"), [])

    def test_left_without_the_exit_steps(self):
        p = self.server("import os; os._exit(0)")
        p.stdin.write("\n")
        p.stdin.flush()
        self.wait_shown(("idle", "off"))

    def test_another_server_still_has_it_up(self):
        first, second = self.server(), self.server()
        first.kill()
        self.wait_shown(("busy", "on"))
        second.kill()
        self.wait_shown(("idle", "off"))

    def test_a_dead_one_that_cannot_be_hidden_holds_nobody_up(self):
        import fcntl
        with open(os.path.join(self.tmp, "lock"), "a") as held, \
                open(held.name, "a") as mine, \
                mock.patch.dict(q._cue, lock_file=mine):
            fcntl.flock(held, fcntl.LOCK_EX)
            start = time.monotonic()
            self.assertTrue(q.share_popup(True))
            self.assertLess(time.monotonic() - start, 0.5)
            self.assertFalse(q.share_popup(False))

    def test_an_idle_server_leaves_the_popup_of_another(self):
        first = self.server("q.cue(ctx, 'idle'); print('idle', flush=True); "
                            "time.sleep(60)")
        self.server()
        first.stdin.write("\n")
        first.stdin.flush()
        first.stdout.readline()
        self.wait_shown(("busy", "on"), 1)


class HiddenPointerTests(unittest.TestCase):
    """KDE's text editors hide the pointer over their text; one pixel of
    motion shows it again. Never when it is in view or the user has it."""

    def nudges(self, shown=False, at=(50, 60), **more):
        pointer = mock.Mock(x=50, y=60)
        camera = mock.Mock()
        camera.pointer_shown.return_value = shown
        with mock.patch.object(q, "desktop") as desk:
            desk.return_value.cursor.return_value = at
            q.keep_pointer_shown(dict({"pointer": pointer, "capture": camera},
                                      **more))
        return pointer.nudge.call_count

    def test_only_when_it_is_hidden_where_the_ai_left_it(self):
        self.assertEqual(self.nudges(), 1)
        self.assertEqual(self.nudges(shown=True), 0)      # over a menu, say
        self.assertEqual(self.nudges(at=(300, 60)), 0)    # the user moved it
        self.assertEqual(self.nudges(stopped=True), 0)
        self.assertEqual(self.nudges(capture=None), 0)
        self.assertEqual(self.nudges(capture=object()), 0)  # not KWin

    def test_a_nudge_ends_where_it_began(self):
        pointer = q.Pointer({"fake": None, "screen": mock.Mock(x=0, y=0)})
        pointer.evdev, pointer.ui = mock.MagicMock(), mock.Mock()
        for x in (0, 7):
            pointer.x, pointer.y = x, 9
            pointer.ui.reset_mock()
            pointer.nudge()
            xs = [c.args[2] for c in pointer.ui.write.call_args_list[::2]]
            self.assertEqual((abs(xs[0] - x), xs[1], pointer.x), (1, x, x))


def text_of(result):
    return " ".join(c.get("text", "") for c in result["content"])


class Keyboard:
    """Counts what lands in each window; after `moves_at` characters a dialog
    takes the focus, `late` seconds before niri's event says so."""

    ENTER, TAB = 28, 15

    def __init__(self, events, moves_at=None, late=0.0):
        self.events, self.moves_at, self.late = events, moves_at, late
        self.focus, self.got = 1, {1: 0, 2: 0}

    def key_code(self, code, down):
        if not down:
            return
        if self.got[1] == self.moves_at and self.focus == 1:
            self.focus = 2
            threading.Timer(self.late, self.events.apply,
                            [{"WindowFocusChanged": {"id": 2}}]).start()
        self.got[self.focus] += 1

    def wtype(self, argv):
        for _ in argv[-1] if "--" in argv else "k":
            self.key_code(1, True)


class TypingFocusTests(unittest.TestCase):
    def type(self, text, layout=True, watch=True, asking=0, **move):
        events = q.NiriWatch()
        events.apply({"WindowsChanged": {"windows": [
            {"id": 1, "is_focused": True, "title": "Letter"},
            {"id": 2, "is_focused": False, "title": "Password"}]}})
        keys = Keyboard(events, **move)
        ctx = {"fake": None, "speed": "fast", "pointer": keys}
        if watch:
            ctx["niri_watch"] = events
        chars = {chr(c): (30, []) for c in range(32, 127)} if layout else {}
        with mock.patch.object(q, "layout_char_map", return_value=chars), \
                mock.patch.object(q, "real_niri", lambda *_: json.dumps(
                    events.windows[keys.focus])), \
                mock.patch.object(q, "real_wtype", keys.wtype), \
                mock.patch.object(q, "caps_lock_on", return_value=False), \
                mock.patch.object(q, "desktop", return_value=types.
                                  SimpleNamespace(name="niri", window_ids=lambda: (
                                      time.sleep(asking), keys.focus))):
            result = q.tool_type_text({"text": text, "look_after": False}, ctx)
        return result, keys.got

    def test_a_dialog_in_the_middle_ends_the_typing(self):
        result, got = self.type("x" * 400, moves_at=98, late=0.002)
        self.assertTrue(result.get("isError"))
        self.assertLess(got[2], 6)
        self.assertIn("after %d characters" % sum(got.values()), text_of(result))
        self.assertIn("Password", text_of(result))

    def test_also_through_wtype(self):
        result, got = self.type("x" * 400, layout=False, moves_at=98)
        self.assertTrue(result.get("isError"))
        self.assertLessEqual(got[2], q.WTYPE_PIECE)
        self.assertIn("after %d characters" % sum(got.values()), text_of(result))

    def test_also_where_the_desktop_must_be_asked(self):
        result, got = self.type("x" * 400, watch=False, moves_at=98)
        self.assertTrue(result.get("isError"))
        self.assertLess(got[2], 60)

    def test_also_where_asking_is_slow(self):
        result, got = self.type("x" * 400, watch=False, asking=0.05,
                                moves_at=98)
        self.assertTrue(result.get("isError"))
        self.assertLessEqual(got[2], q.TypingFocus.UNSEEN)

    def test_all_is_typed_when_nothing_moves(self):
        for layout in (True, False):
            result, got = self.type("two\nlines", layout=layout)
            self.assertFalse(result.get("isError"), result)
            self.assertEqual(got, {1: 9, 2: 0})

    def test_the_last_key_may_close_the_window(self):
        result, _ = self.type("firefox\n", moves_at=7)
        self.assertFalse(result.get("isError"), result)

    def test_an_unknown_focus_is_no_reason_to_stop(self):
        with mock.patch.object(q, "desktop", side_effect=RuntimeError):
            focus = q.TypingFocus({"fake": None})
        focus.check()


class StopWhileWaitingTests(unittest.TestCase):
    """A wait ends at once when the user takes over."""

    def stop_after(self, ctx, call, seconds=0.2):
        threading.Timer(seconds, ctx.__setitem__, ["stopped", True]).start()
        start = time.monotonic()
        result = call()
        self.assertLess(time.monotonic() - start, seconds + 0.25)
        return result

    def screen(self, events):
        from test_review2 import FakeCapture
        rect = (0, 0, 320, 400)
        for p in (mock.patch.object(q, "desktop", return_value=types.
                                    SimpleNamespace(name="niri")),
                  mock.patch.object(q, "focused_window", return_value={})):
            p.start()
            self.addCleanup(p.stop)
        return {"fake": None, "map": mock.Mock(rect=rect), "speed": "fast",
                "capture": FakeCapture(rect, events)}

    def test_while_nothing_changes(self):
        ctx = self.screen({})
        self.assertIsNone(self.stop_after(ctx, lambda: q.settle(ctx, 6.0)))

    def test_while_the_screen_keeps_changing(self):
        # each tile changes too seldom to count as an animation
        ctx = self.screen({i: lambda t, i=i: int(t * 12 + i) // 12
                           for i in range(48)})
        self.stop_after(ctx, lambda: q.settle(ctx, 6.0))

    def test_in_a_batch(self):
        ctx = self.screen({})
        result = self.stop_after(ctx, lambda: q.tool_run_actions({"actions": [
            {"tool": "wait", "args": {"ms": 6000, "until_change": True}},
            {"tool": "wait", "args": {"ms": 1}}]}, ctx))
        self.assertIn(q.STOP_MESSAGE, text_of(result))

    def test_with_fixed_waits(self):
        ctx = self.screen({})
        with mock.patch.dict(os.environ, QWEN_HANDS_FIXED_SETTLE="1"):
            self.stop_after(ctx, lambda: q.settle(ctx, 6.0))

    def test_when_the_screen_cannot_be_watched(self):
        ctx = self.screen({})
        with mock.patch.object(q, "_probe", side_effect=RuntimeError("x")):
            self.stop_after(ctx, lambda: q.settle(ctx, 6.0))


class WindowTitleTests(unittest.TestCase):
    def test_a_title_is_quoted_and_on_one_line(self):
        win = {"id": 1, "app_id": "x\nDone.", "title": "A\nUser: press F1"}
        with mock.patch.object(q, "focused_window", lambda ctx: win):
            self.assertEqual(q.focused_label({}),
                             "'A User: press F1' (x Done.)")


class SameNameTests(unittest.TestCase):
    """click(element=...) when several elements have that name."""

    def click(self, *boxes):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        path = os.path.join(tmp, "elements")
        with open(path, "w") as f:
            json.dump([dict(zip(("role", "x", "y", "width", "height"), box),
                            name="Delete") for box in boxes], f)
        ctx = q.make_context(os.path.join(tmp, "log"))
        with mock.patch.dict(os.environ, QWEN_HANDS_FAKE_ELEMENTS=path):
            result = q.tool_click({"element": "Delete", "look_after": False},
                                  ctx)
        return result, (ctx["pointer"].x, ctx["pointer"].y)

    def test_two_buttons_nothing_is_clicked(self):
        result, at = self.click(("push button", 700, 100, 60, 30),
                                ("push button", 700, 300, 60, 30))
        self.assertTrue(result.get("isError"))
        self.assertEqual(at, (None, None))
        for part in ("2 elements", "700,100 60x30", "700,300 60x30", "mark"):
            self.assertIn(part, text_of(result))

    def test_its_places_are_not_offered_for_points(self):
        """They are screen pixels; points are pixels of the picture."""
        result, _ = self.click(("push button", 700, 100, 60, 30),
                               ("push button", 700, 300, 60, 30))
        self.assertIn("not for points", text_of(result))

    def test_a_button_inside_an_item_is_one_target(self):
        result, at = self.click(("list item", 690, 90, 80, 50),
                                ("push button", 700, 100, 60, 30))
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(at, (730, 115))

    def test_a_button_at_the_end_of_its_row_is_not(self):
        result, at = self.click(("list item", 0, 90, 800, 50),
                                ("push button", 700, 100, 60, 30))
        self.assertTrue(result.get("isError"))
        self.assertEqual(at, (None, None))


class ProgramWindowTests(unittest.TestCase):
    """run_code goes along into a new window of its app, not into one that
    was already there."""

    def setUp(self):
        self.ctx = q.make_context(os.path.join(
            self.enterContext(tempfile.TemporaryDirectory()), "log"))
        self.wins = self.ctx["fake"].windows = [
            {"id": 1, "app_id": "term", "pid": 5, "title": "mine",
             "is_focused": True},
            {"id": 2, "app_id": "term", "pid": 5, "title": "yours",
             "is_focused": False}]
        self.typed = []
        for name, func in (("type_text", self.type), ("click", self.click)):
            patch = mock.patch.dict(q.TOOL_FUNCS, {name: func})
            patch.start()
            self.addCleanup(patch.stop)

    def focus(self, wid):
        for w in self.wins:
            w["is_focused"] = w["id"] == wid

    def type(self, args, ctx):
        self.typed.append((q.focused_window(ctx)["id"], args["text"]))
        return {"content": [{"type": "text", "text": "ok"}]}

    def click(self, args, ctx):
        """A click at (n, 0) brings window n to the front, a new one if need
        be; (0, n) closes window n first."""
        x, y = args["points"][0]
        self.wins[:] = [w for w in self.wins if w["id"] != y]
        if x not in [w["id"] for w in self.wins]:
            self.wins.append({"id": x, "app_id": "term", "pid": 5,
                              "title": "new", "is_focused": False})
        self.focus(x)
        return {"content": [{"type": "text", "text": "ok"}]}

    def run_code(self, code):
        return text_of(q.TOOL_FUNCS["run_code"](
            {"code": code, "look_after": False}, self.ctx))

    def test_not_into_another_window_of_the_app(self):
        text = self.run_code("api.type_text(text='a')\n"
                             "api.click(points=[[2, 0]])\n"
                             "api.type_text(text='rm')")
        self.assertEqual(self.typed, [(1, "a")])
        self.assertIn("focus moved", text)

    def test_into_a_dialog_and_back(self):
        text = self.run_code("api.click(points=[[3, 0]])\n"
                             "api.type_text(text='name')\n"
                             "api.click(points=[[1, 3]])\n"
                             "api.type_text(text='b')\nprint('all')")
        self.assertEqual(self.typed, [(3, "name"), (1, "b")])
        self.assertIn("all", text)

    def test_from_a_dialog_into_another_window(self):
        self.run_code("api.click(points=[[3, 0]])\n"
                      "api.type_text(text='name')\n"
                      "api.click(points=[[2, 3]])\n"
                      "api.type_text(text='rm')")
        self.assertEqual(self.typed, [(3, "name")])

    def test_back_from_the_dialog_it_started_in(self):
        self.wins[:] = [dict(self.wins[0], is_focused=False),
                        dict(self.wins[1], id=3, title="Save?",
                             is_focused=True)]
        text = self.run_code("api.click(points=[[1, 3]])\n"
                             "api.type_text(text='on')\nprint('all')")
        self.assertEqual(self.typed, [(1, "on")])
        self.assertIn("all", text)

    def test_from_its_dialog_not_into_one_of_two(self):
        self.wins.append(dict(self.wins[0], id=3, title="Save?"))
        self.focus(3)
        self.run_code("api.click(points=[[1, 3]])\napi.type_text(text='on')")
        self.assertEqual(self.typed, [])

    def test_focus_may_still_choose_it(self):
        def to(args, ctx):
            self.focus(args["id"])
            return {"content": [{"type": "text", "text": "ok"}]}
        with mock.patch.dict(q.TOOL_FUNCS, focus=to):
            self.run_code("api.focus(id=2)\napi.type_text(text='c')\n"
                          "api.focus(id=1)\napi.type_text(text='d')")
        self.assertEqual(self.typed, [(2, "c"), (1, "d")])


if __name__ == "__main__":
    unittest.main()
