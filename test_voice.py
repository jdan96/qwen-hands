"""qh_voice: from the talk key to the hands and the AI, with a listener and
hands that only pretend. No microphone, no Claude, no real key."""
import os
import queue
import threading
import time
import unittest
from types import SimpleNamespace

import qh_voice
from qh_early import Names
from qh_voice import Voice


class FakeEars:
    """Says what the test tells it to."""
    all = []

    def __init__(self, on, file=None):
        self.on, self.file, self.told = on, file, []
        FakeEars.all.append(self)

    def stop(self):
        self.told.append("stop")

    def cancel(self):
        self.told.append("cancel")

    def text(self, text, sure=0):
        self.on({"is": "text", "text": text, "sure": sure, "at": 0})

    def final(self, text, words=(), began=0.0):
        self.on({"is": "final", "text": text, "words": words,
                 "began": began, "at": 0})
        self.on({"is": "ended"})


class FakeHands:
    def __init__(self, ok=True):
        self.ok, self.did, self.hold = ok, [], None

    def names(self):
        return {"program": Names({"Firefox": "ff", "Spotify": "sp"}),
                "control": Names({"Save": ("Save", 5, 5)})}

    def start(self, step, then):
        self.did.append((step.kind, step.name))
        if self.hold is not None:
            self.hold.append(then)
        else:
            then(self.ok, "fine" if self.ok else "it is not there")

    def stop(self):
        self.did.append("stop")

    def again(self):
        self.did.append("again")

    def look(self):
        return "in front: Settings"

    def under(self, x, y):
        return "Beta"

    def in_picture(self, x, y):
        return x / 2, y / 2


class Base(unittest.TestCase):
    def setUp(self):
        FakeEars.all = []
        self.time, self.sent, self.shown = 100.0, [], []
        self.hands = FakeHands()
        self.voice = Voice(self.hands, self.sent.append, lambda *a:
                           self.shown.append(a), FakeEars,
                           clock=lambda: self.time)

    def settle(self):
        for _ in range(3):
            self.voice._jobs.join()
            self.voice._asks.join()

    def press(self, down, after=0.0):
        self.time += after
        self.voice.key(down)
        self.settle()

    def speak(self, *texts, final=None, **more):
        """Hold the key, say it, let go."""
        self.press(True)
        ears = FakeEars.all[-1]
        end = time.monotonic() + 2
        while not self.voice.now.steps.names and time.monotonic() < end:
            time.sleep(0.001)
        for t in texts:
            ears.text(t)
        self.settle()
        self.press(False, 1.0)
        ears.final(final if final is not None else texts[-1], **more)
        self.settle()
        return ears


class KeyTests(Base):
    def test_hold_to_talk(self):
        self.press(True)
        self.assertEqual(self.voice.state, "held")
        self.press(False, 1.0)
        self.assertEqual(self.voice.state, "idle")
        self.assertEqual(FakeEars.all[0].told, ["stop"])
        self.assertEqual(len(FakeEars.all), 1)

    def test_a_tap_starts_and_the_next_ends(self):
        self.press(True)
        self.press(False, 0.1)
        self.assertEqual(self.voice.state, "open")
        self.assertEqual(FakeEars.all[0].told, [])
        self.press(True, 3.0)
        self.assertEqual(FakeEars.all[0].told, ["stop"])
        self.press(False, 0.1)
        self.assertEqual(self.voice.state, "idle")
        self.assertEqual(len(FakeEars.all), 1)

    def test_a_shortcut_is_no_speech(self):
        self.press(True)
        self.voice.other_key()
        self.settle()
        self.press(False, 1.0)
        self.assertEqual(FakeEars.all[0].told, ["cancel"])
        FakeEars.all[0].final("copy")
        self.settle()
        self.assertEqual(self.sent, [])

    def test_between_two_presses_only_escape_calls_it_off(self):
        self.press(True)
        self.press(False, 0.1)
        self.voice.other_key()
        self.settle()
        self.assertEqual(self.voice.state, "open")
        self.voice.other_key(escape=True)
        self.settle()
        self.assertEqual(self.voice.state, "idle")
        self.assertEqual(FakeEars.all[0].told, ["cancel"])

    def test_nothing_is_heard_without_the_key(self):
        self.voice.other_key()
        self.voice.pointer(1, 1)
        self.settle()
        self.assertEqual(FakeEars.all, [])

    def test_a_tap_by_accident_ends_by_itself(self):
        was, qh_voice.SILENT_S = qh_voice.SILENT_S, 0.05
        try:
            for words, ends in ((None, True), ("open", False)):
                self.press(True)
                self.press(False, 0.1)
                if words:
                    FakeEars.all[-1].text(words)
                time.sleep(0.15)
                self.settle()
                self.assertEqual(self.voice.state == "idle", ends)
        finally:
            qh_voice.SILENT_S = was

    def test_the_watcher_never_waits(self):
        gate = threading.Event()
        self.hands.start = lambda step, then: gate.wait(5)
        self.hands.names = lambda: gate.wait(5) and {}
        start = time.monotonic()
        for _ in range(3):
            self.voice.key(True)
            self.voice.pointer(3, 4)
            self.voice.other_key()
            self.voice.key(False)
        self.assertLess(time.monotonic() - start, 0.1)
        gate.set()

    def test_no_model_says_so(self):
        def broken(on, file=None):
            raise OSError("run --setup")
        self.voice.ears_for = broken
        self.press(True)
        self.press(False, 1.0)
        self.assertEqual(self.shown, [("off", "run --setup")])
        self.assertEqual(self.voice.state, "idle")


