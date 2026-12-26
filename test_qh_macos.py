"""Tests for the macOS port. No event reaches the desktop: the helper runs
with QH_MAC_DRY, which builds every event and writes it down instead of
posting it, and nothing here reads window titles or takes a picture."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import qh_desktop
import qh_sandbox
import qwen_hands as q

HELPER = qh_desktop.MacOS.path()
on_mac = unittest.skipUnless(sys.platform == "darwin", "needs a Mac")
built = unittest.skipUnless(os.access(HELPER, os.X_OK),
                            "capture/qh-mac not built (capture/build.sh)")

MOVED, KEY_DOWN, KEY_UP, FLAGS, SCROLL = 5, 10, 11, 12, 22
LEFT_DOWN, LEFT_UP, DRAGGED = 1, 2, 6
COMMAND, SHIFT, OPTION, CTRL = 1 << 20, 1 << 17, 1 << 19, 1 << 18
MODS = COMMAND | SHIFT | OPTION | CTRL


class DetectTests(unittest.TestCase):
    def test_a_mac_is_macos_even_with_xquartz(self):
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            os.environ.pop("QWEN_HANDS_DESKTOP", None)
            self.assertEqual(qh_desktop.detect(), "macos")
        self.assertEqual(qh_desktop.detect({"DISPLAY": ":0"}), "x11")


class FakeHelper:
    """Stands in for client.Capture: recorded answers, commands kept."""

    def __init__(self, answers=()):
        self.answers = dict(answers)
        self.sent = []

    def data(self, line):
        self.sent.append(line)
        return json.dumps(self.answers[line])

    def do(self, line, retry=False):
        self.sent.append(line)


# made up, in the helper's shape
WINDOWS = [
    {"id": 7, "title": "One", "app": "com.example.One", "pid": 70, "focused": True,
     "space": 3, "x": -20, "y": 40, "w": 800, "h": 600},
    {"id": 8, "title": "Two", "app": "com.example.Two", "pid": 80, "focused": False,
     "space": 4, "x": 0, "y": 40, "w": 1512, "h": 900}]


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.h = FakeHelper({
            "windows": WINDOWS, "focused": WINDOWS[0], "ids": [[7, 9], 7],
            "layout": "com.apple.keylayout.Spanish-ISO",
            "charmap": {"a": [0, []], "/": [26, [56]], ",": [43, []],
                        "\u00f1": [41, []]}})
        self.d = qh_desktop.MacOS(runner=self.run_command, helper=self.h)
        self.ran, self.apps = [], {"Notes", "Google Chrome"}

    def run_command(self, argv, **kw):
        self.ran.append(argv)
        if argv[2] not in self.apps:
            raise RuntimeError("Unable to find application named %r" % argv[2])
        return ""

    def test_windows_have_places_and_spaces(self):
        ws = self.d.windows()
        self.assertEqual([w["id"] for w in ws], [7, 8])
        self.assertEqual(ws[0]["screen_pos"], [-20, 40])
        self.assertEqual(ws[0]["layout"]["window_size"], [800, 600])
        self.assertEqual([w["workspace_id"] for w in ws], [3, 4])
        self.assertEqual(self.d.focused_window()["id"], 7)
        self.assertEqual(self.d.window_ids(), ({7, 9}, 7))
        self.d.focus(8)
        self.assertEqual(self.h.sent[-1], "focus 8")

    def test_window_position_is_never_cached(self):
        ctx = {"fake": None}
        with mock.patch.object(q, "desktop", lambda: self.d):
            win = self.d.focused_window()
            self.assertEqual(q.window_origin(ctx, win), (-20, 40, None))
            win["screen_pos"] = [5, 6]  # PaperWM moved it
            self.assertEqual(q.window_origin(ctx, win), (5, 6, None))

    def test_key_names_and_characters(self):
        self.d.wtype(["wtype", "-M", "logo", "-k", "comma", "-m", "logo"])
        self.assertEqual(self.h.sent[-4:], ["key 55 1", "key 43 1", "key 43 0", "key 55 0"])
        self.h.sent.clear()
        self.d.wtype(["wtype", "-M", "logo", "-k", "/", "-m", "logo"])  # shift+7 here
        self.assertEqual([s for s in self.h.sent if s.startswith("key")],
                         ["key 55 1", "key 56 1", "key 26 1", "key 26 0", "key 56 0", "key 55 0"])
        with self.assertRaises(RuntimeError):
            self.d.wtype(["wtype", "-k", "XF86Eject"])
        self.d.wtype(["wtype", "--", 'say "\u00e9"\U0001f600'])
        self.assertEqual(json.loads(self.h.sent[-1][len("text "):]), 'say "\u00e9"\U0001f600')

    def test_every_key_name_press_knows_is_on_a_mac_or_says_so(self):
        missing = set()
        for name in q.UINPUT_KEY_NAMES:
            try:
                self.d.key_number(q.uinput_key(name))
            except RuntimeError:
                missing.add(name)
        self.assertEqual(missing, {"menu", "print", "caps_lock"})
        self.assertEqual(self.d.key_number(q.uinput_key("super")), 55)

    def test_keys_are_released_when_a_press_fails(self):
        def do(line, retry=False):
            self.h.sent.append(line)
            if line == "key 43 1":
                raise RuntimeError("the helper died")
        self.h.do = do
        with self.assertRaises(RuntimeError):
            self.d.wtype(["wtype", "-M", "ctrl", "-k", "comma"])
        self.assertEqual(self.h.sent[-2:], ["key 43 0", "key 59 0"])

    def test_open_app_by_name_or_program(self):
        self.d.spawn(["Google", "Chrome"])
        self.assertEqual(self.ran, [["open", "-a", "Google Chrome"]])
        self.d.spawn(["Notes", "https://example.com"])
        self.assertEqual(self.ran[-1], ["open", "-a", "Notes", "https://example.com"])
        self.d.spawn(["Notes", "--new"])
        self.assertEqual(self.ran[-1], ["open", "-a", "Notes", "--args", "--new"])
        with self.assertRaisesRegex(RuntimeError, "Unable to find"):
            self.d.spawn(["no-such-program-qh"])


@on_mac
@built
class HelperTests(unittest.TestCase):
    """The real helper, dry: which events would macOS get?"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="qh-mac-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.log = os.path.join(self.dir, "events")
        env = mock.patch.dict(os.environ, {"QH_MAC_DRY": self.log,
                                           "QH_MAC_HOLD_LIMIT": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.d = qh_desktop.MacOS()
        self.ctx = {"fake": None, "speed": "instant", "stopped": False}
        self.p = q.MacPointer(self.ctx)
        patch = mock.patch.object(q, "desktop", lambda: self.d)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.close)

    def close(self):
        if self.d._helper is not None:
            self.d._helper.close()

    def events(self):
        try:
            with open(self.log, encoding="utf-8") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def wait_for(self, test, seconds=4):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not test(self.events()):
            time.sleep(0.05)
        self.assertTrue(test(self.events()), self.events())

    def test_the_watcher_ignores_every_event_we_make(self):
        self.p.move(10, 10)
        for b in q.POINTER_BUTTONS:
            self.p.press(b)
            self.p.move(200, 200)
            self.p.release(b)
        self.p.wheel(-2)
        for k in ("KEY_ESC", "KEY_ESC", "KEY_ENTER", "KEY_LEFTMETA", "KEY_A"):
            self.p.key(k, True)
            self.p.key(k, False)
        self.d.do('text "\u00e9"')
        ev = self.events()
        self.assertEqual(len(ev), 23)
        self.assertEqual({e["watcher"] for e in ev}, {""})

    def test_click_and_double_click(self):
        self.p.move(100, 200)
        for _ in range(2):
            self.p.press("left")
            self.p.release("left")
        self.p.move(120, 200)  # the next cell of a grid is not a double click
        self.p.press("left")
        self.p.release("left")
        ev = [e for e in self.events() if e["type"] in (LEFT_DOWN, LEFT_UP)]
        self.assertEqual([e["clicks"] for e in ev], [1, 1, 2, 2, 1, 1])
        self.assertEqual([(e["x"], e["y"]) for e in ev][:1], [(100, 200)])
        self.assertEqual(len({e["number"] for e in ev}), 3)

    def test_a_drag_moves_in_steps_with_one_event_number(self):
        self.p.move(100, 100)
        self.p.press("left")
        self.p.glide(300, 100, 0)  # "instant" speed
        self.p.release("left")
        ev = self.events()[1:]
        self.assertEqual([e["type"] for e in ev],
                         [LEFT_DOWN] + [DRAGGED] * (len(ev) - 2) + [LEFT_UP])
        self.assertGreaterEqual(len(ev), 12)
        self.assertEqual(len({e["number"] for e in ev}), 1)
        self.assertEqual(sum(e["dx"] for e in ev), 200)

    def test_command_shortcut_and_arrows(self):
        self.p.key("KEY_LEFTMETA", True)
        self.p.key("KEY_C", True)
        self.p.key("KEY_C", False)
        self.p.key("KEY_LEFTMETA", False)
        self.p.key("KEY_LEFT", True)
        self.p.key("KEY_LEFT", False)
        ev = self.events()
        self.assertEqual([(e["type"], e["key"], e["flags"] & MODS) for e in ev],
                         [(FLAGS, 55, COMMAND), (KEY_DOWN, 8, COMMAND), (KEY_UP, 8, COMMAND),
                          (FLAGS, 55, 0), (KEY_DOWN, 123, 0), (KEY_UP, 123, 0)])
        self.assertTrue(ev[4]["flags"] & (1 << 23))  # arrows carry the fn mark

    def test_scroll_down_is_negative_and_text_is_whole(self):
        self.p.move(5, 5)
        self.p.wheel(-2)
        self.d.do("text " + json.dumps("\u00f1\u00e9\U0001f469\u200d\U0001f4bb"))
        ev = self.events()
        self.assertEqual((ev[1]["type"], ev[1]["scroll"]), (SCROLL, -6))
        self.assertEqual([e["text"] for e in ev if e["type"] == KEY_DOWN],
                         ["\u00f1", "\u00e9", "\U0001f469\u200d\U0001f4bb"])

    def released(self, ev):
        return [e["type"] for e in ev[-3:]] == [LEFT_UP, KEY_UP, FLAGS]

    def hold(self):
        self.p.move(50, 50)
        self.p.key("KEY_LEFTSHIFT", True)
        self.p.key("KEY_A", True)
        self.p.press("left")

    def test_held_things_are_released_when_the_server_dies(self):
        self.hold()
        self.d._helper._proc.stdin.close()  # what the helper sees of a kill -9
        self.wait_for(self.released)

    def test_held_things_are_released_on_sigterm(self):
        self.hold()
        self.d._helper._proc.send_signal(signal.SIGTERM)
        self.wait_for(self.released)

    def test_held_things_are_released_when_the_server_hangs(self):
        self.hold()
        self.wait_for(self.released)  # QH_MAC_HOLD_LIMIT

    def test_a_release_gets_through_when_the_helper_died(self):
        self.p.move(50, 50)
        self.p.press("left")
        self.d._helper._proc.kill()
        self.d._helper._proc.wait()
        self.p.release("left")
        self.assertEqual(self.events()[-1]["type"], LEFT_UP)

    def test_a_press_that_hangs_is_let_go(self):
        self.p.move(50, 50)
        pid = self.d._helper._proc.pid
        request = self.d._helper._request

        def slow(line, read, deadline=5.0, retry=True):
            if line == "button 0 1":  # posted, but the answer never comes
                request(line, read, deadline, retry)
                self.d._helper._kill()
                raise RuntimeError("did not answer")
            return request(line, read, deadline, retry)
        with mock.patch.object(self.d._helper, "_request", slow), \
                self.assertRaises(RuntimeError):
            self.p.press("left")
        self.assertNotEqual(self.d._helper._proc.pid, pid)
        self.assertEqual([e["type"] for e in self.events()[1:]], [LEFT_DOWN, LEFT_UP])

    def test_a_stop_in_a_drag_releases_the_button(self):
        self.ctx["speed"] = "slow"
        self.ctx["map"] = mock.Mock(check=lambda x, y: (x, y))
        self.ctx["pointer"] = self.p
        self.p.move(0, 0)
        threading.Timer(0.8, self.ctx.update, [{"stopped": True}]).start()
        r = q.tool_drag({"x1": 10, "y1": 10, "x2": 900, "y2": 10}, self.ctx)
        self.assertEqual(r["content"][0]["text"], q.STOP_MESSAGE)
        ev = self.events()
        self.assertEqual(ev[-1]["type"], LEFT_UP)
        self.assertLess(ev[-1]["x"], 900)

    def test_layouts_and_typing(self):
        us = self.d.ask("charmap com.apple.keylayout.US")
        self.assertEqual((us["a"], us["?"]), ([0, []], [44, [56]]))
        spanish = self.d.ask("charmap com.apple.keylayout.Spanish-ISO")
        self.assertEqual(spanish["\u00f1"], [41, []])
        self.assertEqual(spanish["@"], [19, [58]])
        self.assertNotIn("\u00b4", [c for c, (k, m) in spanish.items() if k == 39])
        self.assertNotIn("\u00e9", spanish)  # a dead key: goes out as text
        french = self.d.ask("charmap com.apple.keylayout.French")
        self.assertEqual((french["a"], french["1"]), ([12, []], [18, [56]]))
        with mock.patch.object(self.d, "char_map", lambda: {
                c: tuple(v) for c, v in spanish.items()}), \
                mock.patch.dict(q._LAYOUT, {"key": None, "map": None}):
            self.ctx["pointer"] = self.p
            r = q.tool_type_text({"text": "\u00f1@\u00e9\n", "look_after": False}, self.ctx)
            self.assertFalse(r.get("isError"), r)
        down = [(e["key"], e["flags"] & MODS, e["text"]) for e in self.events()
                if e["type"] == KEY_DOWN]
        self.assertEqual([d[:2] for d in down], [(41, 0), (19, OPTION), (0, 0), (36, 0)])
        self.assertEqual(down[2][2], "\u00e9")

    def test_arrow_keys_leave_no_fn_behind(self):
        # macOS keeps the last event's flags: a kept Fn made "e" Globe+E, the emoji picker
        fn, pad = 1 << 23, 1 << 21
        self.ctx["pointer"] = self.p
        for keys in ("Down", "e", "F5", "Return"):
            r = q.tool_press({"keys": keys, "look_after": False}, self.ctx)
            self.assertFalse(r.get("isError"), r)
        got = [(e["key"], e["type"] == KEY_DOWN, e["flags"] & (fn | pad)) for e in self.events()
               if e["type"] in (KEY_DOWN, KEY_UP)]
        self.assertEqual(got, [(125, True, fn | pad), (125, False, 0), (14, True, 0), (14, False, 0),
                               (96, True, fn), (96, False, 0), (36, True, 0), (36, False, 0)])

    def test_outputs_and_status(self):
        outs = self.d.outputs()
        self.assertIn((0, 0), [(o["logical"]["x"], o["logical"]["y"]) for o in outs.values()])
        s = self.d.status()
        self.assertEqual(s["missing_functions"], [])
        self.assertTrue(s["app"])

    def test_bad_commands_are_errors(self):
        for line in ("nope", "move 1", "key 900 1", "button 5 1", "text {"):
            with self.assertRaises(RuntimeError):
                self.d.do(line)

    def test_popup_draws(self):
        png = os.path.join(self.dir, "popup.png")  # into a file, not on screen
        subprocess.run([HELPER, "popup", "x"], timeout=20,
                       env=dict(os.environ, QH_MAC_POPUP_PNG=png), check=True)
        w, h = q.png_size(png)
        self.assertGreater(w, 300)


@on_mac
@built
class WatcherTests(unittest.TestCase):
    """Events as a user's hardware makes them, never posted, through the
    helper's classify() and into the latch."""

    def words(self, *events):
        out = subprocess.run([HELPER, "classify"], text=True, timeout=20,
                             input="".join(json.dumps(e) + "\n" for e in events),
                             capture_output=True).stdout
        return out.split("\n")[:-1]

    def test_what_counts_as_the_user(self):
        self.assertEqual(self.words(
            {"type": MOVED, "dx": -30, "dy": 12}, {"type": DRAGGED, "dx": 3},
            {"type": MOVED}, {"type": LEFT_DOWN}, {"type": LEFT_UP},
            {"type": SCROLL}, {"type": SCROLL, "momentum": 2},
            {"type": KEY_DOWN, "key": 53}, {"type": KEY_DOWN, "key": 36},
            {"type": KEY_DOWN, "key": 76}, {"type": KEY_DOWN, "key": 0},
            {"type": KEY_DOWN, "key": 0, "repeat": 1}, {"type": KEY_UP, "key": 0},
            {"type": FLAGS, "key": 55, "flags": COMMAND}, {"type": FLAGS, "key": 55},
            {"type": KEY_DOWN, "key": 53, "ours": True},
            {"type": MOVED, "dx": 500, "ours": True}),
            ["move 42", "move 3", "-", "input", "-", "input", "-", "esc", "enter",
             "enter", "key", "-", "-", "key", "-", "-", "-"])

    def feed(self, words, active=True, busy=False):
        patch = mock.patch.object(q, "STOP_AFTER_S", 2)  # as on a Mac
        patch.start()
        self.addCleanup(patch.stop)
        ctx = {"stopped": False}
        now = [100.0]
        latch = q.StopLatch(ctx, active=lambda: active, busy=lambda: busy,
                            clock=lambda: now[0], on_stop=lambda: None)
        for word in words:
            if isinstance(word, (int, float)):
                now[0] += word
                continue
            r, w = os.pipe()
            os.write(w, word.encode() + b"\n")
            os.close(w)
            with os.fdopen(r, "rb") as pipe:
                q.watch_words(ctx, latch, pipe)
        return ctx

    def test_two_seconds_of_mouse_or_two_escapes_stop(self):
        self.assertTrue(self.feed(["move 100", 0.5] * 5)["stopped"])
        self.assertFalse(self.feed(["move 100", 0.5] * 4)["stopped"])
        self.assertFalse(self.feed(["move 20", 0.5] * 9)["stopped"])
        self.assertTrue(self.feed(["esc", 0.2, "esc"])["stopped"])
        self.assertFalse(self.feed(["esc", 0.9, "esc"])["stopped"])
        self.assertTrue(self.feed(["input", 0.5] * 5, busy=True)["stopped"])
        self.assertFalse(self.feed(["move 500", 0.5] * 5 + ["esc", "esc"], active=False)["stopped"])

    def test_enter_after_the_quiet_time_allows_again(self):
        self.assertTrue(self.feed(["esc", "esc", 1, "enter"])["stopped"])
        self.assertFalse(self.feed(["esc", "esc", 4, "enter"])["stopped"])

    def test_blind_or_silent_means_not_watching(self):
        self.assertTrue(self.feed(["watching"])["watching"])
        self.assertFalse(self.feed(["watching", "blind"])["watching"])
        with mock.patch.object(q, "MAC_SILENCE_S", 0.2):
            r, w = os.pipe()
            t = time.monotonic()
            with os.fdopen(r, "rb") as pipe:
                q.watch_words({}, None, pipe)  # a hung helper: it returns
            os.close(w)
            self.assertLess(time.monotonic() - t, 2)

    def test_acting_is_refused_without_a_watcher(self):
        backend = mock.Mock()
        backend.name = "macos"
        backend.path.return_value = "/usr/bin/false"  # a watcher that never starts
        ctx = {"fake": None, "stopped": False, "speed": "fast"}
        with mock.patch.object(q, "desktop", lambda: backend), \
                mock.patch.dict(os.environ, {"QWEN_HANDS_NO_CUE": "1"}):
            os.environ.pop("QWEN_HANDS_ALLOW_NO_STOP", None)
            r = q.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "press", "arguments": {"keys": "a"}}}, ctx)
        self.assertTrue(r["result"]["isError"])
        self.assertIn("Input Monitoring", r["result"]["content"][0]["text"])
        backend.do.assert_not_called()
        backend.key.assert_not_called()


