"""qh_voice: from the talk key to the hands and the AI, with a listener and
hands that only pretend. No microphone, no Claude, no real key."""
import contextlib
import hashlib
import io
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import qh_chat
import qh_hidden
import qh_speak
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
        self.question = None  # of the AI: a list for the answers
        self.turns = 0        # of the AI that are over
        self.looked = threading.Event()  # the window in front has been read
        self.looked.set()

    def eyes(self):
        return self.place and (lambda: self.place)

    def at_work(self):
        return self.busy

    def over(self):
        self.turns += 1

    def asked(self):
        return self.question is not None

    def answer(self, text):
        if self.question is None:
            return False
        self.question.append(text)
        return True

    def names(self):
        yield "program", Names({"Firefox": "ff", "Spotify": "sp"})
        self.looked.wait(5)
        yield "control", Names({"Save": ("Save", 5, 5)})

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
        self.voice.now.named.wait(2)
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

    def test_a_microphone_that_nobody_holds_open_goes_off_by_itself(self):
        """At once after an accident; words that were said still count."""
        with mock.patch.object(qh_voice, "SILENT_S", 0.05):
            for words, told in ((), "cancel"), (("open", "open it"), "stop"):
                self.press(True)
                self.press(False, 0.01)
                for text in words:
                    self.time += 0.04  # later than 0.05 s in all
                    FakeEars.all[-1].text(text)
                    self.settle()
                    self.assertEqual(self.voice.state, "open")
                self.time += 0.06
                end = time.monotonic() + 2
                while self.voice.state != "idle" and time.monotonic() < end:
                    time.sleep(0.01)
                self.settle()
                self.assertEqual(self.voice.state, "idle")
                self.assertEqual(FakeEars.all[-1].told, [told])

    def test_the_watcher_never_waits(self):
        gate = threading.Event()
        self.hands.start = lambda step, then: gate.wait(5)
        self.hands.names = lambda: gate.wait(5) and ()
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

    def test_it_works_without_the_bubble(self):
        self.voice.show = lambda *a: 1 / 0
        self.speak("turn it up now")
        self.speak("turn it down now")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.voice.state, "idle")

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

    def test_a_short_sentence_waits_for_the_names(self):
        """The window is still being read when the key goes up."""
        self.hands.looked.clear()
        self.press(True)
        self.press(False, 0.5)
        FakeEars.all[-1].final("Click on save.")
        self.voice._jobs.join()
        self.assertEqual((self.hands.did, self.sent), ([], []))
        self.hands.looked.set()
        self.settle()
        self.assertEqual(self.hands.did, [("click", "Save")])
        self.assertEqual(self.sent, [])

    def test_only_a_sentence_that_names_something_waits_and_not_for_long(self):
        self.hands.looked.clear()
        with mock.patch.object(qh_voice, "NAMES_S", 0.05):
            for text in "Make it louder.", "Click on save.":
                self.press(True)
                self.press(False, 0.5)
                FakeEars.all[-1].final(text)
                self.settle()
                self.assertEqual(self.sent.pop().split("\n")[0], text)
        self.hands.looked.set()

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
                            (ec.EV_REL, ec.REL_X, 30),
                            (ec.EV_KEY, ec.KEY_F13, 0),
                            (ec.EV_REL, ec.REL_X, 40),
                            (ec.EV_KEY, ec.KEY_A, 1)]]
        device = Device()
        evdev = mock.Mock(ecodes=ec, list_devices=lambda: [device.path],
                          InputDevice=lambda path: device)
        voice = mock.Mock(code=ec.KEY_F13)
        voice.moved.side_effect = [True, False]  # while speaking, and later
        ctx = {"fake": None, "voice": voice}
        with mock.patch.dict(sys.modules, {"evdev": evdev}), \
                mock.patch.object(q, "new_latch") as latch, \
                mock.patch.object(q, "AbsMoves"), \
                mock.patch.object(q, "device_kinds", lambda d, e: {
                    "keyboard", "pointer"}), \
                mock.patch.object(q.selectors, "DefaultSelector") as sel, \
                self.assertRaises(End):
            sel.return_value.select.return_value = [
                (SimpleNamespace(data=device), 1)]
            q._evdev_watcher(ctx)
        latch.return_value.on_key.assert_called_once_with("other")  # the A
        # for the pause a key that is only let go would be one still held
        latch.return_value.on_release.assert_not_called()
        latch.return_value.on_move.assert_called_once_with(40)

    def watch(self, voice, name, *devices, rounds=3, reads=1):
        """watch() on pretend devices: (name, keys it has, keys that are down
        already, what it says). Returns those it has read."""
        class End(BaseException):
            pass

        class Device:
            def __init__(self, name, keys, down, says):
                self.name, self.keys, self.down = name, keys, down
                self.path, self.says, self.reads = name, says, 0
                self.fd, self.other = os.pipe()
                os.write(self.other, b"x")

            def fileno(self):
                return self.fd

            def capabilities(self):
                return {ec.EV_KEY: self.keys}

            def active_keys(self):
                return self.down

            def close(self):
                pass

            def read(self):
                self.reads += 1
                if self.reads > reads:
                    raise OSError("unplugged")
                return [SimpleNamespace(type=ec.EV_SYN, code=0, value=0)] + [
                    SimpleNamespace(type=ec.EV_KEY, code=c, value=v)
                    for c, v in self.says]
        there, left = {d[0]: Device(*d) for d in devices}, [rounds]

        def paths():
            left[0] -= 1
            if left[0] < 0:
                raise End
            return list(there)
        evdev = mock.Mock(ecodes=ec, list_devices=paths, InputDevice=there.get)
        with mock.patch.dict(sys.modules, {"evdev": evdev}), \
                self.assertRaises(End):
            qh_voice.watch(voice, name, 0.01)
        for d in there.values():
            os.close(d.fd), os.close(d.other)
        return [n for n, d in there.items() if d.reads]

    def test_the_talk_key_is_read_where_it_is(self):
        voice = mock.Mock(down=False)
        read = self.watch(
            voice, "KEY_F13",
            ("mouse with keys", [ec.KEY_F13], [], [
                (ec.KEY_F13, 1), (ec.KEY_F13, 2), (ec.KEY_F13, 0)]),
            ("keyboard", [ec.KEY_ESC, ec.KEY_A], [], []),
            ("power button", [ec.KEY_POWER], [], []),
            ("qwen-hands", [ec.KEY_F13, ec.KEY_ESC], [], []))
        self.assertEqual(voice.key.mock_calls,
                         [mock.call(True), mock.call(False)])
        self.assertEqual(read, ["mouse with keys", "keyboard"])
        voice.tapped.assert_not_called()  # nobody had begun

    def test_what_calls_a_sentence_off(self):
        for name, key, calls in (
                ("KEY_F13", ec.KEY_W, []),
                ("KEY_F13", ec.KEY_ESC, [mock.call()]),
                ("KEY_RIGHTCTRL", ec.KEY_C, [mock.call(held=True)]),
                ("KEY_RIGHTCTRL", ec.BTN_LEFT, []),
                ("KEY_RIGHTCTRL", ec.KEY_ESC, [mock.call()])):
            voice = mock.Mock(down=False)
            self.watch(voice, name, ("keyboard", [ec.KEY_ESC, key, getattr(
                ec, name)], [], [(key, 1), (key, 0)]))
            self.assertEqual(voice.call_off.mock_calls, calls, name)

    def test_a_key_that_does_not_exist(self):
        with self.assertRaises(AttributeError):
            qh_voice.watch(mock.Mock(), "F13")

    def test_the_key_that_started_it_all(self):
        """Is it still down when somebody looks for the first time?"""
        for down in [ec.KEY_F13], []:
            voice = mock.Mock(down=True)
            self.watch(voice, "KEY_F13", ("keyboard", [ec.KEY_F13], down, []),
                       rounds=1)
            self.assertEqual(voice.tapped.called, not down)

    def test_nothing_to_read_is_no_reason_to_give_it_up(self):
        voice, says = mock.Mock(down=True), []

        class Keyboard(list):  # its events: at first there are none
            def __iter__(self):
                says.append(1)
                if len(says) == 1:
                    raise BlockingIOError
                if len(says) == 2:
                    return iter([(ec.KEY_F13, 0)])
                raise OSError
        self.watch(voice, "KEY_F13", ("keyboard", [ec.KEY_F13], [ec.KEY_F13],
                                      Keyboard()), rounds=6, reads=9)
        self.assertEqual(voice.key.mock_calls[0], mock.call(False))
        self.assertEqual(len(says), 3)

    def test_a_keyboard_that_is_gone_holds_no_key(self):
        voice = mock.Mock(down=True)
        self.watch(voice, "KEY_F13", (
            "keyboard", [ec.KEY_F13], [ec.KEY_F13], []))
        self.assertEqual(voice.key.mock_calls, [mock.call(False)])

    def test_the_microphone_of_the_users_own_desktop(self):
        """Also when the hands have moved to another one."""
        with mock.patch.object(qh_voice, "ears_place", lambda: (
                    sys.executable, __file__)), \
                mock.patch.dict(os.environ, XDG_RUNTIME_DIR="/run/hidden"), \
                mock.patch.object(qh_voice.subprocess, "Popen") as popen:
            popen.return_value.stdout = []
            qh_voice.Ears(lambda event: None)
        env = popen.call_args.kwargs["env"]
        self.assertEqual(env, qh_voice.ENV)
        self.assertNotEqual(env.get("XDG_RUNTIME_DIR"), "/run/hidden")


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
EARS = r"""
import json, sys, time
now = time.monotonic()
print(json.dumps({"is": "recording", "at": now}), flush=True)
sys.stdin.readline()          # "stop": the key went up
print(json.dumps({"is": "final", "text": "make it louder", "words": [],
                  "began": now, "at": time.monotonic()}), flush=True)
"""


