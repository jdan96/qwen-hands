"""What the model is told about a stop, and about calls it sent too early."""

import threading
import time
import types
import unittest
from unittest import mock

import qwen_hands as q
from test_review2 import FakeCapture

text_of = q._text_of
CLICK = {"tool": "click", "args": {"points": [[100, 100]]}}


def wait(ms):
    return {"tool": "wait", "args": {"ms": ms}}


class Base(unittest.TestCase):
    """The server's real-mode code on a pretend screen and mouse."""

    def setUp(self):
        for p in (mock.patch.object(q, "desktop", return_value=types.
                                    SimpleNamespace(name="niri")),
                  mock.patch.object(q, "focused_window", return_value={}),
                  mock.patch.object(q, "cue"), mock.patch.object(q, "cue_key"),
                  mock.patch.object(q, "shown", return_value=False),
                  mock.patch.object(q, "watcher_ready", return_value=True),
                  mock.patch.object(q, "take_turn", return_value=True),
                  mock.patch.object(q, "noctalia_popup", return_value=False)):
            p.start()
            self.addCleanup(p.stop)
        rect = (0, 0, 320, 400)
        m = mock.Mock(rect=rect, img_w=320, img_h=400)
        m.check.side_effect = lambda x, y: (x, y)
        screen = mock.Mock(width=320, height=400)
        screen.place.return_value = (320, 400)
        self.ctx = {"fake": None, "map": m, "speed": "fast", "_acts": 0,
                    "screen": screen, "pointer": mock.Mock(), "marks": [],
                    "cancel_lock": threading.Lock(), "cancel_ids": [],
                    "capture": FakeCapture(rect, {})}
        self.press = self.ctx["pointer"].press

    def call(self, tool, **args):
        return q.handle({"id": 1, "method": "tools/call", "params": {
            "name": tool, "arguments": args}}, self.ctx)["result"]

    def latch(self):
        return q.StopLatch(self.ctx, active=lambda: True,
                           on_stop=lambda: None)

    def stop_after(self, seconds):
        threading.Timer(seconds, self.latch().stop,
                        ("you moved the mouse",)).start()


class StoppedPlanTests(Base):
    def test_between_two_steps(self):
        self.stop_after(0.9)
        text = text_of(self.call("run_actions", actions=[
            CLICK, wait(1500), CLICK, wait(9)]))
        self.assertIn("they moved the mouse", text)
        self.assertIn("2 of the 4 steps ran.", text)
        self.assertEqual(self.press.call_count, 1)

    def test_in_the_last_wait(self):
        """It said "ran 2 actions", and nothing of the stop."""
        self.stop_after(0.9)
        result = self.call("run_actions", actions=[CLICK, wait(1500)])
        self.assertTrue(result.get("isError"))
        self.assertIn("they moved the mouse", text_of(result))
        self.assertIn("2 of the 2 steps ran.", text_of(result))

    def test_inside_a_step(self):
        self.ctx["pointer"].glide.side_effect = lambda *_: time.sleep(0.2)
        self.stop_after(0.1)
        text = text_of(self.call("run_actions", actions=[CLICK, CLICK]))
        self.assertIn("they moved the mouse", text)
        self.assertIn("0 of the 2 steps ran; the next one may be half done",
                      text)
        self.press.assert_not_called()

    def test_just_after_a_click(self):
        self.stop_after(0.15)
        text = text_of(self.call("click", points=[[100, 100]]))
        self.press.assert_called_once()
        self.assertIn("they moved the mouse", text)
        self.assertIn("was done just before", text)

    def test_too_late_for_the_tool_to_say_so(self):
        """While the screen settles after a step that failed, or after a click
        without a picture."""
        def moved(*_, **__):
            self.latch().stop("you moved the mouse")
        bad = {"tool": "click", "args": {"points": []}}
        with mock.patch.object(q, "settle", moved):
            text = text_of(self.call("run_actions", actions=[bad]))
        self.assertIn("they moved the mouse", text)
        self.assertIn("action 1 of 1", text)
        self.ctx.update(stopped=False, _failed_at=-9)
        with mock.patch.object(q, "click_at", moved):
            text = text_of(self.call("click", points=[[9, 9]],
                                     look_after=False))
        self.assertIn("they moved the mouse", text)
        self.assertIn("clicked 1 time", text)


