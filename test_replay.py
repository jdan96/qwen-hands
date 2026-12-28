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
        self.reader = q.finder(self.ctx).reader = mock.Mock()
        self.reader.error.return_value = None  # it can read, but these
        self.reader.label_at.return_value = None  # buttons have no words
        self.reader.field_at.return_value = None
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

    def test_the_map_is_asked_only_when_a_picture_goes_out(self):
        """To know the program in front costs a few ms, in every call."""
        with mock.patch.object(q, "maps_do", return_value=None) as maps:
            def told():
                some = [c[0][1] for c in maps.call_args_list]
                maps.reset_mock()
                return "words" in some
            self.call("click", points=[[360, 225]], look_after=False)
            self.call("move", x=300, y=300)
            self.call("windows")
            self.assertFalse(told())
            self.call("look")
            self.assertTrue(told())
            self.call("click", points=[[660, 425]])
            self.assertTrue(told())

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
        self.assertIn("2 of the 4 steps ran.", text)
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

    def test_earlier_tasks_are_not_saved_on_a_guess(self):
        for text in ("my password", "a", "b"):
            self.call("type_text", text=text, look_after=False)
        text, error = self.call("replay", save="demo")
        self.assertTrue(error)
        self.assertIn("last=N", text)
        self.assertFalse(os.path.exists(q.replay_path("demo")))
        text, error = self.call("replay", save="demo", last=2)
        self.assertFalse(error, text)
        with open(q.replay_path("demo")) as f:
            self.assertNotIn("password", f.read())
        self.assertIn("in place of the older one",
                      self.call("replay", save="demo", last=1)[0])
        self.assertTrue(self.call("replay", save="demo", last=0)[1])

    def test_nothing_is_saved_when_no_label_can_be_read(self):
        """By their pictures alone "Cancel" and "Delete" look the same."""
        self.do_task()
        self.reader.error.return_value = "Tesseract is not installed"
        text, error = self.call("replay", save="demo")
        self.assertTrue(error)
        self.assertIn("Tesseract is not installed", text)
        self.assertEqual(q.list_replays(), [])

    def test_one_from_before_labels_is_not_run(self):
        self.saved()
        path = q.replay_path("demo")
        with open(path, encoding="utf-8") as f:
            old = dict(json.load(f), version=1)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(old, f)
        self.assertTrue(self.call("replay", name="demo")[1])
        self.assertEqual(self.desk.clicks, [])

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


class LabelDesk:
    """Buttons that differ only in their thin letters, as real ones do."""

    def __init__(self):
        self.labels, self.zoom = [("Cancel", 300, 210)], 1
        self.names, self.clicks = [], []

    def grim(self, x, y, w, h):
        a = np.full((720 * self.zoom, 1280 * self.zoom, 3), 230, np.uint8)
        for text, lx, ly in self.labels:
            if text not in self.names:
                self.names.append(text)
            lx, ly = lx * self.zoom, ly * self.zoom
            a[ly, lx] = (1, self.names.index(text) + 1, 77)  # for Marks
            for i, c in enumerate(text):  # a stroke or two per letter
                a[ly + 2:ly + 12, lx + 9 * i + ord(c) % 7] = 30
        x, y, w, h = (v * self.zoom for v in (x, y, w, h))
        buf = io.BytesIO()
        Image.fromarray(a[y:y + h, x:x + w]).save(buf, format="PNG")
        return buf.getvalue()

    def press(self, x, y):
        self.clicks.append((x, y))


