"""qh_voice: from the talk key to the hands and the AI, with a listener and
hands that only pretend. No microphone, no Claude, no real key."""
import contextlib
import hashlib
import io
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import qh_talk
import qh_voice
import qh_where
from qh_early import Names
from qh_voice import Voice

try:
    from evdev import ecodes as ec
except ImportError:
    ec = None

HERE = os.path.dirname(os.path.abspath(__file__))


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
        self.ok, self.did, self.hold, self.busy = ok, [], None, False
        self.place = None    # of the user's pointer, when it can be found

    def eyes(self):
        return self.place and (lambda: self.place)

    def at_work(self):
        return self.busy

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
        self.voice.call_off(held=True)
        self.settle()
        self.press(False, 1.0)
        self.assertEqual(FakeEars.all[0].told, ["cancel"])
        FakeEars.all[0].final("copy")
        self.settle()
        self.assertEqual(self.sent, [])

    def test_between_two_presses_only_escape_calls_it_off(self):
        self.press(True)
        self.press(False, 0.1)
        self.voice.call_off(held=True)
        self.settle()
        self.assertEqual(self.voice.state, "open")
        self.voice.call_off()
        self.settle()
        self.assertEqual(self.voice.state, "idle")
        self.assertEqual(FakeEars.all[0].told, ["cancel"])

    def test_nothing_is_heard_without_the_key(self):
        self.voice.call_off()
        self.voice.moved()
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
            self.voice.moved()
            self.voice.call_off()
            self.voice.key(False)
        self.assertLess(time.monotonic() - start, 0.1)
        gate.set()

    def test_moving_the_mouse_while_speaking(self):
        self.assertFalse(self.voice.moved())
        self.press(True)
        self.assertTrue(self.voice.moved())
        self.hands.busy = True  # now two would use the mouse
        self.assertFalse(self.voice.moved())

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

    def test_what_was_done_without_the_ai_is_shown(self):
        for texts in (["Click on save."], ["Open Firefox"] * 3):
            self.speak(*texts)
            self.assertEqual([a[0] for a in self.shown[-2:]], [
                "doing" if len(texts) == 1 else "heard", "done"])

    def test_an_open_microphone_is_always_shown(self):
        self.hands.hold = []
        first = self.speak("Click on save.")
        self.press(True)
        self.hands.hold[0](True, "")
        first.final("late")
        self.voice.tell("done", "the AI's last word")
        self.settle()
        self.assertEqual(self.shown[-1], ("listening",))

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
        self.hands.place = 400, 200
        self.press(True)
        s, end = self.voice.now, time.monotonic() + 2
        while not s.trail and time.monotonic() < end:
            time.sleep(0.001)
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


class FollowTests(unittest.TestCase):
    """qh_where: a look each time the pointer comes to rest."""

    def setUp(self):
        self.places, self.trail, self.looks = [(1, 1), (9, 9)], [], 0
        self.was, qh_where.REST_S = qh_where.REST_S, 0.03

    def tearDown(self):
        qh_where.REST_S = self.was

    def where(self):
        self.looks += 1
        return self.places[min(self.looks, len(self.places)) - 1]

    def wait(self, n):
        end = time.monotonic() + 2
        while len(self.trail) < n and time.monotonic() < end:
            time.sleep(0.002)

    def test_rest_move_rest(self):
        f = qh_where.Follow(self.where, lambda *p: self.trail.append(p))
        self.wait(1)
        start = time.monotonic()
        for _ in range(10):
            f.moved()
            time.sleep(0.01)
        self.wait(3)
        f.close()
        self.assertEqual([p[1:] for p in self.trail],
                         [(1, 1), (None, None), (9, 9)])
        self.assertLess(self.trail[0][0], start)
        self.assertAlmostEqual(self.trail[1][0], start, delta=0.01)
        self.assertAlmostEqual(self.trail[2][0], start + 0.09, delta=0.04)
        self.assertEqual(self.looks, 2)

    def test_it_moved_on_while_somebody_looked(self):
        f = None

        def where():
            self.looks += 1
            if self.looks == 1:
                f.moved()
            return 5, 5
        gate = threading.Event()
        f = qh_where.Follow(lambda: gate.wait(1) and where(),
                            lambda *p: self.trail.append(p))
        gate.set()
        self.wait(1)
        f.close()
        self.assertEqual(self.looks, 2)
        self.assertEqual(len(self.trail), 1)

    def test_a_desktop_that_cannot_tell(self):
        eyes = qh_where.Eyes(lambda: None, (10, 10))
        self.assertIsNone(eyes())
        cap = mock.Mock()
        cap.where.side_effect = RuntimeError("usage")
        eyes = qh_where.Eyes(lambda: cap, (10, 10))
        self.assertIsNone(eyes())
        eyes.close()
        cap.close.assert_called_once()

    def test_a_rest_ends_when_it_leaves(self):
        import qh_this
        stops = qh_this.rests([(0, 5, 5), (1, None, None), (3, 9, 9)], 4)
        self.assertEqual([(r.start, r.end, r.x) for r in stops],
                         [(0, 1, 5), (3, 4, 9)])