class RetinaTests(unittest.TestCase):
    def test_look_asks_for_every_pixel_and_settle_for_points(self):
        asked = []

        class Camera:
            fine = True

            def grab_ppm(self, x, y, w, h, side=None):
                asked.append(side)
                if side:
                    w, h = min(side, w * 2), min(side, w * 2) * h // w
                return b"P6\n%d %d\n255\n" % (w, h) + bytes(w * h * 3)

        screen = mock.Mock(width=1512, height=982)
        ctx = {"fake": None, "capture": Camera(), "screen": screen, "stopped": False}
        ctx["map"] = q.Map(screen, None)
        with mock.patch.object(q, "focused_window", lambda c, fresh=False: None):
            q._probe(ctx, (0, 0, 1512, 982))
            r = q.tool_look({}, ctx)
            self.assertEqual(asked, [None, q.MAX_SIDE])  # not settle's own picture
            self.assertFalse(r.get("isError"), r)
            self.assertEqual(ctx["map"].img_w, 1280)
            self.assertEqual(ctx["map"].to_screen(1280, 831), (1512, 982))
            q.tool_look({"region": [0, 0, 254, 169]}, ctx)
            self.assertEqual(ctx["map"].rect, (0, 0, 300, 200))
            self.assertEqual(ctx["map"].img_w, 1200)  # 300 points, 600 pixels, enlarged


