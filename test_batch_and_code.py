"""Tests for run_actions (several actions, one picture) and run_code."""

import os
import tempfile
import unittest
from unittest import mock

import qh_sandbox
from test_qwen_hands import Server


class RunActionsTests(unittest.TestCase):
    def setUp(self):
        self.s = Server(self, speed="instant")
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})
        self.s.call_tool("look")
        self.s.clear_actions()

    def kinds(self):
        return [a["kind"] for a in self.s.actions()]

    def test_runs_all_then_one_picture(self):
        r = self.s.call_tool("run_actions", {"actions": [
            {"tool": "click", "args": {"points": [[100, 100]]}},
            {"tool": "click", "args": {"points": [[200, 100]], "button": "right"}},
            {"tool": "type_text", "args": {"text": "hi"}},
        ]})
        self.assertFalse(r.get("isError"), r)
        self.assertEqual(sum(1 for c in r["content"] if c["type"] == "image"), 1)
        self.assertIn("ran 3 actions", r["content"][0]["text"])
        self.assertEqual(self.kinds().count("grim"), 1)  # one picture only
        downs = [a for a in self.s.actions() if a["kind"] == "button" and a["down"]]
        self.assertEqual([a["button"] for a in downs], ["left", "right"])

    def test_stops_at_first_failure_and_says_which(self):
        r = self.s.call_tool("run_actions", {"actions": [
            {"tool": "click", "args": {"points": [[100, 100]]}},
            {"tool": "click", "args": {"points": [[99999, 5]]}},
            {"tool": "click", "args": {"points": [[300, 100]]}},
        ]})
        self.assertTrue(r.get("isError"))
        self.assertIn("action 2 of 3 (click) failed", r["content"][0]["text"])
        downs = [a for a in self.s.actions() if a["kind"] == "button" and a["down"]]
        self.assertEqual(len(downs), 1)

    def test_rejects_unknown_tool(self):
        r = self.s.call_tool("run_actions", {"actions": [{"tool": "look"}]})
        self.assertTrue(r.get("isError"))
        self.assertIn("tool must be one of", r["content"][0]["text"])

    def test_checks_every_action_before_running_any(self):
        r = self.s.call_tool("run_actions", {"actions": [
            {"tool": "click", "args": {"points": [[100, 100]]}},
            {"tool": "windows"}]})
        self.assertTrue(r.get("isError"))
        self.assertIn("nothing ran", r["content"][0]["text"])
        self.assertNotIn("button", self.kinds())

    def test_a_look_in_a_plan_is_no_mistake(self):
        r = self.s.call_tool("run_actions", {"look_after": '"small"',
                                             "actions": [
            {"tool": "click", "args": {"points": [[100, 100]]}},
            {"tool": "look", "args": {}}]})  # the answer shows it anyway
        self.assertFalse(r.get("isError"), r["content"])
        self.assertIn("button", self.kinds())

    def test_only_a_plan_says_that_its_last_step_changed_nothing(self):
        import qwen_hands as q
        said = {"content": [{"type": "text", "text": "the picture"}]}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ctx = q.make_context(os.path.join(folder.name, "log"))
        with mock.patch.object(q, "settle", return_value=False), \
                mock.patch.object(q, "tool_look", side_effect=lambda *a: {
                    "content": list(said["content"])}):
            one = q.tool_open_app({"command": "true"}, ctx)
            plan = q.tool_run_actions({"actions": [
                {"tool": "move", "args": {"x": 5, "y": 5}},
                {"tool": "move", "args": {"x": 9, "y": 9}}]}, ctx)
        self.assertNotIn("changed nothing", q._text_of(one))
        self.assertIn("The last step changed nothing", q._text_of(plan))

    def test_settle_rules(self):
        import qwen_hands as q
        click = {"tool": "click"}
        key = {"tool": "press", "args": {"keys": "Down"}}
        self.assertTrue(q._settle_after(click, click))         # a menu may open
        self.assertFalse(q._settle_after(key, key))            # arrows in a row
        self.assertTrue(q._settle_after(key, {"tool": "type_text"}))
        self.assertTrue(q._settle_after({"tool": "press", "args": {"keys": "ctrl+t"}}, key))
        self.assertTrue(q._settle_after({"tool": "press", "args": {"keys": "Return"}}, key))
        self.assertFalse(q._settle_after({"tool": "move"}, click))
        self.assertFalse(q._settle_after(dict(click, settle=False), click))
        self.assertTrue(q._settle_after(dict(key, settle=True), key))

    def test_small_picture_after(self):
        r = self.s.call_tool("run_actions", {"look_after": "small", "actions": [
            {"tool": "click", "args": {"points": [[100, 100]]}}]})
        self.assertFalse(r.get("isError"), r)
        self.assertIn("640x", r["content"][-1]["text"])

    def test_refused_while_stopped(self):
        self.s.request("test/stop")
        r = self.s.call_tool("run_actions", {"actions": [
            {"tool": "click", "args": {"points": [[100, 100]]}}]})
        self.assertTrue(r.get("isError"))
        self.assertNotIn("button", self.kinds())


