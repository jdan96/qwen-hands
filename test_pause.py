"""Tests for the pause: what counts as the user taking the mouse, when the hands
go on, and what is left of a step that was cut short. The last class runs some
of gym/pause.py, with real windows on the hidden desktop."""

import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import numpy as np

import qh_hidden
import qh_pause
import qh_suggest
import qh_talk
import qh_target
import qh_window
import qwen_hands as q

HERE = os.path.dirname(os.path.abspath(__file__))
ORDERS = {"id": 1, "title": "Orders", "app_id": "shop", "pid": 10}
MAIL = {"id": 2, "title": "Mail", "app_id": "mail", "pid": 20}


def until(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.005)
    return what()


class Case(unittest.TestCase):
    """The rules with a stand-in for the desktop: two windows, the hands work
    in Orders. A user is still after 0.2 s here, not 1.5."""

    def setUp(self):
        self.modes, self.front, self.there = [], ORDERS, [ORDERS, MAIL]
        self.sent, self.focused = [], []
        popup = q.Popup()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        popup.path = os.path.join(folder, "state")
        popup.proc = mock.Mock()
        popup.proc.poll.return_value = None
        popup.set_mode = lambda mode, why="": self.modes.append((mode, why))
        self.picture = np.zeros((1000, 1600, 3), np.uint8)
        cue = {"state": "busy", "last": 0.0, "running": 1, "over": False,
               "thread": object(), "lock": threading.Lock()}

        def niri(*words):
            self.focused.append(words[-1])
            self.front = next(w for w in self.there
                              if str(w["id"]) == words[-1])
        for name, value in dict(
                _popup=popup, _cue=cue, log=lambda text: None,
                focused_window=lambda ctx, fresh=False: self.front,
                _windows_snapshot=lambda ctx: (
                    [w["id"] for w in self.there], None, self.there),
                screen_picture=lambda ctx, rect=None: (
                    self.picture.copy(), 1.0),
                settle_mask=lambda: (60, 0, 250), real_niri=niri,
                note_focus=lambda ctx: None,
                front_rect=lambda ctx: (100, 100, 800, 600),
                cue_stopped=lambda ctx: None,
                private_tmp=lambda env=None: folder).items():
            p = mock.patch.object(q, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name, value in dict(REST_S=0.2, SAY_S=0.08, HOLD_S=0.05,
                                AT_ONCE_S=0.0, ACCEPTED_S=0.02).items():
            p = mock.patch.object(qh_pause, name, value)
            p.start()
            self.addCleanup(p.stop)
        pointer = types.SimpleNamespace(
            x=300, y=300, move=lambda x, y: self.sent.append((x, y)))
        self.ctx = {"fake": None, "pointer": pointer, "client": "claude-code",
                    "screen": types.SimpleNamespace(width=1600, height=1000),
                    "send": lambda m: self.sent.append(m), "_seen_focus":
                    (1, "Orders"), "map": types.SimpleNamespace(
                        check=lambda x, y: (x, y))}
        self.latch = q.StopLatch(
            self.ctx, may_allow=lambda: True,
            elsewhere=lambda: qh_window.in_front(q, self.ctx))
        self.pauser = qh_pause.Pauser(self.ctx, q, self.latch)
        self.ctx["pauser"] = self.pauser
        self.addCleanup(self.over)

    def over(self):
        """No thread of this test goes on in the next one."""
        self.ctx["stopped"] = True
        self.goes_on()

    def key(self, code, down=True):
        self.pauser.code = code
        if not down:
            self.pauser.on_release(0)
        elif code < 0x100:
            self.pauser.on_key({1: "esc", 28: "enter"}.get(code, "other"))
        else:
            self.pauser.on_input()

    def tap(self, *codes):
        for code in codes:
            self.key(code)
            self.key(code, False)

    def goes_on(self, seconds=5.0):
        return until(lambda: not self.pauser.paused, seconds)

    def mode(self):
        return self.modes[-1][0] if self.modes else None

    def step(self, do=None, name="click", args=None):
        """One step of the hands through the pauser: its result."""
        do = do or (lambda args, ctx: {"content": [{"type": "text",
                                                    "text": "done."}]})
        self.ctx["_call_at"] = time.monotonic()
        return self.pauser.run(name, do, dict(
            {"look_after": False}, **(args or {"text": "Save"})))

    def saw(self, change=None):
        """The pauser has its picture of the window by now."""
        self.assertTrue(until(lambda: self.pauser.before is not None))


class TakingTheMouseTests(Case):
    def test_a_movement_is_a_pause_and_not_a_stop(self):
        self.pauser.waits(1)
        self.pauser.on_move(90)
        self.assertTrue(self.ctx["paused"])
        with self.assertRaises(q.Paused):
            self.pauser.gate()
        self.assertTrue(self.goes_on())
        self.pauser.gate()
        self.assertNotIn("stopped", self.ctx)
        self.assertEqual([m for m, _ in self.modes],
                         ["paused", "going", "acting"])

    def test_a_nudge_holds_still_but_is_no_pause(self):
        self.pauser.on_move(30)
        start = time.monotonic()
        self.pauser.gate()
        self.assertGreaterEqual(time.monotonic() - start, 0.04)
        self.assertFalse(self.pauser.paused)
        self.assertEqual(self.sent, [])
        qh_pause.aim(self.ctx)  # the pointer goes back before a press
        self.assertEqual(self.sent, [(300, 300)])

    def test_the_mouse_means_nothing_between_two_tasks(self):
        q._cue.update(state="idle", running=0)
        for what in (lambda: self.pauser.on_move(500), lambda: self.tap(30),
                     lambda: self.tap(0x110), lambda: self.tap(1, 1)):
            what()
            self.assertFalse(self.pauser.paused)
            self.assertNotIn("stopped", self.ctx)

    def test_without_a_banner_it_waits_a_moment_or_stops(self):
        q._popup.missing = True
        self.pauser.latch = q.StopLatch(self.ctx, active=lambda: True)
        self.pauser.on_move(90)
        self.assertNotIn("stopped", self.ctx)
        self.assertTrue(q.wait_for_user(self.ctx))
        with mock.patch.object(q, "STOP_AFTER_S", 0):  # QWEN_HANDS_PAUSE=0
            self.pauser.on_move(90)
        self.assertTrue(self.ctx["stopped"])
        self.assertFalse(self.pauser.paused)

    def test_never_a_pause_and_that_wait(self):
        """A touch from the time when the banner was away holds nothing up
        once it is back."""
        self.ctx["user_at"] = self.ctx["typed_at"] = time.monotonic()
        start = time.monotonic()
        self.assertFalse(q.wait_for_user(self.ctx))
        self.assertFalse(q.hands_off(self.ctx))
        self.assertLess(time.monotonic() - start, 0.1)
        self.pauser.on_move(90)
        self.assertTrue(self.goes_on())
        self.assertFalse(q.hands_off(self.ctx))

    def test_escape_twice_is_the_real_stop_also_in_a_pause(self):
        self.pauser.on_move(90)
        self.tap(1, 1)
        self.assertTrue(self.ctx["stopped"])
        self.pauser.gate()  # may_act says why, not this

    def test_escape_twice_for_the_ai_in_a_hidden_desktop(self):
        """In that one's window it takes the mouse from that one: this AI
        only waits until they are back."""
        window = {"id": 3, "title": "Note - qwen-hands", "pid": 30,
                  "app_id": qh_window.APP_ID}
        self.there.append(window)
        self.pauser.waits(1)
        self.pauser.on_move(90)  # on their way there
        self.saw()
        self.front = window
        self.tap(1, 1, 30, 1, 1)  # the second time for a program in there
        self.assertTrue(until(lambda: self.mode() == "offer"))
        time.sleep(0.1)
        self.assertNotIn("stopped", self.ctx)
        self.assertIn("Note", self.modes[-1][1])
        self.front = ORDERS
        self.tap(1, 1)
        self.assertTrue(until(lambda: self.ctx.get("stopped")))

    def test_escape_that_closes_a_dialog_in_front_of_that_window(self):
        """The first one was not for the hidden desktop: it is a stop."""
        dialog = {"id": 4, "title": "Sure?", "app_id": "shop", "pid": 10}
        window = {"id": 3, "title": "", "app_id": qh_window.APP_ID, "pid": 30}
        self.front = dialog
        self.tap(1)
        time.sleep(0.05)
        self.front = window
        self.tap(1)
        self.assertTrue(until(lambda: self.ctx.get("stopped")))

    def test_a_desktop_that_does_not_answer_holds_up_no_stop(self):
        """Nor do the hands go on meanwhile, also when keys are no pause."""
        never = threading.Event()
        self.addCleanup(never.set)
        for keys_count in (True, False):
            self.ctx.pop("stopped", None)
            with mock.patch.object(q, "STOP_ON_KEYS", keys_count), \
                    mock.patch.object(q, "focused_window",
                                      lambda ctx, fresh=False: never.wait(9)):
                start = time.monotonic()
                self.tap(1, 1)
                try:
                    self.pauser.gate()  # held until it is decided
                except q.Paused:
                    pass
                else:
                    self.assertTrue(self.ctx.get("stopped"))
                self.assertTrue(until(lambda: self.ctx.get("stopped"), 1))
                self.assertLess(time.monotonic() - start, 0.6)

    def test_volume_keys_are_no_sign_of_anything(self):
        self.tap(113, 114, 115)
        self.assertFalse(self.pauser.paused)

    def test_a_key_that_is_only_a_shortcut(self):
        """F13 comes from a button of the mouse: they have typed nothing."""
        self.pauser.waits(1)
        self.tap(183)
        self.assertTrue(self.goes_on())
        self.assertNotIn("offer", [mode for mode, _ in self.modes])

    def test_a_held_key_keeps_it_paused(self):
        self.key(0x110)
        time.sleep(0.35)
        self.assertTrue(self.pauser.paused)
        self.key(0x110, False)
        self.assertTrue(self.goes_on())

    def test_a_key_whose_release_was_lost_does_not_hold_for_ever(self):
        with mock.patch.object(qh_pause, "LOST_KEY_S", 0.2):
            self.key(0x110)
            self.assertTrue(self.goes_on())

    def test_a_picture_for_the_ai_does_not_end_it(self):
        """What the user did is not forgotten because the AI looked."""
        self.pauser.waits(1)
        self.tap(30)
        self.assertTrue(until(lambda: self.mode() == "offer"))
        was = self.pauser.before
        self.pauser.seen()
        self.assertIsNot(self.pauser.before, was)
        time.sleep(0.4)
        self.assertTrue(self.pauser.paused)
        self.assertEqual(self.mode(), "offer")

    def test_no_picture_of_the_window_the_user_is_in(self):
        self.pauser.on_move(90)
        self.saw()
        self.ctx["_waits"] = "paused"  # the call ends, the pause does not
        self.assertIsNone(self.pauser.away())
        self.front = MAIL
        self.assertIn("No picture", self.pauser.away())

    def test_who_takes_it_again_at_once_gets_longer(self):
        with mock.patch.object(qh_pause, "AT_ONCE_S", 9):
            rests = []
            for _ in range(6):
                self.pauser.went_on = time.monotonic()
                self.pauser.on_move(90)
                rests.append(self.pauser.rest)
                self.pauser.go()
                self.assertTrue(self.goes_on())
        self.assertEqual(rests[:3], [0.4, 0.8, 1.6])
        self.assertEqual(rests[-1], qh_pause.REST_MAX_S)


class WhenItGoesOnTests(Case):
    def typed(self):
        self.pauser.waits(1)
        self.tap(30)
        self.assertTrue(until(lambda: self.mode() == "offer"))

    def test_after_typing_only_when_they_say_so(self):
        self.typed()
        time.sleep(0.4)
        self.assertTrue(self.pauser.paused)
        self.assertEqual(self.modes[-1], ("offer", "you typed something"))
        self.pauser.go()
        self.assertTrue(self.goes_on())

    def test_control_twice_says_so_too(self):
        self.typed()
        self.tap(29, 29)
        self.assertTrue(self.goes_on())

    def test_copying_twice_does_not(self):
        self.typed()
        for _ in range(2):
            self.key(29)
            self.tap(46)
            self.key(29, False)
        time.sleep(0.3)
        self.assertTrue(self.pauser.paused)

    def test_in_another_window_it_waits_until_they_are_back(self):
        self.pauser.waits(1)
        self.pauser.on_move(90)
        self.saw()
        self.front = MAIL
        self.tap(0x110)
        self.assertTrue(until(lambda: self.mode() == "offer"))
        self.assertEqual(self.modes[-1][1], "you are in Mail")
        time.sleep(0.4)
        self.assertTrue(self.pauser.paused)
        self.front = ORDERS
        self.tap(0x110)
        self.assertTrue(self.goes_on())

    def test_a_click_into_the_bubble_is_not_one_into_a_window(self):
        self.pauser.on_move(90)
        self.saw()
        self.tap(0x110)
        self.pauser.on_bubble()
        self.assertTrue(self.goes_on())
        self.assertEqual(self.pauser.did, {})

    def test_enter_in_the_chat_ends_a_waiting_call(self):
        self.pauser.on_move(90)
        got = []
        t = threading.Thread(target=lambda: got.append(self.pauser.wait()))
        t.start()
        until(lambda: self.pauser.waiting)
        self.tap(28)
        t.join(5)
        self.assertIn("in the chat", got[0]["content"][0]["text"])
        self.assertEqual(self.ctx["_waits"], "paused")

    def allows(self, *codes):
        """The user is in their chat (it is Mail's window here) and presses
        these; then the AI's next call begins."""
        self.pauser.on_move(90)
        self.saw()
        self.front = MAIL
        self.tap(*codes)
        self.assertTrue(until(lambda: self.pauser.did.get(2)))
        self.pauser.begins()

    def test_allowing_the_call_in_the_chat_says_go_on(self):
        with mock.patch.object(q, "parent_pids", lambda: {20}):
            self.allows(0x110)
            self.assertTrue(self.goes_on(0.3))
            self.allows(2)  # the "1" of a list of answers
            self.assertTrue(self.goes_on(0.3))

    def test_nothing_else_does(self):
        with mock.patch.object(q, "parent_pids", lambda: {10}):
            self.allows(0x110)  # a click in another window
        with mock.patch.object(q, "parent_pids", lambda: {20}):
            self.tap(30, 31, 32, 33)
            until(lambda: "typed" in self.pauser.did.get(2, ()))
            self.pauser.begins()  # they are writing something there
            time.sleep(0.3)
            self.assertTrue(self.pauser.paused)
            with mock.patch.object(qh_pause, "YES_S", 0.1):
                self.tap(0x110)
                time.sleep(0.2)
                self.pauser.begins()  # that click was for something else
            time.sleep(0.3)
            self.assertTrue(self.pauser.paused)

    def test_another_call_ends_a_waiting_one(self):
        self.key(0x110)  # held down
        got = []
        t = threading.Thread(target=lambda: got.append(self.pauser.wait()))
        t.start()
        until(lambda: self.pauser.waiting)
        self.pauser.another()
        t.join(5)
        self.assertIn("Another call", got[0]["content"][0]["text"])

    def test_a_user_who_does_not_come_back(self):
        """The call returns in time, the next one waits again, and in the end
        the AI is told to end its turn."""
        self.key(0x110)
        with mock.patch.object(qh_pause, "PATIENCE_S", (("", 0.1),)), \
                mock.patch.object(qh_pause, "LEAST_WAIT_S", 0.1):
            texts = []
            for call in range(3):
                self.ctx["_call_at"] = time.monotonic()
                texts.append(self.pauser.wait()["content"][0]["text"])
        self.assertIn("the next call waits for them", texts[0])
        self.assertIn("the next call waits for them", texts[1])
        self.assertIn("End your turn now", texts[2])

    def test_no_app_is_kept_longer_than_it_waits(self):
        for name, seconds in (("claude-code", 1500), ("qwen-code", 500),
                              ("gemini-cli", 500), ("codex", 50), ("", 50)):
            self.ctx["client"] = name
            self.assertEqual(self.pauser.patience(), seconds)

    def test_a_sign_of_life_while_it_waits(self):
        self.ctx.update(_token="t", _call_at=time.monotonic() - 3)
        qh_pause.progress(self.ctx, "waiting")
        (note,) = self.sent
        self.assertEqual(note["params"]["progressToken"], "t")
        self.assertGreaterEqual(note["params"]["progress"], 3)


class StepTests(Case):
    """What happens to the step that was cut short."""

    def cut(self, first, then=None):
        """A step whose first try is cut short by a movement."""
        tries = []

        def do(args, ctx):
            tries.append(args)
            if len(tries) == 1:
                first(ctx)
                self.pauser.gate()
            return {"content": [{"type": "text", "text": "done."}]}
        return do, tries

    def test_it_is_done_again_after_a_movement(self):
        do, tries = self.cut(lambda ctx: self.pauser.on_move(90))
        result = self.step(do)
        self.assertEqual(result["content"][0]["text"], "done.")
        self.assertEqual(len(tries), 2)
        self.assertIn((300, 300), self.sent)  # what it was over is under it

    def test_a_tool_that_says_itself_what_is_left(self):
        """A form: the values that have no place yet, not all of them."""
        ran = []

        def fill(args, ctx):
            ran.append(args["values"])
            if len(ran) == 1:
                self.pauser.on_move(90)
                ctx["_left"] = {"values": {"City": "Leon"}}
                self.pauser.gate()
            return {"content": [{"type": "text", "text": "filled."}]}
        values = {"Name": "Ana", "City": "Leon"}
        result = self.step(fill, "fill", {"values": values})
        self.assertEqual(result["content"][0]["text"], "filled.")
        self.assertEqual(ran, [values, {"City": "Leon"}])

    def test_a_form_by_itself_that_fails_is_not_begun_a_third_time(self):
        """`fill` alone is a plan of one step, and that step has seen to the
        pause. The plan around it has nothing to go on with."""
        ran = []

        def run(hands, ctx, args):
            ran.append(args["values"])
            if len(ran) == 1:
                self.pauser.on_move(90)
                self.pauser.gate()
            return False, "'Next' does nothing", args
        self.ctx["_call_at"] = time.monotonic()
        with mock.patch.object(q.qh_fill, "run", run):
            result = q.TOOL_FUNCS["fill"]({
                "values": {"City": "Leon"}, "look_after": False}, self.ctx)
        self.assertIn("'Next' does nothing", result["content"][0]["text"])
        self.assertEqual(len(ran), 2)

    def test_a_replayed_step_that_fails_after_the_pause(self):
        """The tool has typed what was left. It is not typed from the start
        when something else goes wrong then."""
        ran, text = [], "hello world"

        @functools.partial(qh_pause.resumable, "type_text")
        def tool(args, ctx):
            ran.append(args["text"])
            if len(ran) == 1:
                ctx["_sent"] = types.SimpleNamespace(typed=5)
                self.pauser.on_move(90)
                self.pauser.gate()
            return {"isError": True, "content": [
                {"type": "text", "text": "another window is in front"}]}
        self.ctx["_call_at"] = time.monotonic()
        wrong = qh_pause.again(
            self.ctx, {"tool": "type_text", "args": {"text": text}},
            lambda: q._text_of(tool({"text": text, "look_after": False},
                                    self.ctx)))
        self.assertEqual(ran, ["hello world", " world"])
        self.assertIn("another window", wrong)

    def test_a_click_on_the_side_is_not_the_steps_own(self):
        """It closed a list. Then came the pause, before the click itself."""
        did, field = [], types.SimpleNamespace(count=0)
        finder = types.SimpleNamespace(entered=field)

        @qh_suggest.aside
        def close(hands, ctx, f):
            ctx["_sent"], ctx["_out"] = (0, 1, 1, 1), 7
            did.append("beside")

        def click(args, ctx):
            close(q, ctx, finder)
            if len(did) == 1:
                self.pauser.on_move(90)
            self.pauser.gate()
            did.append("Save")
            return {"content": [{"type": "text", "text": "done."}]}
        self.step(click)
        self.assertEqual(did, ["beside", "beside", "Save"])
        self.assertEqual(field.count, 7)  # it is looked at again

    def test_the_first_step_knows_its_field_after_the_pause(self):
        """Its list of suggestions may be open. This step has made the finder
        itself: there was nothing to keep before it."""
        field, seen = types.SimpleNamespace(count=0), []

        def note(ctx):
            f = ctx["_finder"] = qh_target.Finder(None, None, None, None)
            f.entered, f.before = field, "a picture"
            self.pauser.on_move(90)

        def do(args, ctx):
            if ctx.get("_finder"):
                seen.append((ctx["_finder"].entered, ctx["_finder"].before))
            return cut(args, ctx)
        cut, tries = self.cut(note)
        self.step(do)
        self.assertEqual(len(tries), 2)
        self.assertEqual(seen, [(field, None)])

    def test_what_is_seen_while_the_user_moves_does_not_count(self):
        field = qh_suggest.Field(None, 1.0, (0, 0, 9, 9))
        field.count, field.at = 0, 10.0
        finder = types.SimpleNamespace(entered=field, clock=lambda: 10.0)

        @qh_suggest.steady
        def look(f, ctx):
            f.entered.shows = False
            if not self.pauser.count:
                self.pauser.on_move(90)
            return "not there"
        with self.assertRaises(q.Paused):
            look(finder, self.ctx)
        self.assertIsNone(field.shows)
        self.assertTrue(self.goes_on())
        self.assertEqual(look(finder, self.ctx), "not there")
        self.ctx["_out"] = 1  # something was pressed since: not that field
        self.assertIsNone(look(finder, self.ctx))

    def test_a_program_that_is_not_paused_runs_once(self):
        do, tries = self.cut(lambda ctx: None)
        self.step(do)
        self.assertEqual(len(tries), 1)

    def click_there(self, ctx):
        self.pauser.on_move(90)
        self.saw()
        self.tap(0x110)
        until(lambda: self.pauser.did)

    def test_a_click_that_changed_nothing(self):
        do, tries = self.cut(self.click_there)
        self.assertNotIn("isError", self.step(do))
        self.assertEqual(len(tries), 2)

    def test_a_click_that_changed_the_page_is_told(self):
        def change(ctx):
            self.click_there(ctx)
            self.picture = np.full((1000, 1600, 3), 200, np.uint8)
        do, tries = self.cut(change)
        with mock.patch.object(q, "finder", lambda ctx: types.SimpleNamespace(
                reader=types.SimpleNamespace(read=lambda *a: []),
                forget=lambda: None, read_from=None, views=[])):
            result = self.step(do)
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("they clicked", text)
        self.assertIn("what is in the window changed", text)
        self.assertEqual(len(tries), 1)
        self.assertNotIn("_left", self.ctx)  # nothing of it was done

    def test_the_hands_bring_their_window_back(self):
        def leave(ctx):
            self.pauser.on_move(90)
            self.saw()
            self.front = MAIL  # the desktop gives it the focus: no click
        do, tries = self.cut(leave)
        self.assertNotIn("isError", self.step(do))
        self.assertEqual(self.focused, ["1"])
        self.assertEqual(len(tries), 2)

    def test_a_desktop_that_does_not_bring_it_back(self):
        asked = []

        def niri(*words):
            asked.append(words[-1])
            raise RuntimeError("busy")
        self.pauser.on_move(90)
        self.saw()
        self.front = MAIL
        self.tap(0x110)
        until(lambda: self.pauser.did)
        self.pauser.go()
        with mock.patch.object(q, "real_niri", niri):
            said = self.step()["content"][0]["text"]
        self.assertIn("did not come back in front, so this was not done", said)
        self.assertEqual(asked, ["1", "1"])  # it was asked twice

    def test_a_window_that_was_closed_is_told(self):
        def close(ctx):
            self.pauser.on_move(90)
            self.saw()
            self.front = MAIL
            self.tap(0x110)
            until(lambda: self.pauser.did)
            self.there = [MAIL]
            self.pauser.go()
        do, tries = self.cut(close)
        result = self.step(do)
        self.assertTrue(result["isError"])
        self.assertIn("is closed", result["content"][0]["text"])
        self.assertEqual(len(tries), 1)

    def test_blind_typing_does_not_go_on_after_a_click(self):
        """Nobody knows where the keyboard is in the window now."""
        do, tries = self.cut(self.click_there)
        result = self.step(do, "press", {"keys": "return"})
        self.assertIn("the keyboard may be somewhere else",
                      result["content"][0]["text"])
        self.assertEqual(len(tries), 1)


class LeftOverTests(unittest.TestCase):
    def test_a_click_that_went_out_is_not_done_again(self):
        args = {"points": [[1, 1], [2, 2], [3, 3]]}
        self.assertEqual(qh_pause.left_of("click", args, (1, 1, 3, 1), False),
                         {"points": [[3, 3]]})
        self.assertIsNone(qh_pause.left_of("click", args, (2, 1, 3, 1), False))
        self.assertEqual(qh_pause.left_of("click", args, None, False), args)

    def test_half_a_double_click_starts_anew(self):
        args = {"text": "Mail", "count": 2}
        self.assertEqual(qh_pause.left_of("click", args, (0, 1, 1, 2), False),
                         args)

    def test_many_clicks_are_counted(self):
        args = {"text": "+", "count": 9}
        left = qh_pause.left_of("click", args, (0, 4, 1, 9), False)
        self.assertEqual(left, dict(args, _clicked=4))
        again = qh_pause.left_of("click", left, (0, 9, 1, 9), False)
        self.assertIsNone(again)

    def test_the_rest_of_a_text(self):
        sent = types.SimpleNamespace(typed=5)
        self.assertEqual(qh_pause.left_of(
            "type_text", {"text": "hello world"}, sent, False),
            {"text": " world"})
        self.assertIsNone(qh_pause.left_of(
            "type_text", {"text": "hello"}, sent, False))
        # a field is emptied first, so it gets all of it again
        args = {"text": "hello world", "field": "Name"}
        self.assertEqual(qh_pause.left_of("type_text", args, sent, False),
                         args)
        # it had gone wrong: some may be elsewhere, the AI decides
        self.assertIsNone(qh_pause.left_of(
            "type_text", {"text": "hello world"}, sent, True))

    def test_a_program_that_was_started_is_not_started_again(self):
        self.assertIsNone(qh_pause.left_of("open_app", {}, True, False))
        self.assertEqual(qh_pause.left_of("open_app", {"a": 1}, None, False),
                         {"a": 1})

    def test_places_of_an_older_picture(self):
        ctx = {"map": types.SimpleNamespace(check=lambda x, y: (2 * x, 2 * y)),
               "marks": [{"pic_x": 5, "pic_y": 6}]}
        for name, args, want in (
                ("click", {"points": [[1, 2], [3, 4]]}, [(2, 4), (6, 8)]),
                ("click", {"mark": 1}, [(10, 12)]),
                ("click", {"text": "Save"}, []),
                ("drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
                 [(2, 4), (6, 8)]),
                ("scroll", {"x": 1, "y": 1}, [(2, 2)]),
                ("scroll", {}, [])):
            self.assertEqual(qh_pause.places(name, args, ctx), want)

    def test_how_long_it_was(self):
        self.assertEqual(qh_pause.span(99.4), "99 s")
        self.assertEqual(qh_pause.span(1500), "25 minutes")


class WatcherTests(unittest.TestCase):
    def test_no_pauser_without_a_banner(self):
        """Then a movement stops the AI, as before."""
        for change in ({"QWEN_HANDS_PAUSE": "0"}, {"QWEN_HANDS_NO_CUE": "1"}):
            ctx = {"fake": None}
            with mock.patch.dict(os.environ, change):
                self.assertIsInstance(q.new_latch(ctx), q.StopLatch)
            self.assertNotIn("pauser", ctx)

    def test_every_helper_does_nothing_without_one(self):
        ctx = {"pointer": None}
        qh_pause.gate(ctx)
        qh_pause.aim(ctx)
        qh_pause.seen(ctx)
        self.assertFalse(qh_pause.cut_short(ctx))
        self.assertFalse(qh_pause.noted_later(ctx))
        self.assertIsNone(qh_pause.ready(ctx, "click", {}))
        self.assertIsNone(qh_pause.away(ctx))
        self.assertEqual(qh_pause.steady(ctx, lambda: 5), 5)
        self.assertEqual(qh_pause.undisturbed(ctx, lambda: 6), 6)
        self.assertEqual(qh_pause.again(ctx, {}, lambda: "no"), "no")
        self.assertEqual(qh_pause.clock(ctx)(), 0.0)
        self.assertEqual(qh_pause.resumable("click", lambda a, c: a)(7, ctx), 7)


def lab_cases(test, file, *names):
    """Runs some cases of gym/FILE and fails with what they say."""
    folder = test.enterContext(tempfile.TemporaryDirectory(
        dir=os.environ.get("XDG_RUNTIME_DIR")))
    p = subprocess.run(
        [sys.executable, os.path.join(HERE, "gym", file)] +
        ["^%s$" % n for n in names], capture_output=True, text=True,
        timeout=170, env=dict(os.environ, LAB_OUT=folder))
    rows = [json.loads(line) for line in p.stdout.splitlines()
            if line.startswith("{")]
    test.assertEqual({r["case"] for r in rows}, set(names), p.stderr[-2000:])
    for r in rows:
        with test.subTest(r["case"]):
            test.assertEqual(r["result"], "ok", r["more"])


def lab_missing():
    return not (shutil.which("sway") and shutil.which("dbus-run-session") and
                shutil.which("grim") and shutil.which("qml6") and
                os.access(qh_hidden.SEAT, os.X_OK) and os.path.isdir(
                    "/usr/lib/qt6/qml/org/kde/layershell"))


@unittest.skipIf(lab_missing(), "needs sway, grim, qml6, layer-shell-qt and "
                 "hidden/build.sh")
class SelfTestTests(unittest.TestCase):
    """check.py --mouse"""

    def test_it_sees_the_users_mouse(self):
        """Where they pause the AI, the pause must not keep that to itself."""
        import check

        def watcher(ctx):
            def user():
                latch = q.new_latch(ctx)
                latch.on_move(5)
                latch.on_key("esc")
            threading.Timer(1.1, user).start()
        with mock.patch.object(q, "make_context", lambda fake: {"fake": None}), \
                mock.patch.object(q, "start_evdev_watcher", watcher), \
                mock.patch.object(q, "noctalia_popup", lambda: False), \
                mock.patch.object(q._popup, "command", lambda env=None: "qml"), \
                mock.patch.object(q, "desktop", return_value=types.
                                  SimpleNamespace(name="kde")), \
                mock.patch.object(check, "line") as line, \
                mock.patch("builtins.print"), mock.patch.dict(os.environ):
            os.environ.pop("QWEN_HANDS_NO_CUE", None)
            os.environ.pop("QWEN_HANDS_PAUSE", None)
            self.assertTrue(q.talks())
            check.your_input(q)
            self.assertTrue(q.talks())
        self.assertEqual([c[0] for c in line.call_args_list],
                         [(True, "your mouse", "seen"),
                          (True, "your Esc key", "seen")])


class DesktopTests(unittest.TestCase):
    """With real windows. All cases: python3 gym/pause.py"""

    def test_with_real_windows(self):
        lab_cases(self, "pause.py", "moved_while_typing_into_a_field",
                  "moved_while_two_fields_are_written_again",
                  "moved_while_the_last_field_is_written_again",
                  "moved_while_a_form_is_written_again",
                  "several_pauses", "clicked_and_the_page_changed",
                  "left_during_blind_typing", "stopped_during_a_pause",
                  "took_over_a_hidden_desktop", "never_comes_back")


if __name__ == "__main__":
    unittest.main()