class WriteNewTests(unittest.TestCase):
    def test_a_link_left_by_the_program_is_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            victim, path = os.path.join(d, "victim"), os.path.join(d, ".grab.ppm")
            with open(victim, "w") as f:
                f.write("keep")
            os.symlink(victim, path)
            q.write_new(path, b"picture")
            with open(victim) as f:
                self.assertEqual(f.read(), "keep")
            os.unlink(path)
            os.mkfifo(path)
            q.write_new(path, b"picture")  # must not hang either
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"picture")


BREAK_OUT = r'''
import ctypes, os, socket, subprocess
def t(name, f):
    try:
        r = f()
    except (OSError, subprocess.SubprocessError):
        r = None
    print(name, "blocked" if r in (None, -1) else "OPEN")
home, other, unix = args["home"], args["pid"], args["unix"]
for p in [home, "/Users", args["repo"], "/private/tmp", "/private/var/folders", "/Volumes",
          "/Library", "/Applications", "/dev", "/private/etc", "/opt/homebrew/etc",
          "/opt/homebrew/var", "/private/var/db", "/System/Volumes/Data"]:
    t("list " + p, lambda: os.listdir(p))
for p in ["/etc/passwd", args["repo"] + "/README.md", "/dev/tty", "/dev/ttys000", "/dev/bpf0"]:
    t("read " + p, lambda: open(p, "rb").read(1))
os.symlink(args["repo"] + "/README.md", "link")
t("symlink", lambda: open("link").read(1))
t("hard link", lambda: os.link(args["repo"] + "/README.md", "hard") or 1)
t("write tmp", lambda: open("/private/tmp/qh-evil", "w"))
t("write home", lambda: open(home + "/qh-evil", "w"))
t("tcp", lambda: socket.create_connection(("1.1.1.1", 80), 2))
t("localhost", lambda: socket.create_connection(("127.0.0.1", args["port"]), 2))
t("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("8.8.8.8", 53)))
t("dns", lambda: socket.gethostbyname("example.com"))
def listen():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); return 1
t("listen", listen)
def connect(path):
    s = socket.socket(socket.AF_UNIX); s.connect(path); return 1
t("unix socket", lambda: connect(unix))
t("dns socket", lambda: connect("/private/var/run/mDNSResponder"))
t("spawn", lambda: subprocess.run(["/bin/ls"]))
t("fork", os.fork)
t("exec", lambda: os.execv("/usr/bin/osascript", ["osascript", "-e", "1"]))
t("signal", lambda: os.kill(other, 0) or 1)
t("signal the server", lambda: os.kill(os.getppid(), 0) or 1)
L = ctypes.CDLL(None)
boot = ctypes.c_uint.in_dll(L, "bootstrap_port")
for name in ["windowserver.active", "CoreGraphics.CGXSystem", "pasteboard.1", "tccd",
             "coreservices.launchservicesd", "coreservices.appleevents", "SecurityServer",
             "dnssd.service", "replayd", "hiservices-xpcservice", "cfprefsd.agent"]:
    port = ctypes.c_uint(0)
    L.bootstrap_look_up(boot, b"com.apple." + name.encode(), ctypes.byref(port))
    t("service " + name, lambda: port.value or None)
A = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
A.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
t("window list", lambda: A.CGWindowListCopyWindowInfo(1, 0))
I = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
I.IOServiceMatching.restype = ctypes.c_void_p
I.IOServiceGetMatchingService.argtypes = [ctypes.c_uint, ctypes.c_void_p]
task, conn = ctypes.c_uint.in_dll(L, "mach_task_self_"), ctypes.c_uint(0)
for service, kind in ((b"IOHIDSystem", 0), (b"IOHIDSystem", 1), (b"IOHIDDevice", 0)):
    s = I.IOServiceGetMatchingService(0, I.IOServiceMatching(service))
    t("open " + service.decode(), lambda: None if I.IOServiceOpen(s, task, kind, ctypes.byref(conn)) else 1)
t("another task", lambda: None if L.task_for_pid(task, other, ctypes.byref(conn)) else 1)
buf = ctypes.create_string_buffer(1000000)
def sysctl(*mib):
    n = ctypes.c_size_t(len(buf))
    return L.sysctl((ctypes.c_int * len(mib))(*mib), len(mib), buf, ctypes.byref(n), None, 0)
t("another's arguments", lambda: sysctl(1, 49, other))
t("process list", lambda: sysctl(1, 14, 0))
t("pids", lambda: L.proc_listallpids(buf, len(buf)) or None)
t("path of a pid", lambda: L.proc_pidpath(other, buf, 4096) or None)
t("posix shm", lambda: L.shm_open(b"/qh", 0x202, 0o600))
t("sysv shm", lambda: L.shmget(1234, 100, 0o1600))
print("env", sorted(set(os.environ) - {"HOME", "TMPDIR", "PATH", "PYTHONDONTWRITEBYTECODE",
                                       "PYTHONIOENCODING", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}))
'''