class SentenceTests(Base):
    def test_a_request_goes_to_the_ai_with_the_window(self):
        self.speak("turn on the", "turn on the dark theme")
        self.assertEqual(self.sent, [
            "turn on the dark theme\nin front: Settings"])
        self.assertEqual(self.hands.did, ["again"])
        self.assertIn(("heard", "turn on the dark theme", 22), self.shown)

    def test_a_certain_step_needs_no_ai(self):
        self.speak("Click on", "Click on save.")
        self.assertEqual(self.hands.did, [("click", "Save")])
        self.assertEqual(self.sent, [])

    def test_it_starts_while_they_speak_and_the_ai_does_the_rest(self):
        self.speak("Open Firefox", "Open Firefox and look",
                   "Open Firefox and look for flights")
        self.assertEqual(self.hands.did[0], ("open", "Firefox"))
        self.assertEqual(self.sent, [
            "Open Firefox and look for flights\nDone already, while they "
            "spoke: open Firefox. fine\nin front: Settings"])

    def test_all_done_before_the_end(self):
        self.speak("Open Firefox", "Open Firefox", "Open Firefox")
        self.assertEqual(self.hands.did, [("open", "Firefox")])
        self.assertEqual(self.sent, [])

    def test_what_the_hands_cannot_do_goes_to_the_ai(self):
        for texts in (["Click on save."], ["Open Firefox"] * 3):
            self.hands.ok, self.sent[:] = False, []
            self.speak(*texts)
            self.assertEqual(self.sent, [texts[-1] + "\nin front: Settings"])

    def test_the_early_step_fails_after_the_end(self):
        self.hands.hold = []
        self.speak("Open Firefox", "Open Firefox", "Open Firefox")
        self.assertEqual(self.sent, [])
        self.hands.hold[0](False, "no")
        self.settle()
        self.assertEqual(len(self.sent), 1)

    def test_a_step_still_under_way(self):
        self.hands.hold = []
        self.speak("Open Firefox and", "Open Firefox and look",
                   "Open Firefox and look up")
        self.assertIn("Under way already: open Firefox.", self.sent[0])

    def test_a_correction_ends_what_is_being_done(self):
        self.speak("No, the other one.")
        self.assertEqual(self.hands.did, ["stop", "again"])
        self.assertEqual(len(self.sent), 1)

    def test_stop(self):
        self.speak("Stop", "Stop.")
        self.assertEqual(self.hands.did, [("stop", "")])
        self.assertEqual(self.sent, [])

    def test_a_second_sentence_does_not_lose_the_first(self):
        self.press(True)
        first = FakeEars.all[-1]
        self.press(False, 1.0)
        self.press(True)  # before the first has been read
        first.final("turn it down")
        self.settle()
        self.assertEqual(self.voice.state, "held")
        self.press(False, 1.0)
        FakeEars.all[-1].final("and close it")
        self.settle()
        self.assertEqual([s.split("\n")[0] for s in self.sent],
                         ["turn it down", "and close it"])

    def test_nothing_was_said(self):
        self.speak(final="")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.shown[-1], ("off",))

    def test_the_listener_breaks(self):
        self.press(True)
        FakeEars.all[0].on({"is": "error", "text": "no sound"})
        FakeEars.all[0].on({"is": "ended"})
        self.settle()
        self.assertEqual(self.shown[-1], ("off", "no sound"))
        self.press(False, 1.0)
        self.speak("turn it up now")
        self.assertEqual(len(self.sent), 1)

    def test_this_gets_its_place(self):
        self.press(True)
        self.voice.pointer(400, 200)
        self.time += 2
        self.press(False)
        FakeEars.all[0].final("open this one now", [
            ["open", 0.2, 0.5], ["this", 0.6, 0.8], ["one", 0.8, 1.0],
            ["now", 1.1, 1.4]], began=100.0)
        self.settle()
        self.assertIn('pointed: "this" at 200,100 (Beta).', self.sent[0])

    def test_a_crash_does_not_end_the_voice(self):
        self.hands.look = lambda: 1 / 0
        self.speak("turn it up now")
        self.assertEqual(self.sent, [])
        self.assertIn("ZeroDivisionError", self.shown[-1][1])
        del self.hands.look
        self.speak("turn it up now")
        self.assertEqual(len(self.sent), 1)