@unittest.skipUnless(qh_sandbox.available(), "no sandbox tool")
class RunCodeTests(unittest.TestCase):
    def setUp(self):
        self.s = Server(self, speed="instant")
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})
        self.s.call_tool("look")  # map = scaled picture; run_code must not use it
        self.s.clear_actions()

    def text(self, r):
        return "\n".join(c["text"] for c in r["content"] if c["type"] == "text")

    def test_clicks_in_screen_pixels_in_a_loop(self):
        r = self.s.call_tool("run_code", {"code":
            "for x in (10, 20, 30):\n api.click(points=[[x, 40]])\nprint('ok')"})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertIn("ok", self.text(r))
        moves = [(a["x"], a["y"]) for a in self.s.actions() if a["kind"] == "pointer"]
        for x in (10, 20, 30):
            self.assertIn((x, 40), moves)  # screen pixels, not picture pixels

    def test_grab_gives_an_image(self):
        r = self.s.call_tool("run_code", {"code":
            "g = api.grab(region=[0, 0, 50, 40])\nprint(g['image'].size, g['x'])"})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertIn("(50, 40) 0", self.text(r))

    def test_no_picture_of_the_screen_stays_behind(self):
        run = self.enterContext(tempfile.TemporaryDirectory())
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run}):
            s = Server(self, speed="instant")
        self.addCleanup(s.close)
        r = s.call_tool("run_code", {"look_after": False, "code":
            "import os\napi.grab()\nprint(os.listdir('/work'))\n"
            "open('/work/mine.txt', 'w').write('x')"})
        self.assertIn(".grab.png", self.text(r))
        self.assertEqual(os.listdir(os.path.join(run, "qwen-hands-work")),
                         ["mine.txt"])

    def test_failed_call_raises_inside(self):
        r = self.s.call_tool("run_code", {"code":
            "try:\n api.click(points=[[999999, 1]])\nexcept SandboxError as e:\n print('caught')"})
        self.assertIn("caught", self.text(r))

    def test_map_restored_after_run(self):
        self.s.call_tool("run_code", {"code": "api.wait(ms=1)"})
        r = self.s.call_tool("click", {"points": [[1279, 719]], "look_after": False})
        self.assertFalse(r.get("isError"), r)  # picture coordinates work again

    def test_refused_while_stopped(self):
        self.s.request("test/stop")
        r = self.s.call_tool("run_code", {"code": "api.click(points=[[1, 1]])"})
        self.assertTrue(r.get("isError"))

    def test_window_is_focused_first(self):
        r = self.s.call_tool("run_code", {"window": 12, "code":
            "api.press(keys='Down')\nprint('pressed')"})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertIn("pressed", self.text(r))
        r = self.s.call_tool("windows")
        self.assertIn("12", self.text(r))

    def test_focus_inside_program_is_not_a_stray_move(self):
        r = self.s.call_tool("run_code", {"code":
            "api.focus(id=12)\napi.press(keys='Down')\nprint('ok')"})
        self.assertFalse(r.get("isError"), self.text(r))

    def test_windows_and_elements_are_lists(self):
        """They were texts, and a loop over one goes letter by letter."""
        s = Server(self, elements=[{"role": "button", "name": "OK", "x": 1,
                                    "y": 2, "width": 3, "height": 4}])
        self.addCleanup(s.close)
        r = s.call_tool("run_code", {"look_after": False, "code":
            "print([w['id'] for w in api.windows() if w['id'] == 12])\n"
            "print([e['name'] for e in api.elements()])"})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertIn("[12]\n['OK']", self.text(r))

    def test_returns_a_picture_after(self):
        r = self.s.call_tool("run_code", {"code": "print('hi')"})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertEqual(sum(1 for c in r["content"] if c["type"] == "image"), 1)
        r = self.s.call_tool("run_code", {"code": "print('hi')", "look_after": False})
        self.assertEqual(sum(1 for c in r["content"] if c["type"] == "image"), 0)

    def test_grab_is_lossless(self):
        r = self.s.call_tool("run_code", {"look_after": False, "code":
            "g = api.grab(region=[0, 0, 8, 8])\nprint(g['image'].format, sorted(set(g['image'].convert('RGB').getdata()))[:2])"})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertNotIn("JPEG", self.text(r))

    def test_skill_saved_listed_and_run_with_args(self):
        code = "# clicks a point given in args\napi.click(points=[[args['x'], 40]])\nprint('at', args['x'])"
        r = self.s.call_tool("run_code", {"code": code, "args": {"x": 11},
                                          "save_as": "tap", "look_after": False})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertIn("Saved as skill 'tap'", self.text(r))
        tools = self.s.request("tools/list")["result"]["tools"]
        desc = [t for t in tools if t["name"] == "run_code"][0]["description"]
        self.assertIn("Saved skills: tap.", desc)
        self.assertNotIn("clicks a point", desc)  # a comment is not ours to repeat
        r = self.s.call_tool("run_code", {"skill": "tap", "args": {"x": 33},
                                          "look_after": False})
        self.assertFalse(r.get("isError"), self.text(r))
        self.assertIn("at 33", self.text(r))
        moves = [(a["x"], a["y"]) for a in self.s.actions() if a["kind"] == "pointer"]
        self.assertIn((33, 40), moves)

    def test_only_this_user_can_read_a_skill(self):
        folder = os.path.join(self.s.home, ".local", "share", "qwen-hands",
                              "skills")
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        for code in "print('one')", "print('two')":  # a new one, and again
            self.s.call_tool("run_code", {"code": code, "save_as": "mine",
                                          "look_after": False})
        self.assertEqual(os.listdir(folder), ["mine.py"])
        path = os.path.join(folder, "mine.py")
        self.assertEqual([os.stat(p).st_mode & 0o777 for p in (folder, path)],
                         [0o700, 0o600])
        with open(path) as f:
            self.assertEqual(f.read(), "print('two')\n")

    def test_skills_import_each_other(self):
        self.s.call_tool("run_code", {"code": "# helper\nVALUE = 7\nprint('x')",
                                      "save_as": "helper", "look_after": False})
        r = self.s.call_tool("run_code", {"code": "import helper\nprint(helper.VALUE)",
                                          "look_after": False})
        self.assertIn("7", self.text(r))

    def test_failed_program_is_not_saved(self):
        r = self.s.call_tool("run_code", {"code": "1/0", "save_as": "bad",
                                          "look_after": False})
        self.assertIn("Not saved", self.text(r))
        r = self.s.call_tool("run_code", {"skill": "bad"})
        self.assertTrue(r.get("isError"))
        self.assertIn("no skill named", self.text(r))

    def test_bad_code_reports_error(self):
        r = self.s.call_tool("run_code", {"code": "1/0"})
        self.assertTrue(r.get("isError"))
        self.assertIn("ZeroDivisionError", self.text(r))