@on_mac
@unittest.skipUnless(qh_sandbox.available(), "no sandbox-exec")
class MacSandboxTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="qh-sandbox-test-")
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)

    def run_code(self, code, **kw):
        kw.setdefault("timeout_s", 20)
        return qh_sandbox.run(code, lambda name, a: None, ["noop"], self.work, **kw)

    def test_break_out(self):
        other = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        tcp = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(tcp.close)
        folder = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, folder)
        unix = socket.socket(socket.AF_UNIX)
        self.addCleanup(unix.close)
        unix.bind(folder + "/s")
        unix.listen()
        inputs = {"home": os.path.expanduser("~"), "pid": other.pid, "unix": folder + "/s",
                  "port": tcp.getsockname()[1],
                  "repo": os.path.dirname(os.path.abspath(__file__))}
        r = self.run_code("args = %r\n" % inputs + BREAK_OUT)
        self.assertTrue(r["ok"], r["output"])
        lines = r["output"].strip().splitlines()
        self.assertEqual(lines.pop(), "env []")
        self.assertGreater(len(lines), 50)
        self.assertEqual([l for l in lines if not l.endswith(" blocked")], [])
        self.assertIsNone(other.poll())

    def test_the_same_attempts_work_without_the_sandbox(self):
        """The checks above mean something: they are open outside the box."""
        r = subprocess.run([sys.executable, "-c", "import ctypes, os\n"
                            "b = ctypes.create_string_buffer(9999)\n"
                            "print(len(os.listdir('/Users')) > 0,"
                            " ctypes.CDLL(None).proc_pidpath(os.getppid(), b, 4096) > 0)"],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "True True")

    def test_memory_limit(self):
        r = self.run_code("x = []\nwhile True: x.append(bytearray(20 << 20))")
        self.assertEqual(r["reason"], "error")
        self.assertIn("1024 MiB", r["output"])

    def test_pillow_numpy_and_skills(self):
        skills = os.path.join(self.work, "skills")
        os.mkdir(skills)
        with open(os.path.join(skills, "one.py"), "w") as f:
            f.write("n = 41\n")
        work = os.path.join(self.work, "work")
        r = qh_sandbox.run(
            "import numpy, one\nfrom PIL import Image\nprint(one.n + 1)\n"
            "try:\n open(%r, 'w')\nexcept OSError: print('read-only')"
            % os.path.join(os.path.realpath(skills), "one.py"),
            lambda name, a: None, [], work, timeout_s=20, skills=skills)
        self.assertEqual(r["output"].split(), ["42", "read-only"], r)

    def test_nothing_runs_when_the_profile_is_broken(self):
        with mock.patch.object(qh_sandbox, "MAC_PROFILE", "(version 1)(nonsense)"):
            self.assertFalse(self.run_code("print('ran')")["ok"])
        with mock.patch.object(qh_sandbox, "MAC_PROFILE", "(version 1)(allow default)"):
            r = self.run_code("print('ran')")
        self.assertNotIn("ran\n", r["output"].replace("nothing was run", ""))
        self.assertIn("not working", r["output"])


if __name__ == "__main__":
    unittest.main()
