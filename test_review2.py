"""Tests for the second review's fixes: window matching, settle with
animations, the stop rules, mixed-layout typing, the focus guard, the
changed-part crop and the sandbox output tail."""

import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

if sys.platform == "darwin":  # these are Linux tests: never the real Mac
    os.environ.setdefault("QWEN_HANDS_DESKTOP", "generic")
import qh_sandbox  # noqa: E402
import qwen_hands as q  # noqa: E402


def png(arr):
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


class MatchWindowTests(unittest.TestCase):
    def test_high_contrast_window_is_found(self):
        # int16 squares overflowed on black/white pictures
        import numpy as np
        screen = np.zeros((360, 640, 3), dtype=np.uint8)
        rng = np.random.default_rng(1)
        win = (rng.integers(0, 2, (90, 160, 3)) * 255).astype(np.uint8)
        screen[123:213, 301:461] = win
        x, y = q._match_window(png(screen), png(win), np)
        self.assertEqual((x, y), (301, 123))


class FakeCapture:
    """A screen whose tiles change on a timetable: `events` maps a tile
    index to a function of the time since start -> a version number."""

    def __init__(self, rect, events):
        self.rect, self.events, self.t0 = rect, events, time.monotonic()

    def grab_ppm(self, x, y, w, h):
        now = time.monotonic() - self.t0
        tiles = q._tile_rects(self.rect, w, h, w)
        body = bytearray(w * h * 3)
        for i, (x0, y0, x1, y1) in enumerate(tiles):
            f = self.events.get(i)
            v = f(now) % 250 + 1 if f else 0
            for row in range(y0, y1):
                start = (row * w + x0) * 3
                body[start:start + (x1 - x0) * 3] = bytes([v]) * ((x1 - x0) * 3)
        return b"P6\n%d %d\n255\n" % (w, h) + bytes(body)


class SettleTests(unittest.TestCase):
    def ctx(self, events):
        rect = (0, 0, 320, 400)
        m = mock.Mock()
        m.rect = rect
        ctx = {"map": m, "speed": "fast", "capture": FakeCapture(rect, events)}
        return ctx

    def run_settle(self, events, baseline=True, busy=None):
        ctx = self.ctx(events)
        ctx["_busy"] = busy
        with mock.patch.object(q, "desktop", return_value=types.SimpleNamespace(name="niri")), \
                mock.patch.object(q, "focused_window", return_value={}):
            if baseline:
                q.settle_begin(ctx)
            start = time.monotonic()
            result = q.settle(ctx)
            return result, time.monotonic() - start, ctx

    def test_action_with_animation_at_5_to_20_hz_settles_fast(self):
        for hz in (5, 10, 15, 20):
            with self.subTest(hz=hz):
                events = {3: lambda t, hz=hz: int(t * hz),        # a spinner
                          20: lambda t: 1 if t > 0.03 else 0}     # the action
                result, took, ctx = self.run_settle(events)
                self.assertTrue(result)
                self.assertLess(took, 0.95)
                # the spinner is known now: the next action waits less
                result, took, _ = self.run_settle(events, busy=ctx["_busy"])
                self.assertTrue(result)
                self.assertLess(took, 0.6)

    def test_an_effect_that_is_animated_is_waited_for(self):
        # a menu that slides open for 0.4 s
        events = {20: lambda t: int(min(t, 0.4) * 30)}
        result, took, _ = self.run_settle(events)
        self.assertTrue(result)
        self.assertGreater(took, 0.45)
        self.assertLess(took, 0.8)

    def test_only_an_animation_is_not_a_change(self):
        result, took, _ = self.run_settle({3: lambda t: int(t * 12)})
        self.assertIsNone(result)  # unsure: a picture is sent
        self.assertLess(took, 0.9)

    def test_nothing_changes(self):
        result, took, _ = self.run_settle({})
        self.assertIs(result, False)

    def test_changed_box_covers_the_changed_tile(self):
        result, _, ctx = self.run_settle({20: lambda t: 1 if t > 0.03 else 0})
        self.assertTrue(result)
        box = ctx["_changed_box"]
        tiles = q._tile_rects((0, 0, 320, 400), 320, 400, 320)
        x0, y0, x1, y1 = tiles[20]
        self.assertEqual(box, (x0, y0, x1 - x0, y1 - y0))

    def test_wait_for_a_late_change(self):
        events = {20: lambda t: 1 if t > 0.6 else 0}
        ctx = self.ctx(events)
        with mock.patch.object(q, "desktop", return_value=types.SimpleNamespace(name="niri")), \
                mock.patch.object(q, "focused_window", return_value={}):
            q.settle_begin(ctx)
            start = time.monotonic()
            self.assertTrue(q.settle(ctx, wait_s=2.0))
            self.assertLess(time.monotonic() - start, 1.2)

    def test_url_bar_band_beside_the_bubble_is_watched(self):
        tiles = q._tile_rects((0, 0, 2560, 1440), 2560, 1440, 2560)
        band = [t for t in tiles if t[1] == q.settle_mask()[1]
                and t[3] == q.settle_mask()[0]]
        self.assertEqual(len(band), 2)  # left and right of the bubble
        self.assertTrue(all(t[3] == q.settle_mask()[0] for t in band))


