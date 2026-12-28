"""Tests for qh_desktop: backend detection and parsing, no real desktop."""

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import qh_desktop as qd


class Runner:
    """Answers commands from a table; records what ran."""

    def __init__(self, table):
        self.table = table
        self.ran = []

    def __call__(self, argv, text=True, input=None):
        self.ran.append(argv)
        for prefix, out in self.table.items():
            if tuple(argv[:len(prefix)]) == prefix:
                if isinstance(out, Exception):
                    raise out
                return out
        raise RuntimeError("unexpected command %r" % argv)


class DetectTests(unittest.TestCase):
    def test_picks_from_the_session(self):
        cases = [
            ({"NIRI_SOCKET": "/x"}, "niri"),
            ({"SWAYSOCK": "/x", "WAYLAND_DISPLAY": "w"}, "sway"),
            ({"HYPRLAND_INSTANCE_SIGNATURE": "a"}, "hyprland"),
            ({"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}, "x11"),
            ({"WAYLAND_DISPLAY": "w", "XDG_CURRENT_DESKTOP": "KDE"}, "kde"),
            ({"WAYLAND_DISPLAY": "w", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}, "gnome"),
            ({"WAYLAND_DISPLAY": "w"}, "generic"),
            ({"NIRI_SOCKET": "/x", "QWEN_HANDS_DESKTOP": "sway"}, "sway"),
        ]
        for env, want in cases:
            self.assertEqual(qd.detect(env), want, env)


SWAY_TREE = {
    "type": "root", "nodes": [{"type": "output", "name": "HEADLESS-1", "nodes": [
        {"type": "workspace", "num": 1, "nodes": [
            {"type": "con", "id": 5, "pid": 100, "name": "Mines",
             "app_id": "org.gnome.Mines", "focused": True,
             "rect": {"x": 0, "y": 0, "width": 640, "height": 800},
             "window_rect": {"x": 2, "y": 2, "width": 636, "height": 796},
             "nodes": []},
            {"type": "con", "id": 6, "pid": 101, "name": "xterm",
             "app_id": None, "window_properties": {"class": "XTerm"},
             "focused": False,
             "rect": {"x": 640, "y": 0, "width": 640, "height": 800},
             "window_rect": {"x": 0, "y": 0, "width": 640, "height": 800},
             "nodes": []}],
         "floating_nodes": [
            {"type": "floating_con", "id": 7, "pid": 102, "name": "Dialog",
             "app_id": "dlg", "focused": False,
             "rect": {"x": 300, "y": 200, "width": 200, "height": 100},
             "window_rect": {"x": 0, "y": 0, "width": 200, "height": 100},
             "nodes": []}]}]}]}


class SwayTests(unittest.TestCase):
    def setUp(self):
        self.r = Runner({
            ("swaymsg", "-t", "get_tree"): json.dumps(SWAY_TREE),
            ("swaymsg", "-t", "get_outputs"): json.dumps([
                {"name": "HEADLESS-1", "active": True,
                 "rect": {"x": 0, "y": 0, "width": 1280, "height": 800}}]),
            ("swaymsg", "-t", "get_inputs"): json.dumps([
                {"type": "keyboard", "xkb_layout_names": ["Spanish", "English (US)"],
                 "xkb_active_layout_index": 1}]),
            ("swaymsg", "[con_id=6]", "focus"): "",
        })
        self.d = qd.Sway(self.r)

    def test_windows_with_screen_positions(self):
        ws = {w["id"]: w for w in self.d.windows()}
        self.assertEqual(sorted(ws), [5, 6, 7])
        self.assertEqual(ws[5]["screen_pos"], [2, 2])
        self.assertEqual(ws[5]["layout"]["window_size"], [636, 796])
        self.assertEqual(ws[6]["app_id"], "XTerm")
        self.assertTrue(ws[7]["is_floating"])
        self.assertEqual(self.d.focused_window()["id"], 5)

    def test_outputs_layouts_focus(self):
        self.assertEqual(self.d.outputs()["HEADLESS-1"]["logical"]["width"], 1280)
        self.assertEqual(self.d.keyboard_layouts(),
                         {"names": ["Spanish", "English (US)"], "current_idx": 1})
        self.d.focus(6)
        self.assertIn(["swaymsg", "[con_id=6]", "focus"], self.r.ran)


class HyprlandTests(unittest.TestCase):
    def test_clients_monitors_focus(self):
        r = Runner({
            ("hyprctl", "-j", "clients"): json.dumps([
                {"address": "0x55aa", "mapped": True, "hidden": False,
                 "at": [10, 20], "size": [800, 600], "title": "Mines",
                 "class": "org.gnome.Mines", "pid": 7, "floating": False,
                 "workspace": {"id": 1}, "focusHistoryID": 0},
                {"address": "0x66bb", "mapped": True, "hidden": False,
                 "at": [820, 20], "size": [800, 600], "title": "term",
                 "class": "kitty", "pid": 8, "floating": True,
                 "workspace": {"id": 1}, "focusHistoryID": 1}]),
            ("hyprctl", "-j", "monitors"): json.dumps([
                {"name": "DP-1", "x": 0, "y": 0, "width": 3840, "height": 2160,
                 "scale": 2.0, "transform": 0}]),
            ("hyprctl", "dispatch"): "ok",
        })
        d = qd.Hyprland(r)
        ws = d.windows()
        self.assertEqual(ws[0]["id"], 0x55aa)
        self.assertEqual(ws[0]["screen_pos"], [10, 20])
        self.assertEqual(d.focused_window()["title"], "Mines")
        self.assertEqual(d.outputs()["DP-1"]["logical"]["width"], 1920)
        d.focus(0x66bb)
        self.assertIn(["hyprctl", "dispatch", "focuswindow", "address:0x66bb"], r.ran)


class X11Tests(unittest.TestCase):
    def test_windows_from_xdotool(self):
        r = Runner({
            ("xdotool", "getactivewindow"): "42\n",
            ("xdotool", "search"): "42\n43\n",
            ("xdotool", "getwindowgeometry", "--shell", "42"):
                "WINDOW=42\nX=10\nY=30\nWIDTH=500\nHEIGHT=400\nSCREEN=0\n",
            ("xdotool", "getwindowgeometry", "--shell", "43"):
                "WINDOW=43\nX=0\nY=0\nWIDTH=1\nHEIGHT=1\nSCREEN=0\n",
            ("xdotool", "getwindowname", "42"): "Mines\n",
            ("xdotool", "getwindowpid", "42"): "99\n",
            ("xdotool", "getdisplaygeometry"): "1920 1080\n",
        })
        d = qd.X11(r)
        ws = d.windows()
        self.assertEqual([w["id"] for w in ws], [42])  # 1x1 helper windows skipped
        self.assertTrue(ws[0]["is_focused"])
        self.assertEqual(ws[0]["screen_pos"], [10, 30])
        self.assertEqual(d.outputs()["screen"]["logical"]["width"], 1920)

    def test_typing_commands(self):
        d = qd.X11(Runner({}))
        if shutil.which("xdotool"):
            self.assertEqual(d.key_command(["ctrl"], "l"), ["xdotool", "key", "ctrl+l"])
        else:
            self.assertIsNone(d.key_command(["ctrl"], "l"))


class TranslateTests(unittest.TestCase):
    def test_wtype_argv_becomes_backend_command(self):
        import qwen_hands as q

        class D:
            name = "x11"
            def type_command(self, text):
                return ["xdotool", "type", "--", text]
            def key_command(self, mods, key):
                return ["xdotool", "key", "+".join(mods + [key])]
        self.assertEqual(q.translate_wtype(D(), ["wtype", "-d", "5", "--", "hi"]),
                         ["xdotool", "type", "--", "hi"])
        self.assertEqual(q.translate_wtype(D(), ["wtype", "-M", "ctrl", "-M", "logo",
                                                 "-k", "t", "-m", "logo", "-m", "ctrl"]),
                         ["xdotool", "key", "ctrl+super+t"])

    def test_a_typed_text_is_in_no_command_line(self):
        """Every user of the computer can read those."""
        import qwen_hands as q

        class D:
            def type_command(self, text):
                return ["xdotool", "type", "--", text]

        folder = self.enterContext(tempfile.TemporaryDirectory())
        out = os.path.join(folder, "out")
        for tool in ("wtype", "xdotool"):  # writes down what it is told
            with open(os.path.join(folder, tool), "w") as f:
                f.write('#!/bin/sh\necho "$0 $@" | sed "s|.*/||" > \'%s\'\n'
                        'case "$*" in *" -") cat >> \'%s\';; esac\n'
                        % (out, out))
            os.chmod(os.path.join(folder, tool), 0o755)
        env = {"PATH": folder + ":" + os.environ["PATH"]}
        for name, told in (("niri", "wtype -d 3 -"),
                           ("x11", "xdotool type --file -")):
            D.name = name
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(q, "desktop", return_value=D()):
                q.real_wtype(["wtype", "-d", "3", "--", "-é — $x"])
            with open(out, encoding="utf-8") as f:
                self.assertEqual(f.read(), told + "\n-é — $x")
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(q, "desktop", return_value=D()):
            D.name = "niri"
            q.real_wtype(["wtype", "-M", "ctrl", "-k", "s", "-m", "ctrl"])
        with open(out) as f:
            self.assertEqual(f.read(), "wtype -M ctrl -k s -m ctrl\n")

    def test_niri_queries_answered_by_backend(self):
        import qwen_hands as q
        d = qd.Sway(Runner({
            ("swaymsg", "-t", "get_tree"): json.dumps(SWAY_TREE),
            ("swaymsg", "[con_id=5]", "focus"): ""}))
        wins = json.loads(q.desktop_msg(d, ["msg", "-j", "windows"]))
        self.assertEqual(len(wins), 3)
        self.assertEqual(json.loads(q.desktop_msg(d, ["msg", "-j", "focused-window"]))["id"], 5)
        q.desktop_msg(d, ["msg", "action", "focus-window", "--id", "5"])
        with self.assertRaises(RuntimeError):
            q.desktop_msg(d, ["msg", "action", "screenshot-window"])


@unittest.skipUnless(shutil.which("sway") and shutil.which("grim")
                     and os.environ.get("QWEN_HANDS_LIVE_SWAY"),
                     "set QWEN_HANDS_LIVE_SWAY=1 to test against a headless sway")
class LiveSwayTests(unittest.TestCase):
    """Starts a private headless sway (never the user's desktop)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        conf = os.path.join(self.tmp, "sway.conf")
        with open(conf, "w") as f:
            f.write("output HEADLESS-1 resolution 1280x800\n")
        env = dict(os.environ, WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1",
                   WLR_RENDERER="pixman", XDG_RUNTIME_DIR=self.tmp)
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("SWAYSOCK", None)
        self.proc = subprocess.Popen(["sway", "-c", conf], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop)
        for _ in range(50):
            socks = [p for p in os.listdir(self.tmp) if p.startswith("sway-ipc")]
            disp = [p for p in os.listdir(self.tmp) if p.startswith("wayland-") and not p.endswith(".lock")]
            if socks and disp:
                break
            time.sleep(0.1)
        self.env = {"SWAYSOCK": os.path.join(self.tmp, socks[0]),
                    "WAYLAND_DISPLAY": disp[0], "XDG_RUNTIME_DIR": self.tmp}

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def runner(self, argv, text=True, input=None):
        p = subprocess.run(argv, capture_output=True, text=text, timeout=10,
                           env=dict(os.environ, **self.env))
        if p.returncode:
            raise RuntimeError(p.stderr)
        return p.stdout

    def test_outputs_windows_capture(self):
        d = qd.Sway(self.runner)
        self.assertEqual(d.outputs()["HEADLESS-1"]["logical"]["width"], 1280)
        self.assertEqual(d.windows(), [])
        raw = d.capture(0, 0, 64, 32)
        self.assertTrue(raw.startswith(b"P6"))
        self.assertIn(b"64 32", raw[:20])


if __name__ == "__main__":
    unittest.main()
