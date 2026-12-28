"""Whole plans on a pretend desktop (gym/simdesk.py): the server's real-mode
code, real windows, real text reading, and no way to the real mouse. Skipped
without PySide6, evdev, Tesseract and a language file for it."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GYM = os.path.join(HERE, "gym")


def why_not():
    for name in ("PySide6", "evdev", "numpy"):
        if importlib.util.find_spec(name) is None:
            return "needs " + name
    import qh_text
    return qh_text.Reader().error()


WHY_NOT = why_not() if sys.platform.startswith("linux") else "Linux only"


def replay_moved(log):
    """Click "Cancel" by its place, save that, and replay it twice: where the
    buttons changed places, and where only "Delete" and "Keep" are left."""
    code = """
import sys, tempfile, time
sys.path[:0] = [%r, %r]
import simdesk, qwen_hands as q
from PySide6 import QtWidgets as W
q.REPLAYS_DIR = tempfile.mkdtemp()
q.SPOT_WAIT_S = 2.0
def work(desk):
    ctx = simdesk.server(desk)[1]
    time.sleep(0.5)
    def middle():
        b = next(b for b in W.QApplication.allWidgets() if b.isVisible()
                 and isinstance(b, W.QPushButton) and b.text() == "Cancel")
        p, at = b.mapTo(b.window(), b.rect().center()), desk.true_place()
        return at[0] + p.x(), at[1] + p.y()
    r = ctx["map"]
    r.rect = (0, 0, ctx["screen"].width, ctx["screen"].height)
    r.img_w, r.img_h = r.rect[2:]
    for tool, args in (("click", {"points": [desk.ask(middle)]}),
                       ("replay", {"save": "x", "last": 1}),
                       ("replay", {"name": "x"}), ("replay", {"name": "x"})):
        if tool == "click" or "name" in args:
            args["look_after"] = False
        text, _, error, _ = simdesk.call(q, ctx, tool, args)
        print("no" if error else "yes")
        time.sleep(0.4)
simdesk.run_app([%r, %r, "swap"], work)
""" % (HERE, GYM, os.path.join(GYM, "nasty.py"), log)
    env = {k: v for k, v in os.environ.items() if k not in (
        "WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET")}
    p = subprocess.run([sys.executable, "-c", code], env=env, timeout=60,
                       capture_output=True, text=True)
    return p.stdout.split(), p.stderr


def click(*words, **more):
    return {"tool": "click", "args": dict(more, text=list(words))}


def fill(label, text):
    return {"tool": "type_text", "args": {"field": label, "text": text}}


BOOK = [click("New trip"), click("One way"), fill("From", "Madrid"),
        fill("To", "Lisbon"), click("Continue", "Next"), fill("Adults", "2"),
        click("Extra luggage"), click("Continue", "Next"),
        click("Window seat"), {"tool": "click", "args": {"field": "Meal"}},
        click("Vegetarian"), click("Continue", "Next"),
        fill(["Name", "Full name"], "Ana Costa"),
        fill("E-mail", "ana@example.com"), click("Continue", "Next"),
        click("Pay later at the station"),
        click("I accept the terms of travel"), click("Confirm booking"),
        click("Book it", "Yes"),
        {"tool": "wait", "args": {"text": "Booking code"}}]
BOOKED = {"adults": 2, "children": 0, "meal": "Vegetarian", "kind": "One way",
          "from": "Madrid", "to": "Lisbon", "luggage": True,
          "seat": "Window seat", "name": "Ana Costa",
          "email": "ana@example.com", "pay": "Pay later at the station",
          "terms": True}


@unittest.skipIf(WHY_NOT, WHY_NOT)
class SimDeskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = os.path.join(tmp.name, "log")
        self.plan = os.path.join(tmp.name, "plan.json")

    def test_a_replay_when_the_buttons_moved(self):
        open(self.log, "w").close()
        answers, err = replay_moved(self.log)
        self.assertEqual(answers, ["yes", "yes", "yes", "no"], err[-2000:])
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual([json.loads(line)[1] for line in f],
                             ["Cancel", "Cancel"])

    def run_plan(self, app, last, *actions):
        """(the answer, what the app noted)."""
        with open(self.plan, "w", encoding="utf-8") as f:
            json.dump([["run_actions", {"actions": list(actions)}]], f)
        open(self.log, "w").close()
        env = {k: v for k, v in os.environ.items() if k not in (
            "WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET")}
        p = subprocess.run([sys.executable, os.path.join(GYM, "simdesk.py"),
                            "--plan", self.plan, os.path.join(GYM, app),
                            self.log, last], env=env, capture_output=True,
                           text=True, timeout=90)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        with open(self.log, encoding="utf-8") as f:
            notes = [json.loads(line) for line in f]
        return json.loads(p.stdout.strip().splitlines()[-1]), notes

    def test_a_whole_booking_in_one_call(self):
        for seed in ("3", "4"):  # two layouts
            answer, notes = self.run_plan("trip.py", seed, *BOOK)
            self.assertFalse(answer["error"], answer)
            done = [n for n in notes if n["kind"] == "done"]
            self.assertEqual([n["data"] for n in done], [BOOKED])

    def pressed(self, case, *actions):
        answer, notes = self.run_plan("nasty.py", case, *actions)
        return answer, [n[1] for n in notes]

    def test_next_is_pressed_once_per_page(self):
        for case in ("late", "spinner", "grey"):
            answer, got = self.pressed(case, click("Next"), click("Next"))
            self.assertEqual(got, ["Next", "page 1", "Next", "page 2"], case)
        answer, got = self.pressed("nothing", click("Next"), click("Next"))
        self.assertTrue(answer["error"])
        self.assertEqual(got, ["Next", "page 1"])

    def test_never_the_opposite(self):
        for word in ("Save", "Cancel", "Stop"):
            answer, got = self.pressed("dontsave", click(word))
            self.assertTrue(answer["error"], word)
            self.assertEqual(got, [], word)

    def test_never_in_another_apps_window(self):
        for case in ("intruder", "late_intruder"):
            answer, got = self.pressed(case, click("Pay"), click("OK"))
            # it says so in one of two ways, depending on when the window came
            self.assertRegex(answer["text"], "another app|came in front")
            self.assertEqual(got, ["Pay"])

    def test_the_button_that_belongs_to_a_name(self):
        answer, got = self.pressed("shop", *(
            click("Add to cart", near="Product " + n) for n in "ACB"))
        self.assertEqual(got[1::2], ["added A", "added C", "added B"])


if __name__ == "__main__":
    unittest.main()