class HandsTests(unittest.TestCase):
    """The hands on the real server module, in fake mode."""

    def setUp(self):
        import qwen_hands
        self.q, self.jobs, self.calls = qwen_hands, queue.Queue(), []
        self.answers = {}

        def handle(msg, ctx):
            p = msg["params"]
            self.calls.append((p["name"], p["arguments"]))
            return {"result": self.answers.get(p["name"], {
                "content": [{"type": "text", "text": "fine"}]})}
        server = SimpleNamespace(handle=handle, log=lambda *a: None,
                                 _app_has_window=qwen_hands._app_has_window,
                                 cue_stopped=lambda ctx: None)
        self.wins = [{"id": 7, "title": "Notes - Kate", "app_id":
                      "org.kde.kate"}, {"id": 8, "title": "Home | Discord",
                                        "app_id": "discord"}]
        watch = SimpleNamespace(
            snapshot=lambda: (True, {7, 8}, 7), lock=threading.Lock(),
            windows={w["id"]: w for w in self.wins})
        self.ctx = {"cancel_lock": threading.Lock(), "stopped": False,
                    "niri_watch": watch}
        self.hands = qh_voice.Hands(server, self.ctx, self.jobs)

    def do(self, kind, value, name="X"):
        got = []
        self.hands.start(SimpleNamespace(kind=kind, name=name, value=value),
                         lambda *a: got.append(a))
        if kind != "stop":
            word, job = self.jobs.get_nowait()
            self.assertEqual(word, "job")
            job()
        return got[0]

    def test_windows_by_any_of_their_names(self):
        names = self.hands.windows()
        for word, ident in (("kate", 7), ("notes", 7), ("discord", 8)):
            self.assertEqual(names.find([word])[1], ident)

    def test_open_a_program_that_is_open_brings_it_to_the_front(self):
        self.answers["open_app"] = {"content": [{
            "type": "text", "text": "started: kate; no new window in 1 s"}]}
        self.assertEqual(self.do("open", "/usr/bin/kate %U"), (True, "fine"))
        self.assertEqual([c[0] for c in self.calls], ["open_app", "focus"])
        self.assertEqual(self.calls[1][1]["id"], 7)
        # no window at all: the AI has to look
        self.assertFalse(self.do("open", "gimp")[0])

    def test_a_new_window_is_enough(self):
        self.answers["open_app"] = {"content": [{"type": "text", "text":
            "started: gimp; its window is 9 'GIMP' (gimp)."}]}
        self.assertTrue(self.do("open", "gimp")[0])
        self.assertEqual(len(self.calls), 1)

    def test_click_and_stop(self):
        self.do("click", ("Save", 5, 5))
        self.assertEqual(self.calls[0][1]["text"], "Save")
        self.answers["click"] = {"isError": True, "content": []}
        self.assertFalse(self.do("click", ("Save", 5, 5))[0])
        self.do("stop", None)
        self.assertTrue(self.ctx["stopped"])
        self.do("switch", 8)  # a new request ends the stop
        self.assertFalse(self.ctx["stopped"])

    def test_places_are_told_in_pixels_of_the_last_picture(self):
        class Map:
            rect, img_w, img_h = (100, 50, 400, 200), 800, 400

            def refresh_default(self):
                self.rect, self.img_w, self.img_h = (0, 0, 1000, 500), 500, 250
        self.ctx["map"] = Map()
        self.assertEqual(self.hands.in_picture(200, 100), (200, 100))
        self.assertEqual(self.hands.in_picture(20, 100), (10, 50))

    def test_busy_hands_are_not_waited_for(self):
        self.ctx["current"] = 5
        self.assertEqual(self.hands.look(), "")


class MenuTests(unittest.TestCase):
    def test_names_in_three_languages(self):
        import tempfile

        import qh_apps
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "org.kde.kcalc.desktop"), "w") as f:
                f.write("[Desktop Entry]\nName=KCalc\nName[es]=Calculadora\n"
                        "Name[de]=Rechner\nGenericName[pt]=Contas\n"
                        "Exec=kcalc %U\n[Desktop Action x]\nName=New\n")
            was = qh_apps.folders
            qh_apps.folders = lambda: [d]
            try:
                names = Names(qh_voice.menu_names())
            finally:
                qh_apps.folders = was
        for word in ("kcalc", "calculadora", "contas"):
            self.assertEqual(names.find([word])[1], "kcalc", word)
        self.assertIsNone(names.find(["rechner"]))
        self.assertIsNone(names.find(["new"]))


if __name__ == "__main__":
    unittest.main()
