"""Tests for the banner: what it is told about the plan, what it never shows,
and that it does not get in the way of finding words."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

import numpy as np

import qwen_hands as q


class Case(unittest.TestCase):
    def setUp(self):
        self.popup = q.Popup()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.popup.path = os.path.join(folder, "state")
        self.proc = mock.Mock()
        self.proc.poll.return_value = None
        cue = {"state": "busy", "last": 0.0, "running": 0,
               "thread": object(), "lock": threading.Lock()}
        for p in (mock.patch.object(q, "_popup", self.popup),
                  mock.patch.object(q, "_cue", cue),
                  mock.patch.object(q, "noctalia_popup", return_value=False),
                  mock.patch.object(q, "banner_top", return_value=0),
                  mock.patch.object(q, "SHOW", False),
                  mock.patch.object(q, "desktop", return_value=types.
                                    SimpleNamespace(name="kde")),
                  mock.patch.object(self.popup, "command", return_value="qml6"),
                  mock.patch.object(q.subprocess, "Popen",
                                    return_value=self.proc)):
            p.start()
            self.addCleanup(p.stop)

    def state(self):
        with open(self.popup.path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        return lines[3], json.loads(lines[5])

    def run_plan(self, actions, results=None):
        """run_actions with stand-ins for the tools: the views it wrote."""
        views, write = [], self.popup._write

        def seen():
            write()
            views.append(json.loads(json.dumps(self.popup.view)))
        self.popup.show(True)
        results = iter(results or ())
        ok = {"content": [{"type": "text", "text": "done"}]}

        def tool(args, ctx):
            return next(results, ok)
        ctx = {"fake": None}
        with mock.patch.object(self.popup, "_write", seen), \
                mock.patch.dict(q.TOOL_FUNCS, click=tool, type_text=tool,
                                press=tool), \
                mock.patch.object(q, "finder"), \
                mock.patch.object(q, "settle_begin"), \
                mock.patch.object(q, "settle"), \
                mock.patch.object(q, "note_focus"), \
                mock.patch.object(q, "tool_look", return_value=dict(ok)):
            result = q.tool_run_actions(
                {"actions": actions, "look_after": False}, ctx)
        return result, views


PLAN = [{"tool": "click", "args": {"text": ["Continue", "Next"]}},
        {"tool": "type_text", "args": {"field": "Password", "text": "hunter2"}},
        {"tool": "press", "args": {"keys": "return"}}]


class PlanTests(Case):
    def test_the_whole_plan_is_known_at_the_first_step(self):
        _, views = self.run_plan(PLAN)
        first = views[0]
        self.assertEqual(first["steps"], [["click", "Continue"],
                                          ["type in", "Password"],
                                          ["press", "⏎"]])
        self.assertTrue(first["ahead"])
        on = [(v["at"], v["phase"]) for v in views]
        for want in ((0, "seek"), (1, "seek"), (2, "lock"), (2, "done")):
            self.assertIn(want, on)

    def test_what_is_typed_is_never_shown(self):
        _, views = self.run_plan(PLAN)
        self.assertNotIn("hunter2", json.dumps(views))
        self.assertEqual(q.step_words("type_text", {"text": "hunter2"}),
                         ["type", "7 characters"])

    def test_why_it_is_stuck_in_a_few_words(self):
        result, views = self.run_plan(PLAN, [q.err_result(
            "'Continue' is not on the screen as a whole label; similar: "
            "'Continue shopping'. In view: a | b.")])
        self.assertTrue(result["isError"])
        self.assertEqual((views[-1]["phase"], views[-1]["note"]),
                         ("fail", "'Continue' is not on the screen"))

    def test_single_actions_show_the_last_few_and_no_plan(self):
        self.popup.show(True)
        for keys in "abcdef":
            q._cue["key_at"] = 0
            q.cue_key({"fake": None}, "press", {"keys": keys})
        view = self.state()[1]
        self.assertEqual([s[1] for s in view["steps"]], ["C", "D", "E", "F"])
        self.assertEqual((view["at"], view["ahead"]), (3, False))

    def test_a_program_inside_a_plan_does_not_replace_it(self):
        self.popup.show(True)
        self.popup.plan([["run", "a program"], ["press", "A"]])
        q.cue_key({"fake": None}, "press", {"keys": "x"})
        self.assertEqual(len(self.state()[1]["steps"]), 2)

    def test_any_step_has_words(self):
        for tool, args, want in (
                ("click", {"points": [[1, 2]]}, ["click", "1, 2"]),
                ("click", {"points": [[1, 2]] * 7}, ["click", "7 places"]),
                ("click", {"text": "x" * 90, "count": 2}, None),
                ("click", {"mark": 4, "button": "right"},
                 ["right click", "mark 4"]),
                ("wait", {"ms": 500}, ["wait", "0.5 s"]),
                ("wait", {"text": "Done"}, ["wait for", "Done"]),
                ("open_app", {"command": "flatpak run org.gnome.Mines"},
                 ["open", "Mines"]),
                ("open_app", {"command": "/usr/bin/kcalc -x"},
                 ["open", "kcalc"]),
                ("scroll", {"amount": -3}, ["scroll", "down"]),
                ("fill", {"values": {"Name": "Ana", "PIN": "1234"}},
                 ["fill in", "Name, PIN"]),
                ("click", {"points": "nonsense"}, None),
                ("open_app", {"command": "a 'b"}, None),
                ("press", None, None)):
            got = q.step_words(tool, args)
            self.assertEqual(len(got), 2, (tool, args))
            self.assertTrue(all(isinstance(t, str) and len(t) < 40
                                for t in got), got)
            if want:
                self.assertEqual(got, want)


class PictureTests(Case):
    def ctx(self):
        return {"fake": None, "screen": types.SimpleNamespace(
            width=1920, height=1080)}

    def test_the_finder_does_not_see_the_banner(self):
        a = np.full((1080, 1920, 3), 200, np.uint8)
        a.flags.writeable = False  # as np.frombuffer gives it
        out = q.without_banner(self.ctx(), a, 0, 0, 1.0)
        self.assertEqual(out[:60, 710:1210].max(), 0)
        self.assertEqual(out[60:].min(), 200)
        self.assertEqual(out[:, :710].min(), 200)
        self.assertEqual(a.min(), 200)
        part = q.without_banner(self.ctx(), a[50:90, 900:1000], 900, 50, 1.0)
        self.assertEqual((part[:10].max(), part[10:].min()), (0, 200))
        half = q.without_banner(self.ctx(), a[:540, :960], 0, 0, 0.5)
        self.assertEqual((half[:30, 355:605].max(), half[30:].min()), (0, 200))

    def test_no_banner_no_blank(self):
        a = np.full((100, 1920, 3), 200, np.uint8)
        for state in (None, "idle"):
            q._cue["state"] = state
            self.assertIs(q.without_banner(self.ctx(), a, 0, 0, 1.0), a)

    def test_a_cut_off_picture_is_an_error_not_a_hang(self):
        for raw in (b"P6", b"P6 12", b"P6 12 30\n", b"P6 1 1 25"):
            with self.assertRaises((ValueError, IndexError), msg=raw):
                pw, ph, start = q.ppm_pixels(raw)
                raw[start + pw * ph * 3 - 1]

    def test_a_mark_that_fails_does_not_cost_the_click(self):
        self.popup.show(True)
        with mock.patch.object(q, "SHOW", True):
            self.assertEqual(q.show_aim(self.ctx(), [(5, 5)], 0.5), 0.5)

    def test_words_that_were_found(self):
        self.popup.show(True)
        self.popup.plan([["click", "A"], ["click", "B"]])
        q.show_found(self.ctx(), types.SimpleNamespace(box=(1, 2, 3, 4)))
        self.assertEqual(self.state()[1]["phase"], "lock")
        self.popup.step(1, True)
        self.assertEqual(self.state()[1]["phase"], "seek")


class LifeTests(Case):
    def test_it_comes_back_while_the_old_one_still_fades(self):
        self.popup.show(True)
        self.popup.show(False)
        self.assertEqual(self.state()[0], "gone")
        self.popup.beat()
        self.assertEqual(self.state()[0], "gone")
        self.popup.show(True)
        self.assertEqual(self.state()[0], "acting")
        self.assertEqual(q.subprocess.Popen.call_count, 2)

    def test_one_that_left_by_itself_is_not_missing(self):
        self.popup.show(True)
        self.popup.show(False)
        self.proc.poll.return_value = 0
        self.popup.beat()
        self.assertFalse(self.popup.missing)

    def test_it_comes_back_after_its_screen_went_away(self):
        self.popup.show(True)
        self.popup.key("a", ["press", "A"])
        self.proc.poll.return_value = 0
        self.popup.beat()  # it died at once: it cannot be shown, no hurry
        self.assertTrue(self.popup.missing)
        self.assertEqual(q.subprocess.Popen.call_count, 1)
        self.popup.born -= q.POPUP_RETRY_S + 1
        self.popup.beat()
        self.assertFalse(self.popup.missing)
        self.assertEqual(q.subprocess.Popen.call_count, 2)
        self.assertEqual(self.state()[1]["steps"], [["press", "A"]])

    def test_a_moment_without_it_is_not_never(self):
        """The AI tells the user that no popup can be shown: not while the
        monitors change and it is about to come back."""
        self.popup.show(True)
        self.assertFalse(self.popup.cannot())
        self.proc.poll.return_value = 0
        self.popup.beat()
        self.assertTrue(self.popup.cannot())  # it died at once
        self.popup.lost = None
        self.popup.born -= 60
        with mock.patch.object(self.popup, "command", return_value=None):
            self.popup.beat()
            self.assertTrue(self.popup.missing)
            self.assertFalse(self.popup.cannot())
            self.popup.lost -= q.POPUP_RETRY_S + 2
            self.assertTrue(self.popup.cannot())
        self.popup.missing = True  # there is no program for it
        self.popup.proc = self.popup.lost = None
        self.assertTrue(self.popup.cannot())

    def lines(self):
        with open(self.popup.path, encoding="utf-8") as f:
            return f.read().split("\n")

    def finish(self, over, steps=3):
        """A task of a few steps, then the word that it is over, or silence."""
        ctx = {"fake": None}
        q._cue.update(state=None)
        with mock.patch.dict(os.environ), \
                mock.patch.object(q, "popup_commands", return_value=[]):
            os.environ.pop("QWEN_HANDS_NO_CUE", None)
            for i in range(steps):
                q.cue_action(ctx, True)
                q._cue["key_at"] = 0
                q.cue_key(ctx, "press", {"keys": "a"})
                q.cue_action(ctx, False)
            self.assertEqual(self.lines()[3], "waiting")
            self.popup.since = q._cue["last"] - 75
            q._cue["over"] = over
            q.cue(ctx, "idle")
        return ctx

    def test_done_stays_three_seconds(self):
        self.finish(True)
        self.assertEqual(self.lines()[3], "done")
        view = json.loads(self.lines()[5])
        self.assertEqual((view["stay"], view["total"]), (3000, [3, 75.0]))
        self.proc.terminate.assert_not_called()

    def test_silence_is_not_called_done(self):
        self.finish(False)
        self.assertEqual(self.lines()[3], "idle")

    def test_it_outlives_the_server(self):
        self.finish(True)
        self.popup.leave()
        self.proc.terminate.assert_not_called()
        self.assertFalse(os.path.exists(self.popup.path))
        self.assertTrue(q.subprocess.Popen.call_args[1]["start_new_session"])

    def test_a_banner_with_nothing_to_say_does_not(self):
        self.popup.show(True)
        self.popup.leave()
        self.proc.terminate.assert_called()

    def test_the_next_step_takes_the_same_banner_back(self):
        ctx = self.finish(False)
        turn = self.popup.turn
        with mock.patch.object(q, "popup_commands", return_value=[]):
            q.cue_action(ctx, True)
        self.assertEqual(self.lines()[3], "acting")
        self.assertNotIn("stay", self.popup.view)
        self.assertEqual(q.subprocess.Popen.call_count, 1)
        self.popup.end(self.proc, turn)  # the old timer
        self.proc.terminate.assert_not_called()
        self.assertEqual(self.popup.steps, 3)  # the same task goes on

    def test_a_new_task_is_counted_anew(self):
        ctx = self.finish(True)
        with mock.patch.object(q, "popup_commands", return_value=[]):
            q.cue_action(ctx, True)
        self.assertEqual(self.popup.steps, 0)

    def test_the_timer_of_an_old_one_leaves_the_new_one(self):
        self.popup.show(True)
        old = self.popup.proc
        self.popup.show(False)
        q.subprocess.Popen.return_value = new = mock.Mock()
        self.popup.show(True)
        self.popup.end(old)
        self.assertIs(self.popup.proc, new)


@unittest.skipUnless(os.path.exists("/usr/bin/qml6") and
                     sys.platform == "linux", "needs qml6")
class DrawTests(unittest.TestCase):
    def test_every_state_draws_without_a_warning(self):
        here = os.path.dirname(os.path.abspath(__file__))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = os.path.join(folder, "all.qml")
        with open(path, "w", encoding="utf-8") as f:
            f.write('''import QtQuick
import "file://%s"
Item { width: 900; height: 600
  Banner { id: b }
  Sight { id: s; width: 900; height: 600 }
  property var steps: [["click", "<b>A</b>"], ["press", "B"], ["type in", "C"]]
  property int n: 0
  Timer { interval: 30; running: true; repeat: true; onTriggered: {
    const all = [["acting", {}],
      ["acting", {steps: steps, at: 0, ahead: true, phase: "seek"}],
      ["acting", {steps: steps, at: 1, ahead: true, phase: "lock"}],
      ["acting", {steps: steps, at: 1, ahead: true, phase: "fail", note: "x"}],
      ["acting", {steps: steps, at: 2, ahead: true, phase: "done", took: 1.5}],
      ["waiting", {steps: [["click", "D"]], at: 0, ahead: false}],
      ["done", {steps: steps, at: 1, total: [74, 560.2]}],
      ["idle", {steps: steps, at: 1, total: [1, 59.96]}],
      ["stopped", {steps: steps, at: 1, ahead: true}]];
    if (n === all.length) { console.log("drawn"); Qt.quit(); return; }
    b.mode = all[n][0]; b.view = all[n][1];
    s.sight = {n: n, until: Date.now() + 100, w: 900, h: 600,
               boxes: [[50, 90, 40, 20], [200, 200, 40, 20]]};
    n++; } }
}''' % here)
        p = subprocess.run(["qml6", path], capture_output=True, text=True,
                           timeout=30, env=dict(
                               os.environ, QT_QPA_PLATFORM="offscreen",
                               QT_FORCE_STDERR_LOGGING="1"))
        self.assertEqual(p.stderr.strip(), "qml: drawn")


if __name__ == "__main__":
    unittest.main()