def put(folder, name, text):
    """A program for a test."""
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        f.write("#!%s\n%s" % (sys.executable, text))
    os.chmod(path, 0o755)
    return path


class ChatTests(unittest.TestCase):
    """qh_chat, with programs that answer like Claude Code."""
    START = "import json, sys\nsys.stdout.reconfigure(line_buffering=True)\n" \
        "def say(**m): print(json.dumps(m))\n"

    def chat(self, program):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.got, self.news = [], threading.Condition()

        def on(kind, data, when):
            with self.news:
                self.got.append((kind, chat.idle.is_set()))
                self.news.notify_all()
        chat = qh_chat.Chat("{}", on, program=put(
            folder.name, "claude", self.START + program))
        self.addCleanup(chat.close)
        chat.start()
        return chat

    def wait(self, kind, times=1):
        with self.news:
            self.assertTrue(self.news.wait_for(lambda: [
                k for k, _ in self.got].count(kind) >= times, 5), self.got)

    def test_claude_that_only_the_shell_of_the_user_finds(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, HOME=home, PATH="/usr/bin"):
            self.assertEqual(qh_chat.found("no-such-program"),
                             "no-such-program")
            os.makedirs(os.path.join(home, ".local", "bin"))
            path = put(os.path.join(home, ".local", "bin"),
                       "no-such-program", "")
            self.assertEqual(qh_chat.found("no-such-program"), path)
            self.assertEqual(qh_chat.found("sh"), "/usr/bin/sh")

    def test_two_sentences_with_one_answer(self):
        """What comes while a tool runs is answered with what was before."""
        chat = self.chat("""for line in sys.stdin:
    say(type="system", subtype="init", session_id="s")
    sys.stdin.readline()
    say(type="result", result="both")""")
        chat.ask("open the settings")
        self.assertFalse(chat.idle.is_set())
        chat.ask("and make it louder")
        self.wait("result")
        self.assertTrue(chat.idle.is_set())

    def test_the_next_answer_begins_at_once(self):
        chat = self.chat("""sys.stdin.readline()
say(type="system", subtype="init", session_id="s")
say(type="result", result="one")
say(type="system", subtype="init", session_id="s")
sys.stdin.readline()
say(type="result", result="two")
sys.stdin.read()""")
        chat.ask("one")
        self.wait("ready", 2)
        self.assertEqual(self.got, [("ready", False), ("result", True),
                                    ("ready", False)])
        chat.ask("two")
        self.wait("result", 2)
        self.assertTrue(chat.idle.is_set())

    def test_an_answer_that_was_ended_is_not_a_result(self):
        """It ends as with a real Claude Code: an error, and the next begins."""
        chat = self.chat("""for line in sys.stdin:
    if json.loads(line)["type"] == "control_request":
        say(type="result", subtype="error_during_execution", is_error=True)
        sys.stdin.readline()
        say(type="result", subtype="success", result="the other one")
        say(type="result", subtype="error_during_execution")
    else:
        say(type="system", subtype="init", session_id="s")""")
        chat.ask("open the settings")
        self.wait("ready")
        chat.interrupt()
        chat.ask("no, the other one")
        self.wait("result", 2)  # an error that nobody asked for is one, too
        self.assertEqual([k for k, _ in self.got],
                         ["ready", "cut", "result", "result"])

    def test_one_that_has_ended_takes_nothing_from_the_next(self):
        chat = self.chat("""sys.stdin.readline()
say(type="result", result="one")""")
        for n in 1, 2, 3:
            chat.start()  # does nothing while it runs
            chat.ask("hello")
            self.wait("result", n)
            self.wait("ended", n)