@unittest.skipUnless(ec, "no evdev")
class WatcherTests(unittest.TestCase):
    """What the server's watcher of the real mouse and keyboard passes on."""

    def test_the_talk_key_stops_nothing(self):
        import qwen_hands as q

        class End(BaseException):
            pass

        class Device:
            name, path, reads = "keys and mouse", "/dev/input/x", 0

            def read(self):
                self.reads += 1
                if self.reads > 1:
                    raise End
                return [SimpleNamespace(type=t, code=c, value=v)
                        for t, c, v in [
                            (ec.EV_KEY, ec.KEY_F13, 1),
                            (ec.EV_KEY, ec.KEY_F13, 2),
                            (ec.EV_REL, ec.REL_X, 40),
                            (ec.EV_KEY, ec.KEY_F13, 0),
                            (ec.EV_KEY, ec.KEY_A, 1)]]
        device = Device()
        evdev = mock.Mock(ecodes=ec, list_devices=lambda: [device.path],
                          InputDevice=lambda path: device)
        voice = mock.Mock(state="idle")
        ctx = {"fake": None, "voice": voice,
               "talk": qh_voice.talk(voice, "KEY_F13")}
        with mock.patch.dict(sys.modules, {"evdev": evdev}), \
                mock.patch.object(q, "StopLatch") as latch, \
                mock.patch.object(q, "AbsMoves"), \
                mock.patch.object(q, "device_kinds", lambda d, e: {
                    "keyboard", "pointer"}), \
                mock.patch.object(q.selectors, "DefaultSelector") as sel, \
                self.assertRaises(End):
            sel.return_value.select.return_value = [
                (SimpleNamespace(data=device), 1)]
            q._evdev_watcher(ctx)
        self.assertEqual(voice.key.mock_calls,
                         [mock.call(True), mock.call(False)])
        latch.return_value.on_key.assert_called_once_with("other")  # the A
        voice.call_off.assert_not_called()  # they may be playing meanwhile
        latch.return_value.on_move.assert_called_once_with(40)

    def test_pointing_while_they_speak_is_no_takeover(self):
        import qwen_hands as q
        for only_points in (True, False):
            voice = mock.Mock()
            voice.moved.return_value = only_points
            ctx = {"voice": voice}
            q.StopLatch(ctx, active=lambda: True,
                        on_stop=lambda: None).on_move(5000)
            self.assertEqual(ctx.get("stopped", False), not only_points)


    def test_what_calls_a_sentence_off(self):
        for name, key, calls in (
                ("KEY_F13", ec.KEY_W, []),
                ("KEY_F13", ec.KEY_ESC, [mock.call()]),
                ("KEY_RIGHTCTRL", ec.KEY_C, [mock.call(held=True)]),
                ("KEY_RIGHTCTRL", ec.BTN_LEFT, []),
                ("KEY_RIGHTCTRL", ec.KEY_ESC, [mock.call()])):
            voice = mock.Mock()
            self.assertFalse(qh_voice.talk(voice, name)(key, 1))
            self.assertEqual(voice.call_off.mock_calls, calls, name)

    def test_the_hidden_desktop_reads_only_keyboards_with_the_key(self):
        class End(BaseException):
            pass

        class Device:
            def __init__(self, path, keys):
                self.path, self.keys, self.reads = path, keys, 0
                self.fd, self.other = os.pipe()
                os.write(self.other, b"x")

            def fileno(self):
                return self.fd

            def capabilities(self):
                return {ec.EV_KEY: self.keys}

            def read(self):
                self.reads += 1
                if self.reads > 1:
                    raise OSError("unplugged")
                return [SimpleNamespace(type=ec.EV_KEY, code=ec.KEY_F13,
                                        value=1),
                        SimpleNamespace(type=ec.EV_SYN, code=0, value=0)]
        there = {"a": Device("a", [ec.KEY_F13]), "b": Device("b", [ec.KEY_A])}
        rounds, got = [], []

        def devices():
            rounds.append(1)
            if len(rounds) > 3:
                raise End
            return list(there)
        evdev = mock.Mock(ecodes=ec, list_devices=devices,
                          InputDevice=there.get)
        with mock.patch.dict(sys.modules, {"evdev": evdev}), \
                self.assertRaises(End):
            qh_voice.watch(lambda *a: got.append(a), "KEY_F13", 0.01)
        self.assertEqual(got, [(ec.KEY_F13, 1)])
        self.assertEqual(there["b"].reads, 0)
        for d in there.values():
            os.close(d.fd), os.close(d.other)

    def test_the_microphone_of_the_users_own_desktop(self):
        with mock.patch.object(qh_voice, "HIDDEN", True), \
                mock.patch.object(qh_voice, "ears_place", lambda: (
                    sys.executable, __file__)), \
                mock.patch.dict(os.environ, XDG_RUNTIME_DIR="/run/x/hidden"), \
                mock.patch.object(qh_voice.subprocess, "Popen") as popen:
            popen.return_value.stdout = []
            qh_voice.Ears(lambda event: None)
        self.assertEqual(popen.call_args.kwargs["env"][
            "PIPEWIRE_RUNTIME_DIR"], "/run/x")