class ReplayByLabelTests(unittest.TestCase):
    """What a replay must find again, and what it must not touch."""

    def setUp(self):
        import qh_target
        import qh_text
        with mock.patch(__name__ + ".Desk", LabelDesk):
            ReplayTests.setUp(self)
        desk, self.sent = self.desk, []

        class Marks(qh_text.Reader):  # reads the marks, not the letters
            def error(self):
                return None

            def read(self, rgb, scale=1.0, stop=None):
                ys, xs = np.nonzero((rgb[..., 0] == 1) & (rgb[..., 2] == 77))
                out = []
                for y, x in zip(ys, xs):
                    t = desk.names[rgb[y, x, 1] - 1]
                    out.append(qh_text.Piece(t, int(x), int(y), 9 * len(t), 14,
                                             95, ((t, int(x), 9 * len(t)),)))
                return out
        q.finder(self.ctx).reader = Marks()
        self.windows = [dict(self.focus)]
        self.ctx["fake"].windows = self.windows

        def send(kind):
            def func(args, ctx):
                self.sent.append((kind, self.focus.get("title")))
                return {"content": [{"type": "text", "text": "ok"}]}
            return func

        def focus(args, ctx):
            self.focus = next(dict(w) for w in self.windows
                              if w["id"] == args["id"])
            return {"content": [{"type": "text", "text": "ok"}]}
        for patch in (mock.patch.dict(q.TOOL_FUNCS, focus=focus, **{
                          k: q.recorded(k, send(k)) for k in (
                              "type_text", "press", "run_code")}),
                      mock.patch.object(q, "tool_focus", focus),
                      mock.patch.object(q, "SPOT_WAIT_S", 0.4),
                      mock.patch.object(qh_target, "STILL_S", 0.2)):
            patch.start()
            self.addCleanup(patch.stop)

    call = ReplayTests.call

    def replay(self):
        self.desk.clicks, self.sent[:] = [], []
        return self.call("replay", name="demo", look_after=False)

    def save_click(self):
        self.call("open_app", command="demo", look_after=False)
        text, error = self.call("click", points=[[327, 217]], look_after=False)
        self.assertFalse(error, text)
        self.assertFalse(self.call("replay", save="demo")[1])

    def test_not_a_button_with_another_label(self):
        self.save_click()
        for other in ("Delete", "Accept"):
            self.desk.labels = [(other, 300, 210)]
            text, error = self.replay()
            self.assertTrue(error, other)
            self.assertEqual(self.desk.clicks, [], other)

    def test_the_label_is_found_where_it_is_now(self):
        self.save_click()
        self.desk.labels = [("Delete", 300, 210), ("Cancel", 700, 420)]
        text, error = self.replay()
        self.assertFalse(error, text)
        (x, y), = self.desk.clicks
        self.assertTrue(700 <= x <= 754 and 420 <= y <= 434, (x, y))

    def test_a_screen_with_more_pixels_than_points(self):
        self.desk.zoom = 2
        self.save_click()
        text, error = self.replay()
        self.assertFalse(error, text)
        (x, y), = self.desk.clicks
        self.assertTrue(300 <= x <= 354 and 210 <= y <= 224, (x, y))

    def test_what_was_typed_in_a_launcher_goes_into_no_window(self):
        self.call("press", keys="super+space", look_after=False)
        app, self.focus = self.focus, {}
        self.call("type_text", text="kwrite", look_after=False)
        self.assertFalse(self.call("replay", save="demo", last=2)[1])
        self.focus = app  # this time the launcher does not open
        text, error = self.replay()
        self.assertTrue(error)
        self.assertEqual([kind for kind, _ in self.sent], ["press"])

    def test_not_into_a_window_that_was_open_before(self):
        old, new = dict(self.focus, title="AI chat"), \
            dict(self.focus, id=2, title="new")
        self.focus, self.windows[:] = old, [old]
        self.call("open_app", command="demo", look_after=False)
        self.focus, self.windows[:] = new, [old, new]
        self.call("type_text", text="rm -r build", look_after=False)
        self.call("replay", save="demo")
        self.focus, self.windows[:] = old, [old]  # the new one does not come
        text, error = self.replay()
        self.assertTrue(error)
        self.assertIn("open before", text)
        self.assertEqual(self.sent, [])

    def test_the_right_one_of_two_windows(self):
        a, b = dict(self.focus, title="secret notes"), \
            dict(self.focus, id=2, title="draft")
        self.focus, self.windows[:] = a, [a, b]
        self.call("open_app", command="demo", look_after=False)
        self.focus = b
        self.call("run_code", code="1", window=2, look_after=False)
        self.call("type_text", text="hello", look_after=False)
        self.call("replay", save="demo")
        self.focus = a
        text, error = self.replay()
        self.assertFalse(error, text)
        self.assertEqual(self.sent, [("run_code", "draft"),
                                     ("type_text", "draft")])


if __name__ == "__main__":
    unittest.main()
