"""Replay, on a pretend desktop: a picture that reacts to clicks and keys."""

import io
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

import qwen_hands as q


class Desk:
    """A window with a button; a click on it opens a second page."""

    def __init__(self):
        rng = np.random.default_rng(4)
        self.back = np.full((720, 1280, 3), 40, dtype=np.uint8)
        self.buttons = [rng.integers(60, 255, (50, 120, 3)).astype(np.uint8)
                        for _ in range(3)]
        self.at = [(300, 200), (600, 400)]
        self.page = 0
        self.late = 0      # grabs before a new page shows
        self.clicks, self.typed = [], []

    def grim(self, x, y, w, h):
        a = self.back.copy()
        page = self.page
        if self.late:
            self.late -= 1
            page = -1
        if 0 <= page < len(self.at):
            bx, by = self.at[page]
            a[by:by + 50, bx:bx + 120] = self.buttons[page]
        buf = io.BytesIO()
        Image.fromarray(a[y:y + h, x:x + w]).save(buf, format="PNG")
        return buf.getvalue()

    def press(self, x, y):
        self.clicks.append((x, y))
        if self.page < len(self.at):
            bx, by = self.at[self.page]
            if bx <= x < bx + 120 and by <= y < by + 50:
                self.page += 1


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctx = q.make_context(os.path.join(self.tmp.name, "log"))
        self.desk = Desk()
        self.ctx["_record_fake"] = True
        self.ctx["screen"].width, self.ctx["screen"].height = 1280, 720
        self.ctx["map"].refresh_default()
        fake = self.ctx["fake"]
        pointer = self.ctx["pointer"]
        self.pos = (0, 0)

        def glide(x, y, _s):
            self.pos = (x, y)
        self.focus = {"id": 1, "app_id": "app", "title": "A"}
        for target, name, value in (
                (q, "REPLAYS_DIR", os.path.join(self.tmp.name, "replays")),
                (q, "SPOT_WAIT_S", 2.5),
                (q, "focused_window", lambda c, fresh=False: dict(self.focus)),
                (fake, "grim", self.desk.grim),
                (pointer, "glide", glide),
                (pointer, "press", lambda b: self.desk.press(*self.pos)),
                (pointer, "release", lambda b: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, tool, /, **args):
        r = q.handle({"id": 1, "method": "tools/call", "params": {
            "name": tool, "arguments": args}}, self.ctx)["result"]
        return " ".join(c.get("text", "") for c in r["content"]), \
            bool(r.get("isError"))

    def do_task(self):
        self.call("open_app", command="demo", look_after=False)
        for x, y in ((360, 225), (660, 425)):
            text, error = self.call("click", points=[[x, y]], look_after=False)
            self.assertFalse(error, text)
        self.call("type_text", text="hello", look_after=False)
        self.assertEqual(self.desk.page, 2)

    def saved(self):
        self.do_task()
        text, error = self.call("replay", save="demo")
        self.assertFalse(error, text)
        self.desk.page, self.desk.clicks = 0, []
        return text

    def test_the_same_steps_run_again(self):
        self.assertIn("4 steps", self.saved())
        text, error = self.call("replay", name="demo", look_after=False)
        self.assertFalse(error, text)
        self.assertEqual(self.desk.clicks, [(360, 225), (660, 425)])

    def test_the_answer_with_a_picture_says_it_ran(self):
        self.saved()
        text, error = self.call("replay", name="demo")
        self.assertFalse(error, text)
        self.assertIn("replayed 'demo': 4 steps in", text)

    def test_a_button_that_moved_is_found(self):
        self.saved()
        self.desk.at = [(900, 77), (41, 600)]
        text, error = self.call("replay", name="demo", look_after=False)
        self.assertFalse(error, text)
        self.assertEqual(self.desk.clicks, [(960, 102), (101, 625)])

    def test_a_slow_app_is_waited_for(self):
        self.saved()
        self.desk.late = 6
        text, error = self.call("replay", name="demo", look_after=False)
        self.assertFalse(error, text)
        self.assertEqual(self.desk.page, 2)

    def test_nothing_is_clicked_when_it_looks_different(self):
        self.saved()
        self.desk.buttons[1] = self.desk.buttons[2]
        text, error = self.call("replay", name="demo", look_after=False)
        self.assertTrue(error)
        self.assertIn("step 3 of 4", text)
        self.assertEqual(self.desk.clicks, [(360, 225)])

    def test_two_that_look_the_same_are_not_guessed(self):
        self.saved()
        self.desk.at[0] = (900, 77)
        self.desk.back[500:550, 100:220] = self.desk.buttons[0]
        self.call("replay", name="demo", look_after=False)
        self.assertEqual(self.desk.clicks, [])

    def test_input_waits_for_its_app(self):
        self.saved()
        self.focus["app_id"] = "other"
        text, error = self.call("replay", name="demo", look_after=False)
        self.assertTrue(error)
        self.assertIn("app does not have the focus", text)
        self.assertEqual(self.desk.clicks, [])

    def test_a_stop_ends_it(self):
        self.saved()
        press = self.desk.press

        def stop(x, y):
            press(x, y)
            self.ctx["stopped"] = True
        with mock.patch.object(self.ctx["pointer"], "press",
                               lambda b: stop(*self.pos)):
            text, error = self.call("replay", name="demo")
        self.assertTrue(error)
        self.assertIn("The user took over", text)
        self.assertEqual(len(self.desk.clicks), 1)

    def test_other_texts_and_left_out_steps(self):
        self.do_task()
        text, _ = self.call("replay", save="demo", skip=[2])
        self.assertIn("3 steps", text)
        steps = q.load_replay("demo")
        self.assertEqual([s["tool"] for s in steps],
                         ["open_app", "click", "type_text"])
        self.desk.page = 1
        with mock.patch.dict(q.TOOL_FUNCS, type_text=lambda a, c:
                             self.desk.typed.append(a["text"]) or
                             {"content": [{"type": "text", "text": "ok"}]}):
            text, error = self.call("replay", name="demo", texts=["bye"],
                                    look_after=False)
        self.assertFalse(error, text)
        self.assertEqual(self.desk.typed, ["bye"])
        self.assertTrue(self.call("replay", name="demo", texts=[])[1])

    def test_only_the_user_can_read_the_file(self):
        self.saved()
        path = q.replay_path("demo")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_bad_names_and_files(self):
        self.assertTrue(self.call("replay", save="../x")[1])
        self.assertTrue(self.call("replay", name="nope")[1])
        self.assertTrue(self.call("replay")[1])
        self.assertTrue(self.call("replay", save="empty")[1])
        os.makedirs(q.REPLAYS_DIR, exist_ok=True)
        with open(q.replay_path("odd"), "w") as f:
            json.dump({"steps": [{"tool": "set_speed", "args": {},
                                  "spots": []}]}, f)
        self.assertTrue(self.call("replay", name="odd")[1])

    def test_replaying_and_programs_do_not_record_twice(self):
        self.saved()
        before = len(self.ctx["_steps"])
        self.call("replay", name="demo", look_after=False)
        self.assertEqual(len(self.ctx["_steps"]), before)
        self.call("run_actions", actions=[
            {"tool": "press", "args": {"keys": "a"}}], look_after=False)
        self.assertEqual(len(self.ctx["_steps"]), before + 1)


if __name__ == "__main__":
    unittest.main()