class WhatAStopEndsTests(Base):
    def test_only_esc_ends_all_work(self):
        for why, all_ends in (("you moved the mouse", False),
                              ("you used the mouse or keyboard", False),
                              ("you pressed Esc", True),
                              ("you pressed Esc twice", True)):
            self.ctx.update(stopped=True, stopped_why=why)
            text = text_of(self.call("click", points=[[100, 100]]))
            self.assertEqual("Do nothing more" in text, all_ends, text)
            self.assertEqual("may go on" in text, not all_ends, text)
            self.assertIn("press Enter here", text)
        self.press.assert_not_called()

    def test_esc_twice_while_a_tool_runs(self):
        latch = self.latch()
        for seconds in (0.5, 0.7):
            threading.Timer(seconds, latch.on_key, ("esc",)).start()
        text = text_of(self.call("run_actions", actions=[
            CLICK, wait(1500), CLICK]))
        self.assertIn("they pressed Esc twice. Do nothing more", text)
        self.assertEqual(self.press.call_count, 1)


class SentTogetherTests(Base):
    """Two calls in one message: the second was planned for the screen that
    the first should have left."""

    def test_a_call_right_behind_a_failed_one_does_nothing(self):
        bad = {"tool": "click", "args": {"points": []}}
        self.assertTrue(self.call("run_actions", actions=[bad])["isError"])
        for _ in range(2):  # a third call too
            result = self.call("run_actions", actions=[CLICK])
            self.assertTrue(result.get("isError"))
            self.assertIn("Nothing was done", text_of(result))
        self.press.assert_not_called()
        self.assertFalse(self.call("look").get("isError"))  # moves nothing
        time.sleep(q.SENT_AHEAD_S + 0.1)
        self.call("run_actions", actions=[CLICK])
        self.press.assert_called_once()

    def test_a_slow_look_between_the_two(self):
        self.call("click", points=[])
        slow = mock.Mock(side_effect=lambda *_: time.sleep(
            q.SENT_AHEAD_S + 0.1) or {"content": []})
        with mock.patch.dict(q.TOOL_FUNCS, look=slow):
            self.call("look")
        self.assertIn("Nothing was done", text_of(
            self.call("click", points=[[100, 100]])))
        self.press.assert_not_called()

    def test_behind_one_that_was_refused(self):
        """Because the screens changed, or another AI had the mouse."""
        for name, values in (("place", [(320, 400), (300, 400)]),
                             ("turn", [False])):
            values = iter(values)
            with mock.patch.object(
                    self.ctx["screen"], "place", side_effect=lambda: next(
                        values, (300, 400)) if name == "place" else (1, 1)), \
                    mock.patch.object(q, "take_turn", side_effect=lambda _:
                                      name == "place" or next(values, True)):
                for _ in range(2):
                    result = self.call("click", points=[[100, 100]])
                    self.assertTrue(result.get("isError"), name)
            self.press.assert_not_called()
            self.ctx["_failed_at"] = -9

    def test_a_program_that_tries_again_gets_through(self):
        """It has read the answer, though no model is that fast. Its own tries
        do not keep it out for ever."""
        with mock.patch.object(q, "SENT_AHEAD_S", 0.2), \
                mock.patch.object(q, "AHEAD_MOST_S", 0.6):
            self.call("click", points=[])
            start = time.monotonic()
            while self.call("click", points=[[100, 100]],
                            look_after=False).get("isError"):
                time.sleep(0.02)
                self.assertLess(time.monotonic() - start, 2)
            self.assertGreater(time.monotonic() - start, 0.5)
        self.press.assert_called_once()

    def test_what_the_user_says_aloud_runs(self):
        self.call("click", points=[])
        result = q.handle({"id": "voice", "method": "tools/call", "params": {
            "name": "click", "arguments": {"points": [[100, 100]]}}},
            self.ctx)["result"]
        self.assertFalse(result.get("isError"))
        self.press.assert_called_once()

    def test_a_call_that_ended_the_wait_of_another_runs(self):
        """The first one waited for the user and gave way to this one: they
        were not sent together."""
        self.ctx["pauser"] = pauser = mock.Mock(more=False, paused=False,
                                                nudged=False)

        def waits(args, ctx):
            pauser.more = True
            return q.err_result("PAUSED: another call came meanwhile")
        with mock.patch.dict(q.TOOL_FUNCS, click=waits):
            self.assertTrue(self.call("click")["isError"])
            self.assertIn("PAUSED", text_of(self.call("click")))
        with mock.patch.dict(q.TOOL_FUNCS, click=lambda args, ctx:
                             q.err_result("not there")):
            self.assertIn("not there", text_of(self.call("click")))
            self.assertIn("Nothing was done", text_of(self.call("click")))

    def test_one_behind_a_call_that_worked_runs(self):
        for _ in range(2):
            self.call("run_actions", actions=[CLICK])
        self.assertEqual(self.press.call_count, 2)


if __name__ == "__main__":
    unittest.main()