CLAUDE = r"""
import json, subprocess, sys
sys.stdout.reconfigure(line_buffering=True)
a = sys.argv
c = json.loads(a[a.index("--mcp-config") + 1])["mcpServers"]["qwen-hands"]
p = subprocess.Popen([c["command"], *c["args"]], stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, text=True, bufsize=1)
def ask(n, method, **params):
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method,
                              "params": params}) + "\n")
    return json.loads(p.stdout.readline())["result"]
r = ask(1, "initialize", protocolVersion="2025-06-18")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s"}))
for n, line in enumerate(sys.stdin):
    m = json.loads(line)
    if m["type"] != "user":
        continue
    text = m["message"]["content"]
    r = ask(n + 2, "tools/call", name="press",
            arguments={"keys": "ctrl+s", "look_after": False})
    print(json.dumps({"type": "result", "result": "did: " + text}))
p.stdin.close()
p.wait()
"""
EARS = r"""#!%s
import json, sys, time
now = time.monotonic()
print(json.dumps({"is": "recording", "at": now}), flush=True)
sys.stdin.readline()          # "stop": the key went up
print(json.dumps({"is": "final", "text": "make it louder", "words": [],
                  "began": now, "at": time.monotonic()}), flush=True)
"""


class AloneTests(unittest.TestCase):
    """The launcher: one process that listens, starts a chat and is its
    server. Fake mode, a pretend Claude and a pretend listener."""

    def test_from_the_key_to_the_answer(self):
        with tempfile.TemporaryDirectory() as d:
            def put(name, text):
                path = os.path.join(d, name)
                with open(path, "w") as f:
                    f.write(text)
                os.chmod(path, 0o755)
                return path
            put("claude", "#!%s\n%s" % (sys.executable, CLAUDE))
            ears = put("ears", EARS % sys.executable)
            log = os.path.join(d, "log")
            env = dict(os.environ, PATH=d + ":" + os.environ["PATH"],
                       XDG_RUNTIME_DIR=d, QWEN_HANDS_FAKE=log,
                       QWEN_HANDS_SEAT="1", QWEN_HANDS_VOICE_STAY="1",
                       QWEN_HANDS_EARS_PYTHON=ears, HOME=d,
                       QWEN_HANDS_EARS_MODEL=ears)
            # never the real keyboard
            code = ("import sys, threading, time; import qh_talk, qh_voice\n"
                    "qh_voice.watch = lambda *a: None\n"
                    "qh_talk.is_down = lambda key: True\n"
                    "class Voice(qh_voice.Voice):\n"
                    "    def begin(self):\n"
                    "        super().begin()\n"
                    "        threading.Timer(.8, self.key, [False]).start()\n"
                    "qh_talk.Voice = Voice\n"
                    "sys.exit(qh_talk.main(['--key', 'KEY_F13']))")
            start = time.monotonic()
            r = subprocess.run([sys.executable, "-c", code], cwd=HERE,
                               env=env, capture_output=True, text=True,
                               timeout=30)
            self.assertIn("did: make it louder", r.stderr)
            with open(log) as f:
                self.assertIn('"ctrl", "-k", "s"', f.read())
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertLess(time.monotonic() - start, 10)
            self.assertEqual([f for f in os.listdir(d) if "voice." in f and
                              not f.endswith(".lock")], [])

    def test_only_one_at_a_time(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, XDG_RUNTIME_DIR=d):
            self.assertTrue(qh_talk.alone())
            first = qh_talk.alone.file
            r = subprocess.run([sys.executable, "-c", "import qh_talk, sys;"
                                "sys.exit(not qh_talk.alone())"], cwd=HERE)
            self.assertEqual(r.returncode, 1)
            first.close()

    def test_hands_that_come_later(self):
        later, got = qh_talk.Later(), []
        hands = FakeHands()
        later.start(SimpleNamespace(kind="open", name="X"),
                    lambda *a: got.append(a))
        later.stop()
        self.assertEqual(hands.did, [])
        later.arrive(hands)
        self.assertEqual(hands.did, [("open", "X"), "stop"])
        self.assertEqual(got, [(True, "fine")])
        self.assertEqual(later.look(), "in front: Settings")
        self.assertIsNone(later.eyes()())

    def test_the_bubble_comes_later_than_the_first_word(self):
        shown = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, XDG_RUNTIME_DIR=d), \
                mock.patch.object(qh_talk, "is_down", lambda key: True), \
                mock.patch.object(qh_talk, "talk"), \
                mock.patch.object(qh_talk, "Hands", lambda *a: FakeHands()):
            session = qh_talk.Session("KEY_F13", lambda *a: None)
            self.addCleanup(session.line.socket.close)
            session.voice.ears_for = FakeEars
            session.voice.begin()
            session.voice._jobs.join()
            session.attach(None, {"show_words": lambda *a: shown.append(a),
                                  "watching": True}, None)
            self.assertEqual(shown, [("listening",)])
            session._on_chat("result", {"result": " Done. "}, 0)
            self.assertEqual(shown, [("listening",)])  # still listening
            session.voice.call_off()
            session.voice._jobs.join()
            session._on_chat("result", {"result": " Done. "}, 0)
            self.assertEqual(shown[-1], ("done", "Done."))

    def test_a_key_that_was_only_tapped(self):
        voice = Voice(FakeHands(), None, ears=FakeEars)
        voice.begin()
        voice.tapped()
        voice._jobs.join()
        self.assertEqual(voice.state, "open")


class SetupTests(unittest.TestCase):
    def test_the_model_is_checked_and_nothing_is_done_twice(self):
        with tempfile.TemporaryDirectory() as d:
            python, model = os.path.join(d, "python"), os.path.join(
                d, "ears", qh_voice.MODEL)
            with open(python, "w") as f:  # has the packages, and listens
                f.write("#!/bin/sh\necho '{\"is\": \"final\"}'\n")
            os.chmod(python, 0o755)
            with open(os.path.join(d, qh_voice.MODEL), "wb") as f:
                f.write(b"model")
            digest = hashlib.sha256(b"model").hexdigest()
            for want, right in (("0" * 64, False), (digest, True),
                                ("not read again", True)):
                with mock.patch.object(qh_talk, "ears_place", lambda: (
                        python, model)), mock.patch.object(
                            qh_talk, "MODEL", (5, want, "file://%s/" % d)), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    if right:
                        qh_talk.setup()
                        self.assertIn("Ready", out.getvalue())
                    else:
                        with self.assertRaises(SystemExit):
                            qh_talk.setup()
                self.assertEqual(os.listdir(os.path.dirname(model)),
                                 [qh_voice.MODEL] if right else [])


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