class AloneTests(unittest.TestCase):
    """The launcher: one process that listens, starts a chat and is its
    server. A pretend Claude and a pretend listener."""

    def launch(self, folder, *args, **env):
        put(folder, "claude", CLAUDE)
        ears = put(folder, "ears", EARS)
        env = dict({k: v for k, v in os.environ.items() if k not in
                    qh_hidden.OUTSIDE}, PATH=folder + ":" + os.environ["PATH"],
                   XDG_RUNTIME_DIR=folder, QWEN_HANDS_VOICE_STAY="1",
                   QWEN_HANDS_EARS_PYTHON=ears, HOME=folder,
                   QWEN_HANDS_EARS_MODEL=ears, **env)
        # never the real keyboard
        code = ("import os, sys, threading, qh_speak, qh_voice\n"
                "qh_voice.watch = lambda *a: None\n"
                "class Voice(qh_voice.Voice):\n"
                "    def begin(self):\n"
                "        super().begin()\n"
                "        threading.Timer(.8, self.key, [False]).start()\n"
                "class Session(qh_speak.Session):\n"
                "    def attach(self, server, ctx, jobs):\n"
                "        ctx['screen'].ensure()\n"
                "        print('in', os.environ['XDG_RUNTIME_DIR'],\n"
                "              ctx['screen'].width, file=sys.stderr)\n"
                "        super().attach(server, ctx, jobs)\n"
                "qh_speak.Voice, qh_speak.Session = Voice, Session\n"
                "sys.exit(qh_speak.main(%r))" % (["--key", "KEY_F13", *args],))
        start = time.monotonic()
        r = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("did: make it louder", r.stderr)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual([f for f in os.listdir(folder) if "voice" in f and
                          not f.endswith(".lock")], [])
        return r.stderr

    def test_from_the_key_to_the_answer(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "log")
            self.launch(d, QWEN_HANDS_FAKE=log, QWEN_HANDS_SEAT="1")
            with open(log) as f:
                self.assertIn('"ctrl", "-k", "s"', f.read())

    @unittest.skipUnless(shutil.which("sway") and
                         shutil.which("dbus-run-session") and
                         os.access(qh_hidden.SEAT, os.X_OK),
                         "needs sway and hidden/build.sh")
    def test_the_hands_on_a_hidden_desktop(self):
        with tempfile.TemporaryDirectory() as d:
            said = self.launch(d, "--hidden", QWEN_HANDS_HIDDEN_SIZE="900x700")
            self.assertIn("in %s/qh-hidden-" % d, said)
            self.assertIn(" 900\n", said)
            end = time.monotonic() + 5  # it ends with the launcher
            while time.monotonic() < end and any(
                    f.startswith("qh-hidden") for f in os.listdir(d)):
                time.sleep(0.02)
            self.assertFalse(any(f.startswith("qh-hidden")
                                 for f in os.listdir(d)))

    def test_no_hidden_desktop(self):
        """It says so and ends, instead of working on the user's own."""
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, XDG_RUNTIME_DIR=d), \
                mock.patch.object(qh_speak, "HERE", d), \
                mock.patch.object(qh_speak, "Session") as session, \
                mock.patch.object(qh_voice, "watch"), \
                mock.patch.object(qh_speak.subprocess, "Popen") as popen:
            popen.return_value.stdout.readline.return_value = ""
            session.return_value.close.side_effect = SystemExit
            self.addCleanup(lambda: qh_speak.alone.file.close())
            with self.assertRaises(SystemExit):
                qh_speak.main(["--key", "KEY_F13", "--hidden"])
            self.assertEqual(session.return_value.voice.show.mock_calls, [
                mock.call("off", "the hidden desktop did not start")])

    def test_only_one_at_a_time(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, XDG_RUNTIME_DIR=d):
            self.assertTrue(qh_speak.alone("KEY_F13"))
            first = qh_speak.alone.file
            for key, there in ("KEY_F13", 1), ("KEY_F14", 0):
                r = subprocess.run([
                    sys.executable, "-c", "import qh_speak, sys; sys.exit("
                    "not qh_speak.alone(%r))" % key], cwd=HERE)
                self.assertEqual(r.returncode, there)
            first.close()

    def test_hands_that_come_later(self):
        later, got = qh_speak.Later(), []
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

    def session(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR=folder.name):
            session = qh_speak.Session("KEY_F13", lambda *a: None)
        self.addCleanup(session.line.socket.close)
        session.voice.ears_for = FakeEars
        return session

    @unittest.skipUnless(ec, "no evdev")
    def test_the_bubble_comes_later_than_the_first_word(self):
        session, shown, ctx = self.session(), [], {}
        with mock.patch.object(qh_speak, "Hands", lambda *a: FakeHands()):
            session.voice.begin()
            session.voice._jobs.join()
            ctx["show_words"] = lambda *a: shown.append(a)
            session.attach(None, ctx, None)
        self.assertEqual(ctx["voice"].code, ec.KEY_F13)
        self.assertEqual(shown, [("listening",)])
        session._on_chat("result", {"result": " Done. "}, 0)
        self.assertEqual(shown, [("listening",)])  # still listening
        session.voice.call_off()
        session.voice._jobs.join()
        session._on_chat("result", {"result": " Done. "}, 0)
        self.assertEqual(shown[-1], ("done", "Done."))
        ctx["show_words"] = lambda *a: shown.append("another")
        session.voice.tell("off")
        self.assertEqual(shown[-1], "another")

    def test_only_a_whole_answer_ends_the_turn(self):
        session, shown, hands = self.session(), [], FakeHands()
        session.voice.show = lambda *a: shown.append(a)
        session.hands.arrive(hands)
        session._on_chat("cut", {"subtype": "error_during_execution"}, 0)
        self.assertEqual((shown, hands.turns), ([], 0))
        session._on_chat("result", {"result": "Done."}, 0)
        self.assertEqual((shown, hands.turns), ([("done", "Done.")], 1))

    def test_claude_ends_by_itself(self):
        session, shown = self.session(), []
        session.voice.show = lambda *a: shown.append(a)
        session.chat.process = mock.Mock()
        session._on_chat("ended", 1, 0)
        self.assertEqual(shown, [("off", "Claude Code has ended (1)")])
        session.chat.process = None  # closed, as after a while
        session._on_chat("ended", 0, 0)
        self.assertEqual(len(shown), 1)

    def test_a_key_that_cannot_be_watched(self):
        """Nobody would see it go up: the microphone must not stay on."""
        with tempfile.TemporaryDirectory() as d:
            put(d, "claude", "import sys; sys.stdin.read()")
            ears = put(d, "ears", """import sys
def note(word): open(sys.argv[0] + "." + word, "w").close()
note("on")
sys.stdin.readline() or note("off")""")
            env = dict(os.environ, PATH=d + ":" + os.environ["PATH"], HOME=d,
                       XDG_RUNTIME_DIR=d, QWEN_HANDS_FAKE=os.path.join(
                           d, "log"), QWEN_HANDS_EARS_PYTHON=ears,
                       QWEN_HANDS_EARS_MODEL=ears)
            r = subprocess.run([sys.executable, "-c", """
import os, sys, time, qh_speak, qh_voice
def watch(voice, name):
    while not os.path.exists(%r):
        time.sleep(0.01)
    raise OSError("no such key")
qh_voice.watch = watch
sys.exit(qh_speak.main(["--key", "KEY_F13"]))""" % (ears + ".on")], cwd=HERE,
                               env=env, capture_output=True, text=True,
                               timeout=20)
            self.assertIn("cannot watch KEY_F13: no such key", r.stderr)
            end = time.monotonic() + 5
            while time.monotonic() < end and not os.path.exists(
                    ears + ".off"):
                time.sleep(0.01)
            self.assertTrue(os.path.exists(ears + ".off"))
            self.assertEqual([f for f in os.listdir(d) if "voice" in f and
                              not f.endswith(".lock")], [])

    def test_while_it_ends_the_key_is_for_the_next(self):
        session = self.session()
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR=os.path.dirname(
                session.line.path)), mock.patch.object(qh_speak.os, "_exit"):
            self.assertTrue(qh_speak.alone("KEY_F13"))
            session.close()
            session.voice.key(True)
            session.voice._jobs.join()
            self.assertEqual(session.voice.state, "idle")
            self.assertTrue(qh_speak.alone("KEY_F13"))
            qh_speak.alone.file.close()

    def test_a_key_that_was_only_tapped(self):
        voice = Voice(FakeHands(), None, ears=FakeEars)
        voice.begin()
        voice.tapped()
        voice._jobs.join()
        self.assertEqual(voice.state, "open")