class StopLatchTests(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.active = [True]
        patch = mock.patch.object(q, "STOP_AFTER_S", 2)
        patch.start()
        self.addCleanup(patch.stop)
        self.ctx = {"stopped": False}
        self.latch = q.StopLatch(self.ctx, active=lambda: self.active[0],
                                 clock=lambda: self.now[0], on_stop=lambda: None)

    def keep(self, event, *args, times=11, every=0.25):
        """The user does it again and again. -> stopped after so many s."""
        start = self.now[0]
        for _ in range(times):
            event(*args)
            if self.ctx["stopped"]:
                return self.now[0] - start
            self.now[0] += every

    def test_only_esc_stops(self):
        with mock.patch.object(q, "STOP_AFTER_S", None):
            for event, arg in ((self.latch.on_key, "other"),
                               (self.latch.on_move, 100),
                               (self.latch.on_input, "you clicked")):
                self.keep(event, arg, times=40)
                self.assertFalse(self.ctx["stopped"], event)
                self.assertEqual(self.ctx["user_at"], self.now[0] - 0.25)

    def test_seconds_can_be_set(self):
        for event, arg in ((self.latch.on_key, "other"),
                           (self.latch.on_move, 100),
                           (self.latch.on_input, "you clicked")):
            self.ctx["stopped"] = False
            self.now[0] += 60
            self.assertIsNone(self.keep(event, arg, times=8), event)
            self.now[0] += 1.5  # a rest: it counts from the start again
            self.assertIsNone(self.keep(event, arg, times=8), event)
            self.now[0] += 1.5
            self.assertEqual(self.keep(event, arg), 2, event)

    def test_the_first_push_stops_when_so_set(self):
        with mock.patch.object(q, "STOP_AFTER_S", 0):
            self.latch.on_move(500)
        self.assertTrue(self.ctx["stopped"])

    def test_esc_twice_stops_at_once(self):
        self.latch.on_key("esc")
        self.assertFalse(self.ctx["stopped"])
        self.now[0] += 0.3
        self.latch.on_key("esc")
        self.assertTrue(self.ctx["stopped"])

    def test_nothing_latches_while_idle(self):
        self.active[0] = False
        self.latch.on_move(500)
        self.latch.on_key("other")
        self.latch.on_key("esc")
        self.latch.on_key("esc")
        self.assertFalse(self.ctx["stopped"])

    def test_escape_twice_for_another_ai(self):
        """Without a pause too: between two actions of this one."""
        for answer, stops in ((lambda: True, False), (lambda: False, True),
                              (lambda: 1 / 0, True)):
            self.ctx["stopped"] = False
            latch = q.StopLatch(self.ctx, active=lambda: True,
                                busy=lambda: False, elsewhere=answer,
                                on_stop=lambda: None)
            latch.on_key("esc")
            latch.on_key("esc")
            end = time.monotonic() + (1 if stops else 0.1)
            while not self.ctx["stopped"] and time.monotonic() < end:
                time.sleep(0.005)
            self.assertEqual(self.ctx["stopped"], stops)

    def test_small_moves_do_not_stop(self):
        self.assertIsNone(self.keep(self.latch.on_move, 20, times=40))

    def test_enter_rearms_only_after_quiet(self):
        self.latch.stop()
        self.now[0] += 1
        self.ctx["refused_at"] = self.now[0]  # the model is still trying
        self.latch.on_key("enter")
        self.assertTrue(self.ctx["stopped"])
        self.now[0] += q.STOP_REARM_QUIET_S + 0.1
        self.latch.on_key("enter")
        self.assertFalse(self.ctx["stopped"])

    def test_typing_between_actions_does_not_stop(self):
        # the bubble is up but no tool runs: the user writes to the model
        latch = q.StopLatch(self.ctx, active=lambda: True,
                            busy=lambda: False, clock=lambda: self.now[0],
                            on_stop=lambda: None)
        self.keep(latch.on_key, "other", times=40)
        self.keep(latch.on_input, times=40)
        self.assertFalse(self.ctx["stopped"])
        self.keep(latch.on_move, 500)  # but taking the mouse does
        self.assertTrue(self.ctx["stopped"])


class BumpTests(unittest.TestCase):
    """A push of the user's mouse: the AI waits, and aims again."""

    def setUp(self):
        self.ctx = {"fake": None, "stopped": False, "pointer": mock.Mock()}
        self.pointer = self.ctx["pointer"]

    def bump(self):
        self.ctx["user_at"] = time.monotonic()

    def click(self, **more):
        start = time.monotonic()
        with mock.patch.object(q, "show_aim", return_value=0), \
                mock.patch.object(q, "ms", return_value=0):
            r = q.click_at(self.ctx, [(5, 5)], **more)
        return r, time.monotonic() - start

    def test_a_click_waits_and_goes_where_it_was_aimed(self):
        self.pointer.glide.side_effect = lambda *_: self.bump()
        r, took = self.click()
        self.assertIsNone(r)
        self.assertGreater(took, q.USER_QUIET_S * 0.9)
        self.assertEqual([c[0] for c in self.pointer.method_calls],
                         ["glide", "nudge", "press", "release"])
        self.pointer.reset_mock()
        self.pointer.glide.side_effect = None
        self.assertLess(self.click()[1], 0.1)  # and the next one does not
        self.pointer.nudge.assert_not_called()

    def test_the_window_in_front_is_looked_at_again(self):
        self.bump()
        answers = [None, {"isError": True}]
        r, _ = self.click(check=lambda ctx: answers.pop(0))
        self.assertTrue(r["isError"])
        self.pointer.press.assert_not_called()

    def test_a_stop_ends_the_wait(self):
        self.bump()
        threading.Timer(0.1, self.ctx.update, ({"stopped": True},)).start()
        start = time.monotonic()
        with self.assertRaises(q.Stopped):
            self.click()
        self.assertLess(time.monotonic() - start, 0.25)
        self.pointer.press.assert_not_called()

    def test_a_mouse_that_drifts_does_not_hold_it_up_for_ever(self):
        self.ctx["user_at"] = time.monotonic() + 60
        with mock.patch.object(q, "USER_WAIT_S", 0.1):
            self.assertIsNone(self.click()[0])
        self.pointer.press.assert_called_once()

    def test_it_does_not_click_while_the_user_types(self):
        latch = q.StopLatch(self.ctx, active=lambda: True)
        with mock.patch.object(q, "TYPING_QUIET_S", 0.6):
            latch.on_key("other")
            self.assertGreater(self.click()[1], 0.5)  # not 0.3
        self.assertFalse(self.ctx["stopped"])
        self.pointer.press.assert_called_once()


class TypingTests(unittest.TestCase):
    def test_runs_split_mixed_text(self):
        chars = {c: 1 for c in "abc ."}
        self.assertEqual(q._runs("ab—c.✓\nab", chars),
                         [(True, "ab"), (False, "—"), (True, "c."),
                          (False, "✓"), (True, "\nab")])

    def test_runs_without_a_layout_are_one_wtype_run(self):
        self.assertEqual(q._runs("hello", {}), [(False, "hello")])


class FocusGuardTests(unittest.TestCase):
    def test_moved_focus_refuses(self):
        ctx = {"fake": None, "_seen_focus": (1, "Editor")}
        with mock.patch.object(q, "focused_window",
                               return_value={"id": 2, "title": "Chat"}):
            r = q.focus_guard(ctx)
        self.assertTrue(r and r.get("isError"))
        self.assertIn("Chat", r["content"][0]["text"])

    def test_same_focus_passes(self):
        ctx = {"fake": None, "_seen_focus": (1, "Editor")}
        with mock.patch.object(q, "focused_window",
                               return_value={"id": 1, "title": "Editor*"}):
            self.assertIsNone(q.focus_guard(ctx))

    def test_inside_run_code_its_own_guard_rules(self):
        ctx = {"fake": None, "_seen_focus": (1, "E"), "_in_code": True}
        with mock.patch.object(q, "focused_window", return_value={"id": 2}):
            self.assertIsNone(q.focus_guard(ctx))


class HoldTests(unittest.TestCase):
    def test_hold_values(self):
        self.assertEqual(q.hold_arg({}, {"fake": None}, 15), (0.015, None))
        self.assertEqual(q.hold_arg({"hold_ms": 500}, {"fake": None}, 15)[0], 0.5)
        self.assertTrue(q.hold_arg({"hold_ms": -1}, {}, 15)[1]["isError"])
        self.assertTrue(q.hold_arg({"hold_ms": True}, {}, 15)[1]["isError"])


class ScaleNoteTests(unittest.TestCase):
    def test_whole_screen_and_crop(self):
        ctx = {"screen": mock.Mock(width=2560, height=1440)}
        self.assertEqual(q.scale_note(ctx, (0, 0, 2560, 1440), 1280),
                         "Picture shows the whole 2560x1440 screen; "
                         "1 picture px = 2 screen px.")
        self.assertIn("screen x 100-500, y 200-400; 1 picture px = 1 screen px",
                      q.scale_note(ctx, (100, 200, 400, 200), 400))


class SandboxTailTests(unittest.TestCase):
    def test_the_end_of_long_output_is_kept(self):
        work = tempfile.mkdtemp()
        r = qh_sandbox.run(
            "for i in range(20000): print('line', i)\nraise SystemExit('the end')",
            lambda name, a: None, [], work, timeout_s=20)
        self.assertIn("line 0", r["output"])
        self.assertIn("line 19999", r["output"])
        self.assertIn("output cut", r["output"])
        self.assertLess(len(r["output"]), qh_sandbox.OUTPUT_LIMIT + 200)


class OpenAppWaitTests(unittest.TestCase):
    def watch(self):
        w = q.NiriWatch()
        w.apply({"WindowsChanged": {"windows": [
            {"id": 1, "app_id": "org.kde.konsole", "is_focused": True}]}})
        return w

    def later(self, watch, ev, delay=0.15):
        import threading
        threading.Timer(delay, watch.apply, [ev]).start()

    def test_returns_when_the_window_opens(self):
        w = self.watch()
        ctx = {"niri_watch": w}
        before = q._windows_snapshot(ctx)
        self.later(w, {"WindowOpenedOrChanged": {"window": {
            "id": 7, "app_id": "org.gnome.Mines", "title": "Mines",
            "is_focused": True}}})
        start = time.monotonic()
        win = q._wait_new_window(ctx, before, 3)
        self.assertEqual(win["id"], 7)
        self.assertLess(time.monotonic() - start, 0.5)

    def test_focus_moving_to_an_old_window_counts(self):
        w = self.watch()
        w.apply({"WindowOpenedOrChanged": {"window": {
            "id": 2, "app_id": "org.gnome.Mines", "is_focused": False}}})
        ctx = {"niri_watch": w}
        before = q._windows_snapshot(ctx)
        self.later(w, {"WindowFocusChanged": {"id": 2}})
        self.assertEqual(q._wait_new_window(ctx, before, 3)["id"], 2)

    def test_gives_up_after_the_timeout(self):
        w = self.watch()
        ctx = {"niri_watch": w}
        start = time.monotonic()
        self.assertIsNone(q._wait_new_window(ctx, q._windows_snapshot(ctx), 0.3))
        self.assertLess(time.monotonic() - start, 0.6)

    def test_a_stop_ends_the_wait(self):
        w = self.watch()
        ctx = {"niri_watch": w}
        import threading
        threading.Timer(0.1, ctx.__setitem__, ["stopped", True]).start()
        start = time.monotonic()
        self.assertIsNone(q._wait_new_window(ctx, q._windows_snapshot(ctx), 5))
        self.assertLess(time.monotonic() - start, 0.6)

    def test_app_has_window(self):
        wins = [{"app_id": "org.gnome.Mines"}]
        self.assertTrue(q._app_has_window(["gnome-mines"], wins))
        self.assertTrue(q._app_has_window(["flatpak", "run", "org.gnome.Mines"], wins))
        self.assertFalse(q._app_has_window(["kwrite"], wins))


class FakeKWin:
    """Stands in for capture/qh-kwin: answers scripts from a window list."""

    def __init__(self, answers):
        self.answers, self.scripts = answers, []

    def script(self, path):
        import json
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.scripts.append(text)
        if "activeWindow = w" in text:
            return "ok"
        ids = self.answers[min(len(self.scripts), len(self.answers)) - 1]
        return json.dumps({"active": ids[-1], "cursor": [5, 6], "windows": [
            {"id": i, "title": "T" + i, "pid": 9, "app": "a" + i, "desktop": 1,
             "x": 10, "y": 20, "w": 300, "h": 200} for i in ids],
            "screens": [{"name": "DP-1", "x": 0, "y": 0, "w": 1920, "h": 1080}]})

    def grab(self, x, y, w, h):
        return w, h, b"\x01" * (w * h * 3)


class KDETests(unittest.TestCase):
    def kde(self, answers):
        import qh_desktop
        self.kwin = FakeKWin(answers)
        return qh_desktop.KDE(runner=lambda a, **k: "", helper=self.kwin)

    def test_open_app_wait_finds_the_new_window(self):
        d = self.kde([["{a}"], ["{a}"], ["{a}", "{b}"]])
        with mock.patch.object(q, "desktop", return_value=d):
            before = q._windows_snapshot({})
            win = q._wait_new_window({}, before, 2)
        self.assertEqual(win["title"], "T{b}")
        self.assertEqual(win["screen_pos"], [10, 20])

    def test_focus_uses_the_window_uuid(self):
        d = self.kde([["{a}", "{b}"]])
        d.focus(d.windows()[0]["id"])
        self.assertIn('"{a}"', self.kwin.scripts[-1])
        with self.assertRaises(RuntimeError):
            d.focus(1)

    def test_a_script_that_came_too_early_is_run_again(self):
        """Another server's was not quite gone from KWin yet."""
        d = self.kde([["{a}"]])
        for error, tries in (("No such object path '/Scripting/Script1'", 3),
                             ("the KWin script did not answer", 1)):
            script = mock.Mock(side_effect=RuntimeError(error))
            with mock.patch.object(self.kwin, "script", script), \
                    self.assertRaises(RuntimeError):
                d.windows()
            self.assertEqual(script.call_count, tries)
        self.assertEqual(len(d.windows()), 1)

    def test_pictures_and_screens(self):
        d = self.kde([["{a}"]])
        self.assertEqual(d.capture(0, 0, 4, 2)[:11], b"P6\n4 2\n255\n")
        self.assertEqual(d.outputs()["DP-1"]["logical"]["width"], 1920)

    def two_screens(self, windows=(), env=None):
        """Two screens: the left one 40 pixels lower than the main one,
        which KWin lists first, so that none is at 0,0."""
        d = self.kde([[]])
        self.kwin.grabs = []
        self.kwin.grab = lambda *box: self.kwin.grabs.append(box) or (
            box[2], box[3], b"\x01" * (box[2] * box[3] * 3))
        answer = json.dumps({
            "active": "{b}", "cursor": [100, 140], "screens": [
                {"name": "DP-1", "x": 1920, "y": 0, "w": 1920, "h": 1080},
                {"name": "HDMI-A-1", "x": 0, "y": 40, "w": 1920, "h": 1080}],
            "windows": [{"id": i, "title": i, "pid": 1, "app": "org.x.chat",
                         "desktop": 1, "x": x, "y": y, "w": 300, "h": 200}
                        for i, x, y in windows]})
        self.kwin.script = lambda path: self.kwin.scripts.append(
            pathlib.Path(path).read_text()) or ("ok" if "sendClientToScreen" in
                                   self.kwin.scripts[-1] else answer)
        for patch in (mock.patch.dict(os.environ, {"QWEN_HANDS_SCREEN": env or ""}),
                      mock.patch.object(q, "desktop", return_value=d)):
            patch.start()
            self.addCleanup(patch.stop)
        return d

    def test_it_looks_and_clicks_on_the_same_screen(self):
        for name, corner in (("HDMI-A-1", (0, 40)), ("DP-1", (1920, 0))):
            d = self.two_screens(env=name)
            s = q.Screen(None)
            s.ensure()
            cam = q.CaptureAdapter(self.kwin, d.origin)
            d.capture(5, 6, 4, 2)
            cam.grab_ppm(5, 6, 4, 2)
            seen = (corner[0] + 5, corner[1] + 6, 4, 2)
            self.assertEqual(self.kwin.grabs, [seen, seen])
            self.assertEqual((s.x + 5, s.y + 6), seen[:2])  # a click there
            self.assertEqual(s.layout, (3840, 1120))
            self.assertEqual(q.primary_output_name(), name)

    def test_where_the_user_points(self):
        """For "move this there": on the AI's screen, or nowhere."""
        d = self.two_screens()  # the pointer is on the left one
        self.assertEqual(d.where(1920, 1080), (100, 100))
        with mock.patch.dict(os.environ, QWEN_HANDS_SCREEN="DP-1"):
            self.assertIsNone(d.where(1920, 1080))
        import qh_desktop
        self.kwin.close = mock.Mock()
        with mock.patch.object(qh_desktop, "load_client",
                               return_value=self.kwin) as load:
            eyes = d.eyes()  # with a helper of its own
            self.assertEqual(eyes.where(1920, 1080), (100, 100))
            load.assert_called_once_with("qh-kwin")
            eyes.close()
        self.kwin.close.assert_called_once()

    def test_without_a_name_the_left_screen_is_used(self):
        for env in (None, "HDMI-A-9"):
            self.assertEqual(self.two_screens(env=env).origin(), (0, 40))

    def test_windows_count_from_the_screen_in_use(self):
        d = self.two_screens([("{a}", 10, 60), ("{b}", 1930, 20)])
        here, there = d.windows()
        self.assertEqual(here["screen_pos"], [10, 20])
        self.assertEqual(there["screen_pos"], [1930, -20])
        self.assertEqual(d.cursor(), [100, 100])
        ctx = {"screen": q.Screen(None)}
        self.assertFalse(q._elsewhere(ctx, here))
        self.assertTrue(q._elsewhere(ctx, there))
        d.focus(there["id"])  # focus brings it here
        self.assertIn('s.name === "HDMI-A-1"', self.kwin.scripts[-1])

    def test_open_app_moves_only_a_new_window(self):
        d = self.two_screens([("{b}", 1930, 20)])
        win = d.windows()[0]
        for command, known, moved in (
                ("chat", set(), 1), ("chat", {win["id"]}, 0),
                ("kwrite", set(), 0)):  # a call that came in meanwhile
            ctx = {"fake": None, "screen": q.Screen(None)}
            with mock.patch.object(q, "real_spawn"), \
                    mock.patch.object(q, "note_focus"), \
                    mock.patch.object(q, "_windows_snapshot",
                                      return_value=(known, None, [])), \
                    mock.patch.object(q, "_wait_new_window", return_value=win), \
                    mock.patch.object(d, "focus") as focus:
                out = q.tool_open_app({"command": command, "look_after": False}, ctx)
            self.assertEqual(focus.call_count, moved)
            self.assertEqual("another screen" in out["content"][0]["text"],
                             not moved)

    def test_open_app_survives_a_window_that_closed_again(self):
        d = self.two_screens([("{b}", 1930, 20)])
        for win in (d.windows()[0], {"id": 7}):
            ctx = {"fake": None, "screen": q.Screen(None)}
            with mock.patch.object(q, "real_spawn"), \
                    mock.patch.object(q, "_windows_snapshot",
                                      return_value=(set(), None, [])), \
                    mock.patch.object(q, "_wait_new_window", return_value=win), \
                    mock.patch.object(d, "focus", side_effect=RuntimeError("gone")):
                out = q.tool_open_app({"command": "chat", "look_after": False}, ctx)
            self.assertNotIn("isError", out)
            self.assertIn("started: chat", out["content"][0]["text"])

    def test_nothing_is_typed_or_clicked_on_the_other_screen(self):
        d = self.two_screens([("{b}", 1930, 20)])  # it has the focus
        for more in ({}, {"_in_code": True}):
            ctx = dict({"fake": None, "screen": q.Screen(None), "map": None}, **more)
            q.note_focus(ctx)  # the model saw its title in a picture
            self.assertIn("another screen", q.focus_guard(ctx)["content"][0]["text"])
            self.assertTrue(q.focus_guard(ctx, "Return")["isError"])
            for keys in ("XF86AudioMute", "Print"):  # these go to no window
                self.assertIsNone(q.focus_guard(ctx, keys))
        el = {"name": "Leave", "x": 2010, "y": 70, "width": 40, "height": 20}
        with mock.patch.object(q, "find_element", return_value=(el, None)):
            out = q.tool_click({"element": "Leave"}, ctx)
        self.assertIn("nothing was clicked", out["content"][0]["text"])
        d = self.two_screens([("{b}", 30, 60)])
        self.assertIsNone(q.focus_guard({"fake": None, "screen": q.Screen(None)}))

    def test_a_moved_window_is_found_at_its_new_place(self):
        ctx = {"fake": None}
        for x in (10, 700):
            win = self.two_screens([("{b}", x, 60)]).windows()[0]
            self.assertEqual(q.window_origin(ctx, win), (x, 20, None))

    def test_a_slow_picture_is_cut_from_the_same_place(self):
        from PIL import Image
        d = self.two_screens()
        whole = Image.new("RGB", (3840, 1120))
        whole.putpixel((5, 46), (255, 0, 0))
        self.kwin.grab = mock.Mock(side_effect=RuntimeError("busy"))
        d.run = lambda argv, **k: whole.save(argv[-1])
        self.assertEqual(d.capture(5, 6, 1, 1)[-3:], b"\xff\x00\x00")

    def test_layouts(self):
        import qh_desktop
        out = {"getLayoutsList": '{"type":"a(sss)","data":[[["es","","Spanish"],["us","","English (US)"]]]}',
               "getLayout": '{"type":"u","data":[1]}'}
        d = qh_desktop.KDE(runner=lambda a, **k: out[a[-1]], helper=FakeKWin([["{a}"]]))
        self.assertEqual(d.keyboard_layouts(),
                         {"names": ["Spanish", "English (US)"], "current_idx": 1})


class PopupTests(unittest.TestCase):
    def test_state_file_and_cleanup(self):
        p = q.Popup()
        p.path = os.path.join(tempfile.mkdtemp(), "state")
        proc = mock.Mock()
        proc.poll.return_value = None
        with mock.patch.object(p, "command", return_value="qml6"), \
                mock.patch.object(q.subprocess, "Popen", return_value=proc):
            p.show(True)
            p.key("ctrl+l")
            first = open(p.path).read().split("\n")
            p.beat()
            second = open(p.path).read().split("\n")
            p.show(False)  # it fades out by itself...
            self.assertEqual(open(p.path).read().split("\n")[3], "gone")
            p.end()  # ...and is ended if it does not
        self.assertEqual(first[1:3], ["ctrl+l", "1"])
        self.assertNotEqual(first[0], second[0])  # the heartbeat moves
        self.assertFalse(os.path.exists(p.path))
        proc.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
