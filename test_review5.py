"""Tests for the fifth review's fixes: nothing goes out after a stop, a drag
is called off, a dead stop watcher, a focus guard that a second try cannot
pass, who ended a program, and one AI at a time."""

import math
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

if sys.platform == "darwin":  # these are Linux tests: never the real Mac
    os.environ.setdefault("QWEN_HANDS_DESKTOP", "generic")
import qh_sandbox  # noqa: E402
import qwen_hands as q  # noqa: E402

CODES = types.SimpleNamespace(EV_KEY=1, EV_REL=2, EV_ABS=3, ABS_X=0, ABS_Y=1,
                              REL_WHEEL=8, BTN_LEFT=272, KEY_ENTER=28,
                              KEY_LEFTCTRL=29)
ESC, LEFT = 1, 272


class Device:
    """Stands in for the uinput device."""

    def __init__(self):
        self.sent = []

    def write(self, kind, code, value):
        if kind != CODES.EV_ABS:  # moving the pointer does nothing by itself
            self.sent.append((code, value))

    def syn(self):
        pass


def text_of(result):
    return result["content"][0]["text"]


class RealInput(unittest.TestCase):
    """The real Pointer on a stand-in device."""

    def setUp(self):
        self.ctx = {"fake": None, "stopped": False, "speed": "instant",
                    "map": types.SimpleNamespace(check=lambda x, y: (x, y)),
                    "screen": types.SimpleNamespace(layout=None, x=0, y=0)}
        self.pointer = self.ctx["pointer"] = q.Pointer(self.ctx)
        self.device = self.pointer.ui = Device()
        self.pointer.evdev = types.SimpleNamespace(ecodes=CODES)
        for name, value in (
                ("desktop", lambda: types.SimpleNamespace(name="niri")),
                ("layout_char_map", lambda ctx=None: {"a": (30, [])}),
                ("caps_lock_on", lambda: False),
                ("note_spots", lambda *a: None),
                ("focused_window", lambda ctx, fresh=False: {"id": 1,
                                                             "title": "A"})):
            patch = mock.patch.object(q, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def stop(self, *_, **__):
        self.ctx["stopped"] = True


class NothingAfterAStopTests(RealInput):
    def test_a_stop_while_press_changes_window(self):
        def focus(args, ctx):
            self.stop()
            return {"content": []}
        with mock.patch.object(q, "tool_focus", focus):
            r = q.TOOL_FUNCS["press"]({"keys": "ctrl+Return", "window": 2,
                                       "look_after": False}, self.ctx)
        self.assertEqual(text_of(r), q.STOP_MESSAGE)
        self.assertNotIn(1, [down for _, down in self.device.sent])

    def test_each_tool_refuses(self):
        self.stop()
        for tool, args in ((q.tool_press, {"keys": "Return"}),
                           (q.tool_scroll, {"x": 1, "y": 1, "amount": 3}),
                           (q.tool_drag, {"x1": 1, "y1": 1, "x2": 9, "y2": 9}),
                           (q.tool_type_text, {"text": "aaa"})):
            r = tool(dict(args, look_after=False), self.ctx)
            self.assertEqual(text_of(r), q.STOP_MESSAGE, tool)
        self.assertEqual(self.device.sent, [])

    def test_a_stop_between_the_modifier_and_the_key(self):
        write = self.device.write

        def stop_after_ctrl(kind, code, value):
            write(kind, code, value)
            if (code, value) == (CODES.KEY_LEFTCTRL, 1):
                self.stop()
        self.device.write = stop_after_ctrl
        r = q.tool_press({"keys": "ctrl+Return", "look_after": False}, self.ctx)
        self.assertEqual(text_of(r), q.STOP_MESSAGE)
        self.assertNotIn((CODES.KEY_ENTER, 1), self.device.sent)
        self.assertEqual(self.device.sent[-1], (CODES.KEY_LEFTCTRL, 0))

    def test_buttons_and_keys_can_still_be_released(self):
        self.pointer.press("left")
        self.stop()
        self.pointer.release("left")
        self.pointer.key_code(30, False)
        self.assertEqual(self.device.sent, [(LEFT, 1), (LEFT, 0), (30, 0)])

    def test_caps_lock_comes_back_after_a_stop(self):
        strokes = mock.Mock(side_effect=self.stop)
        with mock.patch.object(q, "caps_lock_on", lambda: True), \
                mock.patch.object(q, "_type_strokes", strokes):
            q.tool_type_text({"text": "aa", "look_after": False}, self.ctx)
        self.assertEqual(self.device.sent, [(q.CAPS_LOCK, 1), (q.CAPS_LOCK, 0)] * 2)


class DragTests(RealInput):
    def drag(self, end):
        glides = []

        def glide(x, y, duration):
            glides.append(x)
            if len(glides) == 2:
                end()
        self.pointer.glide = glide
        return q.tool_drag({"x1": 0, "y1": 0, "x2": 90, "y2": 90,
                            "look_after": False}, self.ctx)

    def test_a_stop_calls_it_off_before_the_button_goes_up(self):
        r = self.drag(self.stop)
        self.assertEqual(text_of(r), q.STOP_MESSAGE)
        self.assertEqual(self.device.sent,
                         [(LEFT, 1), (ESC, 1), (ESC, 0), (LEFT, 0)])

    def test_the_button_goes_up_even_when_esc_fails(self):
        self.pointer.escape = mock.Mock(side_effect=OSError("gone"))
        self.drag(self.stop)
        self.assertEqual(self.device.sent, [(LEFT, 1), (LEFT, 0)])

    def test_a_drag_that_arrives_sends_no_esc(self):
        self.drag(lambda: None)
        self.assertEqual(self.device.sent, [(LEFT, 1), (LEFT, 0)])


class LoopTests(unittest.TestCase):
    """Before a long way the pointer shows the user where it is, when they
    want that: QWEN_HANDS_LOOP=1."""

    def setUp(self):
        self.assertFalse(q.LOOP)
        patch = mock.patch.object(q, "LOOP", True)
        patch.start()
        self.addCleanup(patch.stop)

    def go(self, to, start=(500, 500), cursor=None, down=None, s=0.05, **ctx):
        ctx = dict({"fake": None, "stopped": False,
                    "screen": types.SimpleNamespace(height=1080)}, **ctx)
        pointer = q.Pointer(ctx)
        pointer.x, pointer.y, pointer.down = start + (down,)
        path = []

        def move(x, y):
            pointer.x, pointer.y = x, y
            path.append((x, y))
        desk = types.SimpleNamespace()
        if cursor:
            desk.cursor = lambda: cursor
        with mock.patch.object(pointer, "move", move), \
                mock.patch.object(q, "desktop", return_value=desk), \
                mock.patch.object(q, "record_delay"), \
                mock.patch.object(q.time, "sleep"):
            pointer.glide(*to, s)
        self.assertEqual(path[-1], to)
        away = [math.dist(p, cursor or start) for p in path[:-1]]
        away = [a for a in away if a <= 2 * q.LOOP_R + 1]
        return len(away) > 20 and max(away) > 2 * q.LOOP_R - 2

    def test_before_a_long_way_only(self):
        self.assertTrue(self.go((900, 500)))
        self.assertFalse(self.go((600, 500)))
        self.assertFalse(self.go((900, 500), down="left"))  # not in a drag
        self.assertFalse(self.go((900, 500), s=0))          # speed instant
        with mock.patch.object(q, "LOOP", False):
            self.assertFalse(self.go((900, 500)))

    def test_where_the_user_left_the_pointer(self):
        self.assertTrue(self.go((900, 500), cursor=[100, 900], user_at=9))
        self.assertTrue(self.go((900, 500), start=(None, None),
                                cursor=[100, 900]))
        self.assertFalse(self.go((900, 500), start=(None, None)))


class WatcherTests(RealInput):
    def run_watcher(self, evdev):
        class End(BaseException):
            pass
        ctx = {"fake": None, "watching": True}
        with mock.patch.dict(sys.modules, {"evdev": evdev}), \
                mock.patch.object(q.time, "sleep", side_effect=End), \
                self.assertRaises(End):
            q._evdev_watcher(ctx)
        return ctx["watching"]

    def test_an_error_means_not_watching(self):
        evdev = mock.MagicMock()
        evdev.list_devices.side_effect = RuntimeError("boom")
        self.assertFalse(self.run_watcher(evdev))

    def test_devices_that_cannot_be_waited_for_do_not_count(self):
        evdev = mock.MagicMock()
        evdev.list_devices.return_value = []
        with mock.patch.object(q.selectors, "DefaultSelector") as selector:
            selector.return_value.select.side_effect = OSError("bad")
            self.assertFalse(self.run_watcher(evdev))

    def test_a_device_that_is_pulled_out_is_dropped(self):
        """evdev only says so while its events are gone through."""
        def gone():
            raise OSError(19, "No such device")
            yield
        evdev = mock.MagicMock()
        evdev.list_devices.side_effect = [["/dev/x"], RuntimeError("the end")]
        dev = evdev.InputDevice.return_value
        dev.path = "/dev/x"
        dev.read.side_effect = gone
        with mock.patch.object(q.selectors, "DefaultSelector") as selector, \
                mock.patch.object(q, "WATCHER_RESCAN_S", 0), \
                mock.patch.object(q, "log") as log:
            sel = selector.return_value
            sel.select.side_effect = [[], [(mock.Mock(data=dev), 1)]]
            self.run_watcher(evdev)
        sel.unregister.assert_called_once_with(dev)
        self.assertIn("the end", log.call_args_list[0][0][0])

    def test_a_running_tool_ends_when_nobody_watches(self):
        self.ctx["watching"] = False
        with mock.patch.object(q, "WATCHER_RESCAN_S", -0.5), \
                mock.patch.dict(os.environ):
            os.environ.pop("QWEN_HANDS_ALLOW_NO_STOP", None)
            r = q.tool_press({"keys": "Return", "look_after": False}, self.ctx)
        self.assertTrue(r["isError"])
        self.assertIn("stop watcher", text_of(r))
        self.assertNotIn(1, [down for _, down in self.device.sent])

    def test_a_watcher_that_comes_back_in_time_is_enough(self):
        self.ctx["watching"] = False

        def back(ctx, wait_s):
            ctx["watching"] = True
            return True
        with mock.patch.object(q, "watcher_ready", back):
            r = q.tool_press({"keys": "Return", "look_after": False}, self.ctx)
        self.assertFalse(r.get("isError"), r)


class FocusGuardTests(RealInput):
    def test_trying_again_blindly_is_refused_too(self):
        self.ctx["_seen_focus"] = (9, "Editor")
        for _ in range(3):
            r = q.tool_press({"keys": "Return", "look_after": False}, self.ctx)
            self.assertIn("focus moved", text_of(r))
        self.assertEqual(self.device.sent, [])
        q.note_focus(self.ctx)  # as a look or focus() does
        r = q.tool_press({"keys": "Return", "look_after": False}, self.ctx)
        self.assertFalse(r.get("isError"), r)


@unittest.skipUnless(qh_sandbox.available(), "no sandbox tool")
class WhoEndedTheProgramTests(unittest.TestCase):
    def run_until(self, why):
        ended = []
        with tempfile.TemporaryDirectory() as work:
            return qh_sandbox.run(
                "api.noop()\nwhile True: pass", lambda *a: ended.append(why),
                ["noop"], work, timeout_s=10,
                stopped=lambda: ended[0] if ended else False)

    def test_the_focus_is_not_the_user(self):
        r = self.run_until("the focus moved")
        self.assertEqual(r["reason"], "stopped")
        self.assertEqual(r["output"], "stopped: the focus moved.")

    def test_the_user(self):
        self.assertEqual(self.run_until(True)["output"],
                         "stopped: the user took over.")


class OneAiAtATimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # two open files, as two servers have: flock keeps them apart
        self.turns = [q.Turn(os.path.join(tmp.name, "lock")) for _ in "ab"]
        for turn in self.turns:
            turn.thread = "none"  # the test says when to look
            self.addCleanup(lambda t=turn: t.file and t.file.close())
        self.ctx = {"stopped": False}
        patch = mock.patch.dict(q._cue, {"over": False})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_second_waits_until_the_task_is_over(self):
        a, b = self.turns
        self.assertTrue(a.take(self.ctx))
        self.assertFalse(b.take(self.ctx))
        a.done()
        a.give_if_over(self.ctx)  # the AI thinks: still its turn
        self.assertFalse(b.take(self.ctx))
        self.assertTrue(a.take(self.ctx))
        a.done()
        a.last = time.monotonic() - q.CUE_IDLE_S - 1
        a.give_if_over(self.ctx)
        self.assertTrue(b.take(self.ctx))
        self.assertFalse(a.take(self.ctx))

    def test_a_stop_or_the_end_of_the_task_gives_it_away(self):
        a, b = self.turns
        for over, stopped in ((True, False), (False, True)):
            a.take(self.ctx)
            q._cue["over"] = over
            a.give_if_over({"stopped": stopped})  # not in the middle of a call
            self.assertFalse(b.take(self.ctx))
            a.done()
            a.give_if_over({"stopped": stopped})
            self.assertTrue(b.take(self.ctx))
            b.done()
            b.give_if_over({"stopped": True})

    def test_the_server_refuses_to_act_but_not_to_look(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "log")
            ctx = q.make_context(log)

            def call(tool, **args):
                return q.handle({"id": 1, "method": "tools/call", "params": {
                    "name": tool, "arguments": args}}, ctx)["result"]
            with mock.patch.object(q, "take_turn", return_value=False):
                r = call("click", points=[[5, 5]], look_after=False)
                self.assertIn("another AI", text_of(r))
                self.assertFalse(call("windows").get("isError"))
            with open(log) as f:
                self.assertNotIn('"button"', f.read())


if __name__ == "__main__":
    unittest.main()