class ZoomTests(unittest.TestCase):
    def test_plain_look_zooms_back_out(self):
        s = Server(self, speed="instant")
        self.addCleanup(s.close)
        s.request("initialize", {"protocolVersion": "2024-11-05"})
        s.call_tool("look")
        r = s.call_tool("look", {"region": [0, 0, 100, 100]})
        self.assertNotIn("1280x720", r["content"][-1]["text"])
        r = s.call_tool("look")
        self.assertIn("1280x720", r["content"][-1]["text"])


class InternalsTests(unittest.TestCase):
    """Real-mode helpers, tested without a screen."""

    def ctx(self):
        import qwen_hands as q
        screen = type("S", (), {"width": 100, "height": 400})()
        m = type("M", (), {"rect": (0, 0, 100, 400)})()
        return {"fake": None, "map": m, "screen": screen, "speed": "instant"}

    def run_settle(self, frames, base):
        import qwen_hands as q
        ctx = self.ctx()
        seq = iter(frames)
        last = [None]
        def probe(c, rect, store=True):
            last[0] = next(seq, last[0])
            return (last[0],)
        old = q._probe
        q._probe = probe
        try:
            if base is not None:
                ctx["_base"] = ((0, 0, 100, 400), (base,))
            return q.settle(ctx)
        finally:
            q._probe = old

    def test_settle_knows_no_change(self):
        self.assertIs(self.run_settle([1], base=1), False)

    def test_settle_sees_a_change_already_over(self):
        self.assertIs(self.run_settle([2], base=1), True)

    def test_settle_without_baseline_cannot_tell(self):
        self.assertIsNone(self.run_settle([1], base=None))

    def test_settle_ignores_a_tile_that_animates_by_itself(self):
        import qwen_hands as q
        ctx = self.ctx()
        n = [0]
        def probe(c, rect, store=True):  # tile 0 blinks forever, tile 1 changes once
            n[0] += 1
            return (n[0], 1 if n[0] < 2 else 2)
        old = q._probe
        q._probe = probe
        try:
            ctx["_base"] = ((0, 0, 100, 400), (0, 1))
            t = __import__("time").monotonic()
            self.assertIs(q.settle(ctx), True)
            self.assertLess(__import__("time").monotonic() - t, 0.9)  # not the 1 s cap
        finally:
            q._probe = old

    def test_ppm_pixels(self):
        import qwen_hands as q
        self.assertEqual(q.ppm_pixels(b"P6\n3 2\n255\n" + bytes(18)), (3, 2, 11))
        self.assertEqual(q.ppm_pixels(b"P6 # c\n3 2 255\n" + bytes(18))[:2], (3, 2))

    def test_unchanged_screen_gives_text_not_picture(self):
        import qwen_hands as q
        old = q.settle
        q.settle = lambda ctx: False
        try:
            r = q.finish({}, True, "done.")
        finally:
            q.settle = old
        self.assertEqual([c["type"] for c in r["content"]], ["text"])
        self.assertIn("did not change", r["content"][0]["text"])

    def test_a_picture_does_not_replace_the_words(self):
        """open_app's window id and the notes were lost when there was one."""
        import tempfile
        import qwen_hands as q
        with tempfile.TemporaryDirectory() as tmp:
            ctx = q.make_context(os.path.join(tmp, "log"))
            ctx["_notes"] = ["'Open' was there 2 times"]
            r = q.finish(ctx, True, "started: kwrite.")
            self.assertEqual([c["type"] for c in r["content"]],
                             ["text", "image", "text"])
            self.assertEqual(r["content"][0]["text"], "started: kwrite. Note: "
                             "'Open' was there 2 times.")
            r = q.finish(ctx, True, "done.")
            self.assertEqual(r["content"][0]["type"], "image")

    def test_a_plan_that_ends_with_a_wait_is_not_called_unchanged(self):
        """The click's effect was over before the wait began: the model was
        told "did not change" and had to look again."""
        import tempfile
        from unittest import mock
        import qwen_hands as q
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(q, "settle", return_value=False):
            ctx = q.make_context(os.path.join(tmp, "log"))
            click = {"tool": "click", "args": {"points": [[5, 5]]}}
            wait = {"tool": "wait", "args": {"ms": 1}}
            for actions, kind in (([click, wait], "image"), ([click], "text")):
                r = q.tool_run_actions({"actions": actions}, ctx)
                self.assertIn(kind, [c["type"] for c in r["content"]])
                self.assertEqual("did not change" in str(r["content"][0].get(
                    "text")), kind == "text")

    def test_niri_watch_follows_focus_and_layout(self):
        import qwen_hands as q
        w = q.NiriWatch()
        self.assertEqual(w.focused_window(), (False, None))
        w.apply({"WindowsChanged": {"windows": [
            {"id": 1, "is_focused": True, "title": "a"},
            {"id": 2, "is_focused": False, "title": "b"}]}})
        self.assertEqual(w.focused_window()[1]["id"], 1)
        g = w.generation
        w.apply({"WindowFocusChanged": {"id": 2}})
        self.assertEqual(w.focused_window()[1]["id"], 2)
        self.assertTrue(w.focused_window()[1]["is_focused"])
        self.assertGreater(w.generation, g)
        w.apply({"WindowClosed": {"id": 2}})
        self.assertEqual(w.focused_window(), (True, None))
        w.apply({"KeyboardLayoutsChanged": {"keyboard_layouts": {
            "names": ["Spanish", "English (US)"], "current_idx": 0}}})
        w.apply({"KeyboardLayoutSwitched": {"idx": 1}})
        self.assertEqual(w.keyboard_layout(), (("Spanish", "English (US)"), 1))


if __name__ == "__main__":
    unittest.main()