class SetupTests(unittest.TestCase):
    def test_only_known_files_are_installed(self):
        """A version number alone would take any file that is added to it."""
        ran = []

        def run(argv, **more):
            ran.append((argv[1:], more.get("input")))
            return SimpleNamespace(returncode=1)  # nothing is there yet
        with tempfile.TemporaryDirectory() as d, mock.patch.object(
                qh_speak, "ears_place", return_value=(
                    sys.executable, os.path.join(d, "model"))), \
                mock.patch("subprocess.run", run), \
                mock.patch("urllib.request.urlopen",  # not the model, too
                           side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            qh_speak.setup()
        argv, needs = ran[-1]
        self.assertIn("--require-hashes", argv)
        self.assertIn("--no-deps", argv)
        for line in needs.replace("\\\n", "").splitlines():
            self.assertRegex(line, r"^[\w-]+==[\d.]+( +--hash=sha256:"
                             r"[0-9a-f]{64})+$")
        named = " ".join(" ".join(argv) for argv, _ in ran)
        self.assertNotIn("transcribe-cpp", named)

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
                with mock.patch.object(qh_speak, "ears_place", lambda: (
                        python, model)), mock.patch.object(
                            qh_speak, "MODEL", (5, want, "file://%s/" % d)), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    if right:
                        qh_speak.setup()
                        self.assertIn("Ready", out.getvalue())
                    else:
                        with self.assertRaises(SystemExit):
                            qh_speak.setup()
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
        self.main()
        return got[0]

    def main(self):
        """The server's main thread has time for the voice."""
        while not self.jobs.empty():
            word, job = self.jobs.get_nowait()
            self.assertEqual(word, "job")
            job()

    def test_windows_by_any_of_their_names(self):
        names = self.hands.windows()
        for word, ident in (("kate", 7), ("notes", 7), ("discord", 8)):
            self.assertEqual(names.find([word])[1], ident)

    def test_a_desktop_that_has_to_be_asked(self):
        """KDE: which windows there are, and where the pointer is."""
        del self.ctx["niri_watch"]
        eyes = mock.Mock()
        eyes.where.return_value = 3, 4
        kde = SimpleNamespace(windows=lambda: self.wins, eyes=lambda: eyes)
        self.hands.q.desktop = lambda: kde
        self.assertEqual(self.hands.windows().values["discord"][1], 8)
        screen = self.ctx["screen"] = SimpleNamespace(width=0, height=0)
        # nobody has asked for its size before the first press
        screen.ensure = lambda: vars(screen).update(width=9, height=8)
        with mock.patch.dict(os.environ):
            os.environ.pop("QWEN_HANDS_SEAT", None)
            look = self.hands.eyes()
            self.assertEqual(look(), (3, 4))
            eyes.where.assert_called_once_with(9, 8)
            look.close()
            eyes.close.assert_called_once()
            kde.windows = mock.Mock(side_effect=RuntimeError("no answer"))
            self.assertEqual(self.hands.windows().values, {})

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

    def test_a_step_that_breaks_is_told(self):
        """It runs in the thread that does the AI's calls, too."""
        self.hands.q.handle = mock.Mock(side_effect=OSError("no desktop"))
        self.assertEqual(self.do("click", ("Save", 5, 5)),
                         (False, "no desktop"))

    def test_a_job_that_breaks_does_not_end_the_server(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-c", """
import qwen_hands
qwen_hands.main([], lambda server, ctx, jobs: jobs.put(
    ("job", lambda: 1 / 0)))"""], cwd=HERE, capture_output=True, text=True,
                env=dict(os.environ, QWEN_HANDS_FAKE=os.path.join(d, "log")),
                input='{"jsonrpc": "2.0", "id": 5, "method": "ping"}\n',
                timeout=20)
        self.assertIn('"id": 5', r.stdout, r.stderr[-900:])

    def test_a_new_request_says_go_on(self):
        self.ctx.update(stopped=True, pauser=mock.Mock())
        self.hands.again()
        self.main()
        self.assertFalse(self.ctx["stopped"])
        self.ctx["pauser"].go.assert_called_once_with()

    def test_a_stopped_plan_does_not_go_on_with_the_next_request(self):
        """Even when that comes while a slow step of it still runs."""
        q, begun, done = self.q, threading.Event(), []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ctx = q.make_context(os.path.join(folder.name, "log"))
        hands = qh_voice.Hands(q, ctx, self.jobs)

        def slow(args, ctx):
            begun.set()
            time.sleep(0.6)
            return {"content": []}

        def main():  # of the server: the plan, and then what the voice wants
            q.handle({"id": 1, "method": "tools/call", "params": {
                "name": "run_actions", "arguments": {"actions": [
                    {"tool": "press", "args": {"key": "a"}},
                    {"tool": "move", "args": {"x": 5, "y": 5}}]}}}, ctx)
            done.append("over")
            while "said" not in done:
                self.jobs.get(timeout=5)[1]()
        with mock.patch.dict(q.TOOL_FUNCS, press=slow, move=lambda *_: done
                             .append("moved") or {"content": []},
                             open_app=lambda *_: done.append("opened") or {
                                 "content": []}):
            server = threading.Thread(target=main)
            server.start()
            begun.wait(5)
            hands.stop()
            hands.start(SimpleNamespace(kind="open", name="X", value="x"),
                        lambda ok, text: done.append("said"))
            server.join(10)
        self.assertEqual(done, ["over", "opened", "said"])

    def test_a_request_while_the_user_has_the_hidden_desktop(self):
        """Their mouse in there: what they interrupted stays interrupted."""
        free = threading.Event()
        self.ctx.update(stopped=True, _link=SimpleNamespace(free=free))
        self.hands.again()
        self.main()
        self.assertTrue(self.ctx["stopped"])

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
