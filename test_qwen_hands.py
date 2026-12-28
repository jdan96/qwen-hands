#!/usr/bin/env python3
"""Tests for qwen_hands.py piece 1: protocol, coordinates, look, windows,
fake mode. Runs the server as a subprocess in QWEN_HANDS_FAKE mode.

Pointer, keyboard and stop tests come in later pieces.
"""

import base64
import io
import json
import os
import selectors
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(HERE, "qwen_hands.py")

sys.path.insert(0, HERE)
if sys.platform == "darwin":  # these are Linux tests: never the real Mac
    os.environ.setdefault("QWEN_HANDS_DESKTOP", "generic")
import qwen_hands  # noqa: E402  (for the fixture PNG helper)
from PIL import Image  # noqa: E402  (for the fullscreen timing proxy)

FAKE_OUTPUT = {"fake-output": {"logical": {"x": 0, "y": 0,
                                           "width": 1920, "height": 1080}}}
FAKE_WINDOWS = [
    {"id": 11, "app_id": "org.example.Terminal", "title": "Terminal",
     "is_focused": True},
    {"id": 12, "app_id": "firefox", "title": "Mozilla Firefox",
     "is_focused": False},
]


class Server:
    """Starts qwen_hands.py as a subprocess in fake mode."""

    def __init__(self, test, image_size=(1280, 720), speed=None,
                 elements=None):
        self.test = test
        self.tmp = test.enterContext(tempfile.TemporaryDirectory())
        self.log_path = os.path.join(self.tmp, "actions.jsonl")
        self.image_path = os.path.join(self.tmp, "picture.png")
        # a private HOME so the speed file never touches the real ~/.config
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.speed_path = os.path.join(self.home, ".config",
                                       "qwen-hands", "speed")
        with open(self.image_path, "wb") as f:
            f.write(qwen_hands.png_bytes_from_size(*image_size))

        env = dict(os.environ)
        env["QWEN_HANDS_FAKE"] = self.log_path
        env["QWEN_HANDS_FAKE_IMAGE"] = self.image_path
        env.pop("QWEN_HANDS_FAKE_IMAGE_", None)
        env["HOME"] = self.home
        env.pop("QWEN_HANDS_SPEED", None)
        if speed is not None:
            env["QWEN_HANDS_SPEED"] = speed
        # elements fixture: a list of element dicts, or None for none at all
        env.pop("QWEN_HANDS_FAKE_ELEMENTS", None)
        if elements is not None:
            self.elements_path = os.path.join(self.tmp, "elements.json")
            with open(self.elements_path, "w", encoding="utf-8") as f:
                json.dump(elements, f)
            env["QWEN_HANDS_FAKE_ELEMENTS"] = self.elements_path
        self.proc = subprocess.Popen(
            [sys.executable, SERVER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env)
        self._sel = selectors.DefaultSelector()
        self._sel.register(self.proc.stdout, selectors.EVENT_READ)
        self._next_id = 0

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self._sel.close()

    def send(self, obj):
        self.proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def send_raw(self, line):
        self.proc.stdin.write(line.encode("utf-8"))
        self.proc.stdin.flush()

    def recv(self, timeout=10):
        events = self._sel.select(timeout)
        if not events:
            self.test.fail("server did not answer within %ss" % timeout)
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read().decode("utf-8", "replace")
            self.test.fail("server closed stdout (exit %s):\n%s"
                           % (self.proc.returncode, err))
        return json.loads(line.decode("utf-8"))

    def request(self, method, params=None):
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.recv()

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)

    def call_tool(self, name, arguments=None):
        resp = self.request("tools/call",
                            {"name": name, "arguments": arguments or {}})
        self.test.assertIn("result", resp, "no result: %r" % resp)
        return resp["result"]

    def actions(self):
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def clear_actions(self):
        open(self.log_path, "w").close()


class HandshakeTests(unittest.TestCase):
    def setUp(self):
        self.s = Server(self)
        self.addCleanup(self.s.close)

    def test_initialize_echoes_protocol_version(self):
        resp = self.s.request("initialize",
                              {"protocolVersion": "2025-06-18"})
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("serverInfo", resp["result"])
        self.assertIn("tools", resp["result"]["capabilities"])

    def test_initialized_notification_gets_no_reply(self):
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})
        self.s.notify("notifications/initialized")
        resp = self.s.request("ping")
        self.assertEqual(resp["result"], {})

    def test_unknown_method_is_error_32601(self):
        resp = self.s.request("bogus/method", {"x": 1})
        self.assertEqual(resp["error"]["code"], -32601)

    def test_unknown_notification_is_ignored(self):
        self.s.notify("some/unknown/notification")
        resp = self.s.request("ping")
        self.assertEqual(resp["result"], {})

    def test_tool_list_has_piece1_tools(self):
        resp = self.s.request("tools/list")
        names = [t["name"] for t in resp["result"]["tools"]
                 if t["name"] != "ask"]  # not everywhere: test_talk.py
        self.assertEqual(names, ["look", "windows", "focus", "open_app",
                                 "move", "click", "elements", "drag",
                                 "scroll", "replay", "set_speed", "type_text",
                                 "press", "run_actions", "do", "go",
                                 "run_code"])
        for tool in resp["result"]["tools"]:
            self.assertIn("inputSchema", tool)

    def test_broken_json_gets_parse_error(self):
        self.s.send_raw("{not json at all}\n")
        resp = self.s.recv()
        self.assertEqual(resp["error"]["code"], -32700)
        # server still works afterwards
        self.assertEqual(self.s.request("ping")["result"], {})

    def test_non_object_json_gets_invalid_request(self):
        self.s.send_raw("[1, 2, 3]\n")
        resp = self.s.recv()
        self.assertEqual(resp["error"]["code"], -32600)

    def test_unknown_tool_is_error_result_not_protocol_error(self):
        result = self.s.call_tool("no_such_tool")
        self.assertTrue(result["isError"])
        self.assertIn("unknown tool", result["content"][0]["text"])

    def test_broken_arguments_are_error_result(self):
        resp = self.s.request("tools/call",
                              {"name": "focus", "arguments": "nope"})
        self.assertIn("result", resp)
        self.assertTrue(resp["result"]["isError"])


class LookTests(unittest.TestCase):
    def setUp(self):
        self.s = Server(self)  # fixture picture: 1280x720
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})

    def look(self, region=None):
        args = {} if region is None else {"region": region}
        result = self.s.call_tool("look", args)
        self.assertFalse(result.get("isError"),
                         "look failed: %r" % result)
        blocks = result["content"]
        image = [b for b in blocks if b["type"] == "image"]
        text = [b for b in blocks if b["type"] == "text"]
        self.assertEqual(len(image), 1)
        self.assertEqual(len(text), 1)
        self.assertEqual(image[0]["mimeType"], "image/jpeg")
        base64.b64decode(image[0]["data"], validate=True)  # must be valid
        return text[0]["text"]

    def test_first_look_covers_whole_screen(self):
        text = self.look()
        actions = self.s.actions()
        grims = [a for a in actions if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        # whole screen 1920x1080 from niri outputs
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (0, 0, 1920, 1080))
        self.assertTrue(text.startswith("1280x720 px"), text)
        self.assertIn("focused window", text)
        self.assertIn("Terminal", text)

    def test_zoom_region_converts_coordinates(self):
        self.look()  # picture 1280x720 <-> screen 1920x1080
        self.s.clear_actions()
        self.look([0, 0, 640, 360])  # half width, half height
        grims = [a for a in self.s.actions() if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        # 640/1280 * 1920 = 960 ; 360/720 * 1080 = 540
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (0, 0, 960, 540))

    def test_zoom_inside_zoom(self):
        self.look()
        self.look([0, 0, 640, 360])   # screen rect (0,0,960,540), picture 960x540
        self.s.clear_actions()
        self.look([0, 0, 480, 270])   # top-left quarter of that picture
        grims = [a for a in self.s.actions() if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (0, 0, 480, 270))

    def test_zoom_region_offset_converts(self):
        self.look()
        self.s.clear_actions()
        # offset region in picture pixels -> offset in screen pixels
        self.look([320, 180, 960, 540])
        grims = [a for a in self.s.actions() if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        # 320/1280*1920=480 ; 180/720*1080=270 ; 640/1280*1920=960 ; 540
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (480, 270, 960, 540))

    def test_zoom_offset_inside_zoom(self):
        # a region touching the picture edge, then zooming inside that
        # zoom: every step is measured from the LAST picture's screen box
        self.look()  # screen 1920x1080, picture 1280x720
        self.s.clear_actions()
        self.look([640, 360, 1280, 720])  # bottom-right quarter
        grims = [a for a in self.s.actions() if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        # 640/1280*1920=960 ; 360/720*1080=540 ; size 960x540
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (960, 540, 960, 540))
        self.s.clear_actions()
        self.look([0, 0, 480, 270])  # top-left quarter of the 960x540 picture
        grims = [a for a in self.s.actions() if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        # from the last picture's box (960,540,960,540), picture 960x540
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (960, 540, 480, 270))

    def test_tiny_zoom_is_enlarged_at_most_2x(self):
        self.look()
        result = self.s.call_tool("look", {"region": [0, 0, 2, 2]})
        self.assertNotIn("isError", result)
        text = [c["text"] for c in result["content"] if c["type"] == "text"][0]
        # 2 picture px = 3 screen px; enlarged at most 2x -> at most 6x6
        w, h = map(int, text.split(" px")[0].split("x"))
        self.assertLessEqual(max(w, h), 6)

    def test_out_of_region_is_rejected_and_names_size(self):
        self.look()
        result = self.s.call_tool("look", {"region": [0, 0, 2000, 100]})
        self.assertTrue(result.get("isError"))
        msg = result["content"][0]["text"]
        self.assertIn("1280x720", msg)  # names the picture size

    def test_bad_region_shape_is_rejected(self):
        self.look()
        result = self.s.call_tool("look", {"region": [1, 2, 3]})
        self.assertTrue(result.get("isError"))
        result = self.s.call_tool("look", {"region": [5, 5, 1, 1]})
        self.assertTrue(result.get("isError"))

    def test_picture_is_capped_at_max_side(self):
        # fixture is exactly 1280x720 -> longest side == MAX_SIDE, unchanged
        result = self.s.call_tool("look")
        self.assertFalse(result.get("isError"), result)
        image = [b for b in result["content"] if b["type"] == "image"][0]
        self.assertEqual(
            qwen_hands.png_size_of(base64.b64decode(image["data"])),
            (1280, 720))
        scales = [a for a in self.s.actions() if a["kind"] == "ffmpeg-scale"]
        self.assertEqual(scales, [])

    def test_small_picture_is_enlarged_at_most_2x(self):
        # zoom on 480x270 screen px: below MAX_SIDE / MAX_ENLARGE, so it is
        # enlarged by exactly the factor 2 -> 960x540, never beyond that
        s = Server(self)
        self.addCleanup(s.close)
        s.call_tool("look")
        result = s.call_tool("look", {"region": [0, 0, 320, 180]})
        self.assertFalse(result.get("isError"), result)
        image = [b for b in result["content"] if b["type"] == "image"][0]
        self.assertEqual(
            qwen_hands.png_size_of(base64.b64decode(image["data"])),
            (960, 540))
        text = [b for b in result["content"] if b["type"] == "text"][0]["text"]
        self.assertTrue(text.startswith("960x540 px"), text)
        # scaling happens in-process with Pillow; no external scaling tool
        scales = [a for a in s.actions() if a["kind"] == "ffmpeg-scale"]
        self.assertEqual(scales, [])


class FastModeTests(unittest.TestCase):
    """Fast mode: `look(small=True)` caps the picture at SMALL_SIDE (640)
    for quick checks while keeping the picture -> screen mapping correct,
    and `click` with many points runs in one call with no look between
    the points."""

    def setUp(self):
        self.s = Server(self)  # fixture picture: 1280x720
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})

    def look(self, args):
        result = self.s.call_tool("look", args)
        self.assertFalse(result.get("isError"), "look failed: %r" % result)
        blocks = result["content"]
        image = [b for b in blocks if b["type"] == "image"]
        text = [b for b in blocks if b["type"] == "text"]
        self.assertEqual(len(image), 1)
        self.assertEqual(len(text), 1)
        self.assertEqual(image[0]["mimeType"], "image/jpeg")
        return image[0], text[0]["text"]

    def grims(self):
        return [a for a in self.s.actions() if a["kind"] == "grim"]

    def pointers(self):
        return [(a["x"], a["y"]) for a in self.s.actions()
                if a["kind"] == "pointer"]

    def buttons(self):
        return [(a["button"], a["down"]) for a in self.s.actions()
                if a["kind"] == "button"]

    def test_small_look_is_capped_at_640(self):
        # whole screen 1920x1080 capped at 640 -> exactly 640x360
        image, text = self.look({"small": True})
        self.assertEqual(
            qwen_hands.png_size_of(base64.b64decode(image["data"])),
            (640, 360))
        self.assertTrue(text.startswith("640x360 px"), text)

    def test_default_look_is_unchanged(self):
        image, text = self.look({})
        self.assertEqual(
            qwen_hands.png_size_of(base64.b64decode(image["data"])),
            (1280, 720))
        self.assertTrue(text.startswith("1280x720 px"), text)

    def test_small_false_is_the_default(self):
        image, text = self.look({"small": False})
        self.assertEqual(
            qwen_hands.png_size_of(base64.b64decode(image["data"])),
            (1280, 720))
        self.assertTrue(text.startswith("1280x720 px"), text)

    def test_small_must_be_boolean(self):
        for bad in ("yes", 1, 0, None):
            result = self.s.call_tool("look", {"small": bad})
            self.assertTrue(result.get("isError"),
                            "small=%r should be rejected" % (bad,))
            self.assertIn("small", result["content"][0]["text"])

    def test_click_through_small_look_lands_on_screen_point(self):
        self.look({"small": True})  # picture 640x360 <-> screen 1920x1080
        self.s.clear_actions()
        # every picture pixel is 3 screen pixels: (320,180) -> (960,540)
        result = self.s.call_tool("click", {"points": [[320, 180]],
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.pointers()[-1], (960, 540))
        self.assertEqual(self.buttons(), [("left", True), ("left", False)])

    def test_click_outside_small_picture_is_rejected(self):
        self.look({"small": True})
        result = self.s.call_tool("click", {"points": [[640, 360]],
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("640x360", result["content"][0]["text"])
        self.assertEqual(self.buttons(), [])

    def test_fractional_edge_click_small_look_stays_on_screen(self):
        # rounding the fractional corner (639.9, 359.9) of the 640x360
        # picture used to land one pixel past the screen, at (1920, 1080)
        self.look({"small": True})
        self.s.clear_actions()
        result = self.s.call_tool("click", {"points": [[639.9, 359.9]],
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.pointers(), [(1919, 1079)])

    def test_fractional_edge_click_default_look_stays_on_screen(self):
        # same overflow on the default 1280x720 picture: (1279.9, 719.9)
        # used to map to (1920, 1080), one pixel past the screen
        self.look({})
        self.s.clear_actions()
        result = self.s.call_tool("click", {"points": [[1279.9, 719.9]],
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.pointers(), [(1919, 1079)])

    def test_fractional_edge_click_region_look_stays_in_crop(self):
        # region [100,100,600,400] + small: a 640x384 picture at screen
        # rect (150,150)+750x450; the fractional corner (639.9, 383.9)
        # used to round to (900, 600), one pixel past the crop
        self.look({"region": [100, 100, 600, 400], "small": True})
        self.s.clear_actions()
        result = self.s.call_tool("click", {"points": [[639.9, 383.9]],
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.pointers(), [(899, 599)])

    def test_many_points_one_call_without_look_between(self):
        self.look({})  # picture 1280x720 <-> screen 1920x1080
        self.s.clear_actions()
        points = [[100, 100], [200, 200], [300, 300], [400, 400],
                  [500, 500]]
        result = self.s.call_tool("click", {"points": points,
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("5 point(s)", result["content"][0]["text"])
        # no look between the points: zero grims at all
        self.assertEqual(self.grims(), [])
        # all 5 points clicked in order (picture -> screen is x1.5)
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False)] * 5)
        targets = [(150, 150), (300, 300), (450, 450), (600, 600),
                   (750, 750)]
        # glide generates many intermediate moves, but every glide ends
        # exactly on its target, so each target shows up in the pointer
        # list, in order, and the very last move lands on the final target
        pointers = self.pointers()
        self.assertEqual(pointers[-1], targets[-1])
        i = 0
        for t in targets:
            while i < len(pointers) and pointers[i] != t:
                i += 1
            self.assertLess(i, len(pointers), "target %r never reached" % (t,))
            i += 1

    def test_many_points_with_look_after_looks_exactly_once(self):
        self.look({})
        self.s.clear_actions()
        points = [[100, 100], [200, 200], [300, 300], [400, 400],
                  [500, 500]]
        result = self.s.call_tool("click", {"points": points,
                                            "look_after": True})
        self.assertFalse(result.get("isError"), result)
        # exactly one extra grim for the look_after look
        grims = self.grims()
        self.assertEqual(len(grims), 1)
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (0, 0, 1920, 1080))
        # ...and it came after all the clicks
        kinds = [a["kind"] for a in self.s.actions()]
        last_button = max(i for i, k in enumerate(kinds) if k == "button")
        self.assertGreater(kinds.index("grim"), last_button)
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False)] * 5)


class ScreenOutputTests(unittest.TestCase):
    """`niri msg -j outputs` is an object keyed by output name, e.g.
    {"DP-5": {"logical": {"x":0, "y":0, "width":2560, "height":1440}}};
    the fake data has that exact shape and the output at logical (0,0)
    is the reference."""

    def make_fake(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        return qwen_hands.Fake(os.path.join(tmp, "actions.jsonl"))

    def test_fake_fixture_has_real_dict_shape(self):
        fake = self.make_fake()
        self.assertIsInstance(fake.outputs, dict)
        self.assertNotIn("name", list(fake.outputs.values())[0])
        logical = list(fake.outputs.values())[0]["logical"]
        self.assertEqual((logical["x"], logical["y"],
                          logical["width"], logical["height"]),
                         (0, 0, 1920, 1080))

    def test_parses_real_shape_and_picks_origin_output(self):
        fake = self.make_fake()
        fake.outputs = {"DP-5": {"logical": {"x": 0, "y": 0,
                                             "width": 2560, "height": 1440}},
                        "HDMI-A-1": {"logical": {"x": 2560, "y": 0,
                                                 "width": 1920,
                                                 "height": 1080}}}
        screen = qwen_hands.Screen(fake)
        screen.ensure()
        self.assertEqual((screen.width, screen.height), (2560, 1440))

    def test_falls_back_to_current_mode_when_logical_has_no_size(self):
        fake = self.make_fake()
        fake.outputs = {"DP-5": {"current_mode": {"width": 1920,
                                                  "height": 1080}}}
        screen = qwen_hands.Screen(fake)
        screen.ensure()
        self.assertEqual((screen.width, screen.height), (1920, 1080))


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.s = Server(self)
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})

    def test_windows_lists_id_app_title_focused(self):
        result = self.s.call_tool("windows")
        self.assertFalse(result.get("isError"), result)
        items = json.loads(result["content"][0]["text"])
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0], {"id": 11,
                                    "app": "org.example.Terminal",
                                    "title": "Terminal", "focused": True})
        self.assertEqual(items[1]["focused"], False)

    def test_focus_runs_niri_action(self):
        self.s.clear_actions()
        # look_after=False: this test is about the niri action only,
        # not about the follow-up picture (KeyboardTests covers that)
        result = self.s.call_tool("focus", {"id": 12,
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        actions = self.s.actions()
        self.assertEqual(actions[-1]["kind"], "niri")
        self.assertEqual(actions[-1]["args"],
                         ["msg", "action", "focus-window", "--id", "12"])

    def test_focus_bad_id_is_error_result(self):
        result = self.s.call_tool("focus", {"id": "abc"})
        self.assertTrue(result.get("isError"))
        self.assertIn("windows()", result["content"][0]["text"])

    def test_open_app_spawns_through_niri(self):
        self.s.clear_actions()
        result = self.s.call_tool("open_app", {"command": "firefox",
                                               "look_after": False})
        self.assertFalse(result.get("isError"), result)
        spawns = [a for a in self.s.actions() if a["kind"] == "spawn"]
        self.assertEqual(len(spawns), 1)
        self.assertEqual(spawns[0]["argv"], ["firefox"])

    def test_open_app_splits_command_like_a_shell(self):
        self.s.clear_actions()
        result = self.s.call_tool("open_app",
                                  {"command": "sh -c 'sleep 1'",
                                   "look_after": False})
        self.assertFalse(result.get("isError"), result)
        spawns = [a for a in self.s.actions() if a["kind"] == "spawn"]
        self.assertEqual(spawns[0]["argv"], ["sh", "-c", "sleep 1"])

    def test_open_app_empty_is_error(self):
        result = self.s.call_tool("open_app", {"command": "   "})
        self.assertTrue(result.get("isError"))

    def test_stdout_is_only_protocol(self):
        # every line the server writes to stdout is valid JSON-RPC;
        # logging goes to stderr (checked by the harness itself).
        result = self.s.call_tool("windows")
        self.assertFalse(result.get("isError"), result)
        resp = self.s.request("ping")
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(resp["result"], {})


class ResponsivenessTests(unittest.TestCase):
    """Times from SPEC.md "Speed and Responsiveness" for piece 1.

    Fake mode does not capture a real screen, so the whole-screen look
    budget is measured on the Pillow pipeline alone (scale + PNG encode
    of a synthetic 2560x1440 picture); the grim capture time itself can
    only be verified on a real desktop.
    """

    def test_initialize_within_300ms_of_spawn(self):
        t0 = time.perf_counter()
        s = Server(self)
        self.addCleanup(s.close)
        resp = s.request("initialize", {"protocolVersion": "2025-06-18"})
        elapsed = time.perf_counter() - t0
        self.assertIn("result", resp)
        self.assertLessEqual(elapsed, 0.300,
                             "initialize took %.3fs, budget is 300ms"
                             % elapsed)

    def test_tools_answer_within_50ms(self):
        s = Server(self)
        self.addCleanup(s.close)
        s.request("initialize", {"protocolVersion": "2025-06-18"})
        calls = [("windows", {}),
                 ("focus", {"id": 12, "look_after": False}),
                 ("open_app", {"command": "firefox",
                               "look_after": False})]
        for name, args in calls:
            t0 = time.perf_counter()
            result = s.call_tool(name, args)
            elapsed = time.perf_counter() - t0
            self.assertFalse(result.get("isError"), result)
            self.assertLessEqual(elapsed, 0.050,
                                 "%s took %.3fs, budget is 50ms"
                                 % (name, elapsed))

    def test_pillow_pipeline_fast_on_fullscreen(self):
        # proxy for the real-mode look budget: scaling + encoding a
        # whole 2560x1440 screenshot with Pillow must leave room for
        # grim and the protocol inside the 300ms total. grim PPM is
        # RGB, so the fixture is too (the 1-bit helper PNG cannot be
        # reduced by Pillow).
        buf = io.BytesIO()
        Image.new("RGB", (2560, 1440), (30, 60, 90)).save(buf, format="PNG")
        raw = buf.getvalue()
        t0 = time.perf_counter()
        png, out_w, out_h = qwen_hands.scale_image(raw)
        elapsed = time.perf_counter() - t0
        self.assertEqual((out_w, out_h), (1280, 720))
        self.assertEqual(qwen_hands.png_size_of(png), (1280, 720))
        self.assertLessEqual(elapsed, 0.200,
                             "scale_image took %.3fs" % elapsed)


class PointerTests(unittest.TestCase):
    """move and click: screen-pixel mapping, gliding, button events.
    Everything runs in fake mode: no evdev device is ever created and
    every move/press/release lands in the action log instead."""

    def setUp(self):
        self.s = Server(self)  # fixture picture: 1280x720
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})
        # establish the coordinate map: picture 1280x720 <-> screen 1920x1080
        result = self.s.call_tool("look")
        self.assertFalse(result.get("isError"), result)
        self.s.clear_actions()

    def pointers(self):
        return [(a["x"], a["y"]) for a in self.s.actions()
                if a["kind"] == "pointer"]

    def buttons(self):
        return [(a["button"], a["down"]) for a in self.s.actions()
                if a["kind"] == "button"]

    def test_move_maps_picture_to_screen_coords_and_records(self):
        result = self.s.call_tool("move", {"x": 640, "y": 360})
        self.assertFalse(result.get("isError"), result)
        # 640/1280*1920 = 960 ; 360/720*1080 = 540
        self.assertEqual(result["content"][0]["text"],
                         "pointer at screen (960, 540)")
        self.assertEqual(self.pointers(), [(960, 540)])
        self.assertEqual(self.buttons(), [])

    def test_out_of_picture_move_is_rejected(self):
        result = self.s.call_tool("move", {"x": 1280, "y": 360})
        self.assertTrue(result.get("isError"))
        self.assertIn("1280x720", result["content"][0]["text"])
        self.assertEqual(self.pointers(), [])

    def test_move_glides_to_the_target_at_current_speed(self):
        # first move: no known start position -> straight there
        result = self.s.call_tool("move", {"x": 640, "y": 360})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.pointers(), [(960, 540)])
        self.s.clear_actions()
        # second move: the tool description promises "a quick glide
        # there, per the current speed" (default fast: 60 ms glide in
        # ~8 ms steps), landing exactly on the mapped target
        result = self.s.call_tool("move", {"x": 100, "y": 100})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "pointer at screen (150, 150)")
        moves = self.pointers()
        self.assertGreater(len(moves), 1,
                           "move should glide, not jump, per its speed")
        self.assertEqual(moves[-1], (150, 150))
        # intermediate steps stay on the straight path towards the target
        self.assertTrue(all(150 <= x <= 960 and 150 <= y <= 540
                            for x, y in moves[1:-1]), moves)
        self.assertEqual(self.buttons(), [])

    def test_multi_point_click_glides_and_clicks_each_point(self):
        result = self.s.call_tool("click",
                                  {"points": [[640, 360], [100, 100]],
                                   "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "clicked 1 time(s) at 2 point(s) "
                         "with the left button.")
        moves = self.pointers()
        # first point: no known start position -> one straight move
        self.assertEqual(moves[0], (960, 540))
        # second point: glides in ~8 ms steps, landing exactly on the
        # mapped target (100/1280*1920 = 150, 100/720*1080 = 150)
        self.assertGreaterEqual(len(moves), 3,
                                "second point should glide, not jump")
        self.assertEqual(moves[-1], (150, 150))
        # intermediate steps move monotonically towards the target
        xs = [p[0] for p in moves[1:]]
        self.assertEqual(all(a >= b for a, b in zip(xs, xs[1:])), True)
        self.assertTrue(all(150 <= v <= 960 for v in xs))
        # exactly one press/release pair per point
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False)] * 2)

    def test_double_click_presses_and_releases_twice(self):
        result = self.s.call_tool("click",
                                  {"points": [[640, 360]], "count": 2,
                                   "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("clicked 2 time(s)", result["content"][0]["text"])
        # one move, then two press/release pairs at the same position
        self.assertEqual(self.pointers(), [(960, 540)])
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False),
                          ("left", True), ("left", False)])

    def test_right_click_records_right_button(self):
        result = self.s.call_tool("click",
                                  {"points": [[640, 360]],
                                   "button": "right",
                                   "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("right button", result["content"][0]["text"])
        self.assertEqual(self.buttons(), [("right", True), ("right", False)])
        self.assertEqual(self.pointers(), [(960, 540)])

    def test_click_maps_through_zoomed_region(self):
        result = self.s.call_tool("look", {"region": [0, 0, 640, 360]})
        self.assertFalse(result.get("isError"), result)
        text = [b for b in result["content"] if b["type"] == "text"][0]["text"]
        # 640/1280*1920 = 960 ; 360/720*1080 = 540 -> picture 960x540
        self.assertTrue(text.startswith("960x540 px"), text)
        self.s.clear_actions()
        # picture 960x540 <-> screen rect (0,0,960,540): points map 1:1
        result = self.s.call_tool("move", {"x": 240, "y": 90})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "pointer at screen (240, 90)")
        # a point outside the zoomed picture is rejected, naming its size
        result = self.s.call_tool("click", {"points": [[1000, 500]],
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("960x540", result["content"][0]["text"])

    def test_look_after_returns_picture_and_preserves_region(self):
        result = self.s.call_tool("click", {"points": [[640, 360]],
                                            "look_after": True})
        self.assertFalse(result.get("isError"), result)
        blocks = result["content"]
        images = [b for b in blocks if b["type"] == "image"]
        texts = [b for b in blocks if b["type"] == "text"]
        self.assertEqual(len(images), 1)
        self.assertEqual(len(texts), 1)
        png = base64.b64decode(images[0]["data"], validate=True)
        self.assertEqual(qwen_hands.png_size_of(png), (1280, 720))
        # the follow-up look covers the same region as before the click
        self.assertTrue(texts[0]["text"].startswith("1280x720 px"),
                        texts[0]["text"])
        grims = [a for a in self.s.actions() if a["kind"] == "grim"]
        self.assertEqual(len(grims), 1)
        self.assertEqual((grims[0]["x"], grims[0]["y"],
                          grims[0]["w"], grims[0]["h"]), (0, 0, 1920, 1080))

    def test_bad_point_means_nothing_is_clicked(self):
        # all points are mapped before any move: one bad point aborts
        result = self.s.call_tool("click",
                                  {"points": [[640, 360], [2000, 100]],
                                   "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("1280x720", result["content"][0]["text"])
        self.assertEqual(self.pointers(), [])
        self.assertEqual(self.buttons(), [])


class DragScrollTests(unittest.TestCase):
    """drag and scroll: event order, coordinate mapping, wheel sign.
    Everything runs in fake mode: no evdev device is ever created and
    every pointer/button/wheel event lands in the action log instead."""

    def setUp(self):
        self.s = Server(self)  # fixture picture: 1280x720
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})
        # establish the coordinate map: picture 1280x720 <-> screen 1920x1080
        result = self.s.call_tool("look")
        self.assertFalse(result.get("isError"), result)
        self.s.clear_actions()

    def pointers(self):
        return [(a["x"], a["y"]) for a in self.s.actions()
                if a["kind"] == "pointer"]

    def buttons(self):
        return [(a["button"], a["down"]) for a in self.s.actions()
                if a["kind"] == "button"]

    def wheels(self):
        return [a["notches"] for a in self.s.actions()
                if a["kind"] == "wheel"]

    def events(self):
        """(kind, ...) of every pointer/button/wheel action, in order."""
        out = []
        for a in self.s.actions():
            if a["kind"] == "pointer":
                out.append(("pointer", a["x"], a["y"]))
            elif a["kind"] == "button":
                out.append(("button", a["button"], a["down"]))
            elif a["kind"] == "wheel":
                out.append(("wheel", a["notches"]))
        return out

    def test_drag_moves_presses_glides_and_releases_in_order(self):
        result = self.s.call_tool("drag", {"x1": 640, "y1": 360,
                                           "x2": 100, "y2": 100,
                                           "look_after": False})
        self.assertFalse(result.get("isError"), result)
        # 640/1280*1920 = 960 ; 360/720*1080 = 540 ; 100 -> 150
        self.assertEqual(result["content"][0]["text"],
                         "dragged from screen (960, 540) to (150, 150) "
                         "with the left button.")
        events = self.events()
        kinds = [e[0] for e in events]
        # glide to the start point (no known start -> one straight move),
        # then press, then glide to the end point, then release
        self.assertEqual(events[0], ("pointer", 960, 540))
        self.assertEqual(kinds[1], "button")
        self.assertEqual(events[1], ("button", "left", True))
        self.assertEqual(kinds[-1], "button")
        self.assertEqual(events[-1], ("button", "left", False))
        # the glide between press and release lands exactly on the target
        mid = [e for e in events[2:-1] if e[0] == "pointer"]
        self.assertGreaterEqual(len(mid), 2,
                                "drag should glide, not jump, per its speed")
        self.assertEqual(mid[-1], ("pointer", 150, 150))
        # intermediate steps move monotonically towards the target
        xs = [e[1] for e in mid]
        self.assertEqual(all(a >= b for a, b in zip(xs, xs[1:])), True)
        self.assertEqual(self.wheels(), [])

    def test_drag_glides_in_at_least_ten_steps(self):
        # SPEC: drag "glides like a move at the current speed, at least
        # 10 steps" -- even the fastest speed (60 ms) must glide in at
        # least 10 steps, not jump
        result = self.s.call_tool("drag", {"x1": 640, "y1": 360,
                                           "x2": 100, "y2": 100,
                                           "look_after": False})
        self.assertFalse(result.get("isError"), result)
        events = self.events()
        press = events.index(("button", "left", True))
        release = events.index(("button", "left", False))
        # pointer events between the press and the release: the glide
        mid = [e for e in events[press + 1:release] if e[0] == "pointer"]
        self.assertGreaterEqual(
            len(mid), 10,
            "drag glide should have at least 10 steps per SPEC, got %d"
            % len(mid))
        self.assertEqual(mid[-1], ("pointer", 150, 150))

    def test_drag_with_right_button(self):
        result = self.s.call_tool("drag", {"x1": 640, "y1": 360,
                                           "x2": 100, "y2": 100,
                                           "button": "right",
                                           "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("right button", result["content"][0]["text"])
        self.assertEqual(self.buttons(), [("right", True), ("right", False)])

    def test_drag_with_bad_end_point_presses_nothing(self):
        # both points are mapped before any press: a bad end point
        # aborts the drag before the button goes down
        result = self.s.call_tool("drag", {"x1": 640, "y1": 360,
                                           "x2": 2000, "y2": 100,
                                           "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("1280x720", result["content"][0]["text"])
        self.assertEqual(self.events(), [])

    def test_drag_rejects_bad_arguments(self):
        # missing coordinates
        result = self.s.call_tool("drag", {"x1": 1, "y1": 1, "x2": 2,
                                           "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("y2", result["content"][0]["text"])
        # unknown button
        result = self.s.call_tool("drag", {"x1": 1, "y1": 1, "x2": 2,
                                           "y2": 2, "button": "up",
                                           "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("button", result["content"][0]["text"])
        self.assertEqual(self.events(), [])

    def test_drag_maps_through_zoomed_region(self):
        result = self.s.call_tool("look", {"region": [0, 0, 640, 360]})
        self.assertFalse(result.get("isError"), result)
        self.s.clear_actions()
        # picture 960x540 <-> screen rect (0,0,960,540): points map 1:1
        result = self.s.call_tool("drag", {"x1": 100, "y1": 90,
                                           "x2": 240, "y2": 180,
                                           "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "dragged from screen (100, 90) to (240, 180) "
                         "with the left button.")
        self.assertEqual(self.buttons(), [("left", True), ("left", False)])
        self.assertEqual(self.pointers()[0], (100, 90))
        self.assertEqual(self.pointers()[-1], (240, 180))

    def test_drag_look_after_returns_picture(self):
        result = self.s.call_tool("drag", {"x1": 640, "y1": 360,
                                           "x2": 100, "y2": 100})
        self.assertFalse(result.get("isError"), result)
        blocks = result["content"]
        images = [b for b in blocks if b["type"] == "image"]
        texts = [b for b in blocks if b["type"] == "text"]
        self.assertEqual(len(images), 1)
        self.assertEqual(len(texts), 1)
        png = base64.b64decode(images[0]["data"], validate=True)
        self.assertEqual(qwen_hands.png_size_of(png), (1280, 720))
        self.assertTrue(texts[0]["text"].startswith("1280x720 px"),
                        texts[0]["text"])

    def test_scroll_positive_amount_moves_then_wheels_down(self):
        result = self.s.call_tool("scroll", {"x": 640, "y": 360,
                                             "amount": 3,
                                             "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "scrolled 3 notch(es) down at screen (960, 540).")
        # the tool moves the pointer there, then wheels: SPEC says a
        # positive amount scrolls down, but Pointer.wheel counts
        # positive notches as up, so the recorded notches are negated
        self.assertEqual(self.events(), [("pointer", 960, 540),
                                         ("wheel", -3)])
        self.assertEqual(self.buttons(), [])

    def test_scroll_negative_amount_wheels_up(self):
        result = self.s.call_tool("scroll", {"x": 0, "y": 0, "amount": -2,
                                             "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("2 notch(es) up", result["content"][0]["text"])
        self.assertEqual(self.wheels(), [2])

    def test_scroll_rejects_bad_arguments(self):
        # non-integer amount
        result = self.s.call_tool("scroll", {"x": 640, "y": 360,
                                             "amount": 1.5,
                                             "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("integer", result["content"][0]["text"])
        # missing amount
        result = self.s.call_tool("scroll", {"x": 640, "y": 360,
                                             "look_after": False})
        self.assertTrue(result.get("isError"))
        # point outside the picture
        result = self.s.call_tool("scroll", {"x": 2000, "y": 360,
                                             "amount": 1,
                                             "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("1280x720", result["content"][0]["text"])
        # nothing was moved or wheeled
        self.assertEqual(self.events(), [])


class DragReleaseTests(unittest.TestCase):
    """The button is released even when something fails mid-drag.

    Through the server every argument and point is checked before the
    press, so a mid-drag failure cannot be triggered in fake mode:
    these unit tests call tool_drag directly with a pointer whose
    second glide explodes, and check the finally block releases.
    """

    def run_drag_with_exploding_pointer(self, release_ok=True):
        calls = []

        class ExplodingPointer:
            def glide(self, x, y, duration):
                calls.append(("glide", x, y))
                if sum(1 for c in calls if c[0] == "glide") == 2:
                    raise RuntimeError("boom")

            def press(self, name):
                calls.append(("press", name))

            def release(self, name):
                calls.append(("release", name))
                if not release_ok:
                    raise OSError("release failed too")

        class FixedMap:
            def check(self, x, y):
                return x, y

        ctx = {"map": FixedMap(), "pointer": ExplodingPointer(),
               "speed": "instant"}
        return calls, ctx

    def test_release_happens_even_when_glide_fails_mid_drag(self):
        calls, ctx = self.run_drag_with_exploding_pointer()
        with self.assertRaises(RuntimeError):
            qwen_hands.tool_drag({"x1": 0, "y1": 0, "x2": 10, "y2": 10,
                                  "look_after": False}, ctx)
        # glide to start, press, glide to end (explodes), release anyway
        self.assertEqual(calls, [("glide", 0, 0), ("press", "left"),
                                 ("glide", 10, 10), ("release", "left")])

    def test_failing_release_does_not_mask_the_original_error(self):
        calls, ctx = self.run_drag_with_exploding_pointer(release_ok=False)
        with self.assertRaises(RuntimeError):
            qwen_hands.tool_drag({"x1": 0, "y1": 0, "x2": 10, "y2": 10,
                                  "look_after": False}, ctx)
        self.assertIn(("release", "left"), calls)


class SpeedTests(unittest.TestCase):
    """Delays follow the speed word: env QWEN_HANDS_SPEED > speed file.

    The speed lives in a temp HOME (the Server harness points HOME at a
    throwaway dir), so no test ever reads or writes the real ~/.config.
    """

    def setUp(self):
        self.s = Server(self)
        self.addCleanup(self.s.close)

    def warmup(self):
        # the first glide of a session has no known start position, so it
        # moves straight there and records no glide delay; one warm-up
        # move makes every later glide a real, recorded one
        self.s.call_tool("move", {"x": 500, "y": 500})
        self.s.clear_actions()

    def delays(self, s=None):
        s = s or self.s
        return [(e["key"], e["ms"]) for e in s.actions()
                if e["kind"] == "delay"]

    def expected_for(self, speed):
        """Delay events of: warm-up, then click 2 points x2, look_after.

        The first glide of a session records nothing; a speed with a zero
        glide delay (instant) records none either, so the glide entries
        only appear for speeds whose glide_ms is not 0.
        """
        idx = qwen_hands.SPEEDS.index(speed)
        glide = qwen_hands.SPEED_TABLE["glide_ms"][idx]
        gap = qwen_hands.SPEED_TABLE["click_gap_ms"][idx]
        settle = qwen_hands.SPEED_TABLE["settle_ms"][idx]
        if glide:
            return [("glide_ms", glide), ("click_gap_ms", gap),
                    ("click_gap_ms", gap), ("glide_ms", glide),
                    ("click_gap_ms", gap), ("settle_ms", settle)]
        return [("click_gap_ms", gap), ("click_gap_ms", gap),
                ("click_gap_ms", gap), ("settle_ms", settle)]

    def measured_click(self, s=None):
        s = s or self.s
        result = s.call_tool("click",
                             {"points": [[400, 300], [700, 400]],
                              "count": 2, "look_after": True})
        self.assertFalse(result.get("isError"), result)
        return self.delays(s)

    def write_speed_file(self, word):
        os.makedirs(os.path.dirname(self.s.speed_path), exist_ok=True)
        with open(self.s.speed_path, "w", encoding="utf-8") as f:
            f.write(word + "\n")

    def speed_file_word(self):
        if not os.path.exists(self.s.speed_path):
            return None
        with open(self.s.speed_path, encoding="utf-8") as f:
            return f.read().strip()

    def test_every_speed_records_its_table_values(self):
        for speed in qwen_hands.SPEEDS:
            with self.subTest(speed=speed):
                s = Server(self, speed=speed)  # env override, no file
                try:
                    s.call_tool("move", {"x": 500, "y": 500})  # warm up
                    s.clear_actions()
                    result = s.call_tool(
                        "click", {"points": [[400, 300], [700, 400]],
                                  "count": 2, "look_after": True})
                    self.assertFalse(result.get("isError"), result)
                    got = [(e["key"], e["ms"]) for e in s.actions()
                           if e["kind"] == "delay"]
                    self.assertEqual(got, self.expected_for(speed))
                finally:
                    s.close()

    def test_set_speed_with_bad_word_is_error_and_file_untouched(self):
        result = self.s.call_tool("set_speed", {"speed": "turbo"})
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        for word in qwen_hands.SPEEDS:
            self.assertIn(word, text)
        # nothing was written: the file does not exist at all
        self.assertFalse(os.path.exists(self.s.speed_path))

    def test_set_speed_valid_writes_file_and_takes_effect(self):
        self.warmup()
        self.assertEqual(self.measured_click(), self.expected_for("fast"))
        # default speed is fast; switching to slow works without restart
        result = self.s.call_tool("set_speed", {"speed": "slow"})
        self.assertNotIn("isError", result)
        self.assertEqual(result["content"][0]["text"], "speed: slow")
        self.assertEqual(self.speed_file_word(), "slow")
        self.warmup()
        self.assertEqual(self.measured_click(), self.expected_for("slow"))

    def test_env_beats_the_speed_file(self):
        # env says slow; a file saying instant must never be consulted
        s = Server(self, speed="slow")
        self.addCleanup(s.close)
        self.write_speed_file("instant")
        s.call_tool("move", {"x": 500, "y": 500})  # warm up
        s.clear_actions()
        result = s.call_tool("click", {"points": [[400, 300]],
                                       "count": 1, "look_after": True})
        self.assertFalse(result.get("isError"), result)
        slow = qwen_hands.SPEEDS.index("slow")
        self.assertEqual(
            self.delays(s),
            [("glide_ms", qwen_hands.SPEED_TABLE["glide_ms"][slow]),
             ("settle_ms", qwen_hands.SPEED_TABLE["settle_ms"][slow])])

    def test_file_change_is_picked_up_without_restart(self):
        self.warmup()  # no file yet: default speed
        self.assertEqual(self.measured_click(), self.expected_for("fast"))
        # change the file on disk between two tool calls
        self.write_speed_file("slow")
        os.utime(self.s.speed_path, (0, 1234567890))  # distinct mtime
        self.warmup()
        self.assertEqual(self.measured_click(), self.expected_for("slow"))

    def test_invalid_word_in_file_falls_back_to_default(self):
        self.write_speed_file("turbo")
        self.warmup()  # logged to stderr, default speed used
        self.assertEqual(self.measured_click(), self.expected_for("fast"))

    def test_read_speed_word_returns_none_on_garbage_bytes(self):
        # invalid UTF-8 in the speed file must count as unreadable, not
        # raise: the file is read with a strict utf-8 decoder
        path = os.path.join(self.s.home, "garbage-speed")
        with open(path, "wb") as f:
            f.write(b"\xff\xfe\x00bad\x80")
        self.assertIsNone(qwen_hands.read_speed_word(path))

    def test_garbage_bytes_in_file_do_not_break_the_server(self):
        # garbage bytes appearing mid-session must behave like an
        # unreadable file: tools keep working at the default speed, the
        # server stays alive, and a valid word afterwards still wins
        self.warmup()  # no file yet: default speed
        os.makedirs(os.path.dirname(self.s.speed_path), exist_ok=True)
        with open(self.s.speed_path, "wb") as f:
            f.write(b"\xff\xfe\x00bad\x80")
        self.warmup()  # file re-read through refresh_speed
        self.assertEqual(self.measured_click(), self.expected_for("fast"))
        resp = self.s.request("ping")
        self.assertIn("result", resp, resp)
        self.write_speed_file("slow")
        os.utime(self.s.speed_path, (0, 1234567890))  # distinct mtime
        self.warmup()
        self.assertEqual(self.measured_click(), self.expected_for("slow"))

    def test_set_speed_does_not_defeat_the_env_override(self):
        # QWEN_HANDS_SPEED always wins (SPEC and the tool description):
        # set_speed saves the word to the file, but the running session
        # keeps the env speed for every later tool call
        s = Server(self, speed="fast")
        self.addCleanup(s.close)
        s.call_tool("move", {"x": 500, "y": 500})  # warm up
        s.clear_actions()
        result = s.call_tool("set_speed", {"speed": "slow"})
        self.assertNotIn("isError", result)
        # the word is saved to the file ...
        with open(s.speed_path, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "slow")
        s.call_tool("move", {"x": 500, "y": 500})  # warm up again
        s.clear_actions()
        # ... but the delays stay the env speed, not the saved one
        self.assertEqual(self.measured_click(s), self.expected_for("fast"))

    def test_invalid_word_in_env_falls_back_to_default(self):
        s = Server(self, speed="turbo")
        self.addCleanup(s.close)
        s.call_tool("move", {"x": 500, "y": 500})  # warm up
        s.clear_actions()
        result = s.call_tool("click", {"points": [[400, 300]],
                                       "count": 1, "look_after": True})
        self.assertFalse(result.get("isError"), result)
        default = qwen_hands.SPEEDS.index(qwen_hands.DEFAULT_SPEED)
        self.assertEqual(
            self.delays(s),
            [("glide_ms", qwen_hands.SPEED_TABLE["glide_ms"][default]),
             ("settle_ms", qwen_hands.SPEED_TABLE["settle_ms"][default])])


class KeyboardTests(unittest.TestCase):
    """type_text and press: the wtype argv shapes, the speed-driven -d
    gap and the look_after picture. Everything runs in fake mode: no
    wtype process is ever started and every argv lands in the log."""

    def setUp(self):
        self.s = Server(self)
        self.addCleanup(self.s.close)

    def wtyes(self, s=None):
        """The argv lists of every fake wtype run, in order."""
        s = s or self.s
        return [a["argv"] for a in s.actions() if a["kind"] == "wtype"]

    def grims(self, s=None):
        s = s or self.s
        return [a for a in s.actions() if a["kind"] == "grim"]

    def test_type_text_uses_the_speed_delay(self):
        # the default speed is "fast": a 3 ms gap between characters
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "hello",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [["wtype", "-d", "3", "--",
                                         "hello"]])
        self.assertEqual(result["content"][0]["text"],
                         "typed 5 character(s).")

    def test_type_text_delay_follows_every_speed(self):
        expected = {"instant": "0", "fast": "3", "normal": "15",
                    "slow": "50"}
        for speed, delay in expected.items():
            with self.subTest(speed=speed):
                s = Server(self, speed=speed)
                try:
                    result = s.call_tool("type_text", {"text": "hi",
                                                       "look_after": False})
                    self.assertFalse(result.get("isError"), result)
                    flag = ["-d", delay] if delay != "0" else []  # wtype rejects -d 0
                    self.assertEqual(self.wtyes(s),
                                     [["wtype"] + flag + ["--", "hi"]])
                finally:
                    s.close()

    def test_type_text_text_starting_with_a_dash_is_safe(self):
        # the text goes after "--", so "-d 999" inside it can never be
        # read as an option of wtype itself
        text = "-d 999 -- not-a-flag"
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": text,
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [["wtype", "-d", "3", "--", text]])

    def test_type_text_accents_and_emoji_pass_through_unchanged(self):
        text = "áéíóúñ — 你好 🖐️"
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": text,
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [["wtype", "-d", "3", "--", text]])

    def test_type_text_splits_newlines_and_presses_return(self):
        # wtype gets "\n" wrong, so the tool types the chunks and
        # presses Return between them instead
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "one\ntwo\nthree",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [
            ["wtype", "-d", "3", "--", "one"],
            ["wtype", "-k", "Return"],
            ["wtype", "-d", "3", "--", "two"],
            ["wtype", "-k", "Return"],
            ["wtype", "-d", "3", "--", "three"]])

    def test_type_text_trailing_newline_presses_return(self):
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "one\n",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [
            ["wtype", "-d", "3", "--", "one"],
            ["wtype", "-k", "Return"]])

    def test_type_text_empty_is_error_and_types_nothing(self):
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "",
                                                "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertEqual(self.wtyes(), [])

    def test_type_text_missing_or_non_string_text_is_error(self):
        self.s.clear_actions()
        for args in ({}, {"text": 5}, {"text": None}):
            args = dict(args, look_after=False)
            result = self.s.call_tool("type_text", args)
            self.assertTrue(result.get("isError"), args)
        self.assertEqual(self.wtyes(), [])

    def test_press_holds_modifiers_around_the_key(self):
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "ctrl+s",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-M", "ctrl", "-k", "s",
                           "-m", "ctrl"]])
        self.assertEqual(result["content"][0]["text"], "pressed ctrl+s.")

    def test_press_bare_key_has_no_delay(self):
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "Return",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        argv = self.wtyes()[0]
        self.assertEqual(argv, ["wtype", "-k", "Return"])
        self.assertNotIn("-d", argv)

    def test_press_stacks_and_unstacks_modifiers(self):
        # modifiers are held in order and released in reverse order
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "ctrl+shift+s",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-M", "ctrl", "-M", "shift",
                           "-k", "s", "-m", "shift", "-m", "ctrl"]])

    def test_press_unknown_modifier_lists_the_known_ones(self):
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "cmd+1",
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        text = result["content"][0]["text"]
        self.assertIn("cmd", text)
        for mod in qwen_hands.KNOWN_MODIFIERS:
            self.assertIn(mod, text)
        self.assertEqual(self.wtyes(), [])

    def test_press_empty_or_bad_keys_are_errors(self):
        self.s.clear_actions()
        for args in ({"keys": ""}, {"keys": "ctrl+"}, {"keys": 5},
                     {"keys": None}):
            args = dict(args, look_after=False)
            result = self.s.call_tool("press", args)
            self.assertTrue(result.get("isError"), args)
        self.assertEqual(self.wtyes(), [])

    def test_type_text_look_after_returns_picture(self):
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "hi"})
        self.assertFalse(result.get("isError"), result)
        blocks = result["content"]
        images = [b for b in blocks if b["type"] == "image"]
        texts = [b for b in blocks if b["type"] == "text"]
        self.assertEqual(len(images), 1)
        self.assertEqual(len(texts), 1)
        png = base64.b64decode(images[0]["data"], validate=True)
        self.assertEqual(qwen_hands.png_size_of(png), (1280, 720))
        self.assertTrue(texts[0]["text"].startswith("1280x720 px"),
                        texts[0]["text"])
        self.assertEqual(len(self.wtyes()), 1)
        self.assertEqual(len(self.grims()), 1)

    def test_press_look_after_false_returns_only_text(self):
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "ctrl+l",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual([b["type"] for b in result["content"]], ["text"])
        self.assertEqual(self.grims(), [])

    def test_bad_look_after_value_is_an_error(self):
        for name, args in (("type_text", {"text": "hi"}),
                           ("press", {"keys": "ctrl+l"})):
            result = self.s.call_tool(name, dict(args, look_after="yes"))
            self.assertTrue(result.get("isError"), name)
        self.assertEqual(self.wtyes(), [])

    def test_focus_accepts_look_after(self):
        self.s.clear_actions()
        result = self.s.call_tool("focus", {"id": 12, "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"], "focused window 12")
        self.assertEqual(self.grims(), [])
        # the default (true) ends with the same picture as look()
        result = self.s.call_tool("focus", {"id": 12})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("image", [b["type"] for b in result["content"]])
        self.assertEqual(len(self.grims()), 1)  # only the second call

    def test_focus_bad_look_after_is_an_error(self):
        self.s.clear_actions()
        result = self.s.call_tool("focus", {"id": 12,
                                            "look_after": "yes"})
        self.assertTrue(result.get("isError"))
        self.assertEqual([a for a in self.s.actions()
                          if a["kind"] == "niri"], [])

    def test_open_app_accepts_look_after(self):
        self.s.clear_actions()
        result = self.s.call_tool("open_app", {"command": "firefox",
                                               "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.grims(), [])
        result = self.s.call_tool("open_app", {"command": "firefox"})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("image", [b["type"] for b in result["content"]])
        self.assertEqual(len(self.grims()), 1)

    def test_open_app_bad_look_after_is_an_error(self):
        self.s.clear_actions()
        result = self.s.call_tool("open_app", {"command": "firefox",
                                               "look_after": 1})
        self.assertTrue(result.get("isError"))
        spawns = [a for a in self.s.actions() if a["kind"] == "spawn"]
        self.assertEqual(spawns, [])

    # -- edge cases: newlines, odd strings, odd combos, look_after -------

    def test_type_text_only_newlines_presses_one_return_each(self):
        # a text of nothing but newlines must press Return once per
        # newline and never start a wtype chunk
        for text in ("\n", "\n\n\n"):
            with self.subTest(text=text):
                self.s.clear_actions()
                result = self.s.call_tool("type_text", {"text": text,
                                                        "look_after": False})
                self.assertFalse(result.get("isError"), result)
                self.assertEqual(self.wtyes(),
                                 [["wtype", "-k", "Return"]] * len(text))
                self.assertEqual(result["content"][0]["text"],
                                 "typed %d character(s)." % len(text))

    def test_type_text_leading_newline_presses_return_first(self):
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "\nhi",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [
            ["wtype", "-k", "Return"],
            ["wtype", "-d", "3", "--", "hi"],
        ])

    def test_type_text_consecutive_newlines_press_return_for_each(self):
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "a\n\nb",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [
            ["wtype", "-d", "3", "--", "a"],
            ["wtype", "-k", "Return"],
            ["wtype", "-k", "Return"],
            ["wtype", "-d", "3", "--", "b"],
        ])

    def test_type_text_whitespace_only_is_typed_as_is(self):
        # spaces are not newlines and not empty: they must be typed
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "   ",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-d", "3", "--", "   "]])
        self.assertEqual(result["content"][0]["text"],
                         "typed 3 character(s).")

    def test_type_text_starting_with_double_dash_is_safe(self):
        text = "--x"
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": text,
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [["wtype", "-d", "3", "--", text]])

    def test_type_text_very_long_text_goes_in_short_pieces(self):
        # short wtype calls, so a stop lands between them
        text = "x" * 5000
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": text,
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        calls = self.wtyes()
        self.assertTrue(all(c[:4] == ["wtype", "-d", "3", "--"] for c in calls))
        self.assertEqual("".join(c[4] for c in calls), text)
        self.assertTrue(all(len(c[4]) <= 20 for c in calls))
        self.assertEqual(result["content"][0]["text"],
                         "typed 5000 character(s).")

    def test_type_text_newlines_look_after_false_never_grims(self):
        self.s.clear_actions()
        result = self.s.call_tool("type_text", {"text": "a\nb",
                                                "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertNotIn("image", [b["type"] for b in result["content"]])
        self.assertEqual(self.grims(), [])
        self.assertEqual(result["content"][0]["text"],
                         "typed 3 character(s).")

    def test_press_uppercase_modifier_is_accepted(self):
        # modifiers are case-insensitive; the key goes as written
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "CTRL+s",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-M", "ctrl", "-k", "s",
                           "-m", "ctrl"]])
        self.assertEqual(result["content"][0]["text"], "pressed CTRL+s.")

    def test_press_modifier_only_presses_the_modifier_key(self):
        # "ctrl" with no key after "+" is just the key "ctrl"
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "ctrl",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(), [["wtype", "-k", "ctrl"]])

    def test_press_plus_only_is_an_error(self):
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "+",
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertEqual(self.wtyes(), [])

    def test_press_leading_plus_is_an_error(self):
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "+ctrl",
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertEqual(self.wtyes(), [])

    def test_press_duplicate_modifiers_still_press_the_key(self):
        # holding the same modifier twice is harmless: wtype presses
        # it twice and releases it twice
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "ctrl+ctrl+s",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-M", "ctrl", "-M", "ctrl", "-k", "s",
                           "-m", "ctrl", "-m", "ctrl"]])

    def test_press_spaces_around_plus_is_an_error(self):
        # "ctrl + s" has a space inside the modifier token: reject it
        # with a clear error instead of pressing something wrong
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "ctrl + s",
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("unknown modifier", result["content"][0]["text"])
        self.assertEqual(self.wtyes(), [])

    def test_press_mixed_case_key_passes_through(self):
        # the modifier is lowercased, the key name goes to wtype as
        # written ("F4" is a valid keysym)
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "Alt+F4",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-M", "alt", "-k", "F4",
                           "-m", "alt"]])

    def test_press_plus_key_via_plus_keysym(self):
        # the literal "+" key cannot be written (it is the separator),
        # but the "plus" keysym can, with shift where the layout wants
        self.s.clear_actions()
        result = self.s.call_tool("press", {"keys": "shift+plus",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(self.wtyes(),
                         [["wtype", "-M", "shift", "-k", "plus",
                           "-m", "shift"]])

    def test_focus_id_must_be_an_integer(self):
        for bad in (12.5, True, "12", None):
            with self.subTest(id=bad):
                self.s.clear_actions()
                result = self.s.call_tool("focus", {"id": bad,
                                                    "look_after": False})
                self.assertTrue(result.get("isError"))
                self.assertEqual([a for a in self.s.actions()
                                  if a["kind"] == "niri"], [])


class ElementTests(unittest.TestCase):
    """elements() listing and click(element=...): the fixture JSON stands
    in for the AT-SPI tree, so these tests never touch real AT-SPI."""

    FIXTURE = [
        {"role": "push button", "name": "OK",
         "x": 100, "y": 200, "width": 50, "height": 30},
        {"role": "entry", "name": "Search",
         "x": 300, "y": 40, "width": 200, "height": 24},
        {"role": "menu item", "name": "New window",
         "x": 10, "y": 10, "width": 120, "height": 22},
    ]

    def setUp(self):
        self.s = Server(self, elements=self.FIXTURE)
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})

    def pointers(self, s=None):
        return [(a["x"], a["y"]) for a in (s or self.s).actions()
                if a["kind"] == "pointer"]

    def buttons(self, s=None):
        return [(a["button"], a["down"]) for a in (s or self.s).actions()
                if a["kind"] == "button"]

    def test_elements_lists_the_fixture(self):
        result = self.s.call_tool("elements")
        self.assertFalse(result.get("isError"), result)
        lines = result["content"][0]["text"].splitlines()
        self.assertEqual(lines[0], "3 elements:")
        self.assertEqual(lines[1], '1. push button "OK" at 100,200 50x30')
        self.assertEqual(lines[2], '2. entry "Search" at 300,40 200x24')
        self.assertEqual(lines[3],
                         '3. menu item "New window" at 10,10 120x22')
        self.assertEqual(len(lines), 4)

    def test_elements_accepts_a_window_string_but_still_lists(self):
        # window is optional and only the focused window is inspected
        # for now: a string must not error, the listing stays the same
        result = self.s.call_tool("elements", {"window": "Terminal"})
        self.assertFalse(result.get("isError"), result)
        self.assertTrue(result["content"][0]["text"].startswith("3 elements:"))

    def test_elements_empty_fixture_says_so(self):
        s = Server(self, elements=[])
        self.addCleanup(s.close)
        result = s.call_tool("elements")
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "0 elements; the focused window "
                         "shows nothing clickable.")

    def test_elements_without_a_fixture_is_an_error(self):
        s = Server(self)  # no QWEN_HANDS_FAKE_ELEMENTS at all
        self.addCleanup(s.close)
        result = s.call_tool("elements")
        self.assertTrue(result.get("isError"))
        self.assertIn("QWEN_HANDS_FAKE_ELEMENTS", result["content"][0]["text"])

    def test_elements_bad_window_is_an_error(self):
        for bad in (1, True, ["x"], {"a": 1}, 1.5):
            with self.subTest(window=bad):
                result = self.s.call_tool("elements", {"window": bad})
                self.assertTrue(result.get("isError"))
                self.assertIn("window must be a string",
                              result["content"][0]["text"])

    def test_elements_listing_stops_at_one_hundred(self):
        many = [{"role": "push button", "name": "b%d" % i,
                 "x": i, "y": 0, "width": 10, "height": 10}
                for i in range(105)]
        s = Server(self, elements=many)
        self.addCleanup(s.close)
        result = s.call_tool("elements")
        self.assertFalse(result.get("isError"), result)
        lines = result["content"][0]["text"].splitlines()
        self.assertEqual(lines[0], "105 elements:")
        self.assertEqual(len(lines), 102)  # header + 100 + the tail
        self.assertEqual(lines[1], '1. push button "b0" at 0,0 10x10')
        self.assertEqual(lines[100], '100. push button "b99" at 99,0 10x10')
        self.assertEqual(lines[101], "... and 5 more.")

    def test_click_element_clicks_the_box_centre(self):
        self.s.clear_actions()
        result = self.s.call_tool("click", {"element": "OK",
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         'clicked 1 time(s) at element "OK" '
                         "with the left button.")
        # centre of 100,200 50x30: 100 + 50//2, 200 + 30//2; first move
        # of a click glides straight there
        self.assertEqual(self.pointers(), [(125, 215)])
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False)])

    def test_click_element_bypasses_the_picture_mapping(self):
        # the element box is already in screen pixels: even a box outside
        # the picture is clicked directly, no map check
        far = [{"role": "push button", "name": "Far",
                "x": 1500, "y": 900, "width": 50, "height": 50}]
        s = Server(self, elements=far)
        self.addCleanup(s.close)
        s.request("initialize", {"protocolVersion": "2024-11-05"})
        result = s.call_tool("click", {"element": "Far",
                                       "look_after": False})
        self.assertFalse(result.get("isError"), result)
        # centre: 1500 + 25, 900 + 25
        self.assertEqual(self.pointers(s), [(1525, 925)])
        self.assertEqual(self.buttons(s),
                         [("left", True), ("left", False)])

    def test_click_element_unknown_name_is_an_error(self):
        self.s.clear_actions()
        result = self.s.call_tool("click", {"element": "Nope",
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn('no element named "Nope"', result["content"][0]["text"])
        self.assertIn("elements()", result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_click_element_duplicate_names_clicks_none(self):
        dup = [
            {"role": "push button", "name": "OK",
             "x": 100, "y": 100, "width": 20, "height": 20},
            {"role": "push button", "name": "OK",
             "x": 500, "y": 500, "width": 20, "height": 20},
        ]
        s = Server(self, elements=dup)
        self.addCleanup(s.close)
        s.request("initialize", {"protocolVersion": "2024-11-05"})
        result = s.call_tool("click", {"element": "OK",
                                       "look_after": False})
        # which one is meant is the model's choice, not a guess
        self.assertTrue(result.get("isError"))
        self.assertIn("2 elements", result["content"][0]["text"])
        self.assertEqual(self.pointers(s), [])

    def test_click_points_and_element_together_is_an_error(self):
        self.s.clear_actions()
        result = self.s.call_tool("click",
                                  {"points": [[640, 360]],
                                   "element": "OK",
                                   "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("pass points or element, not both.",
                      result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_click_element_must_be_a_string(self):
        for bad in (5, True, ["OK"], 1.5):
            with self.subTest(element=bad):
                result = self.s.call_tool("click", {"element": bad,
                                                    "look_after": False})
                self.assertTrue(result.get("isError"))
                self.assertIn("element must be the name",
                              result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_click_element_without_a_fixture_is_an_error(self):
        s = Server(self)  # no QWEN_HANDS_FAKE_ELEMENTS at all
        self.addCleanup(s.close)
        result = s.call_tool("click", {"element": "OK",
                                       "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("QWEN_HANDS_FAKE_ELEMENTS", result["content"][0]["text"])
        self.assertEqual(s.actions(), [])


# --------------------------------------------------------------------------
# look(marks=True) and click(mark=N): numbered boxes over the elements
# --------------------------------------------------------------------------

class MarkTests(unittest.TestCase):
    """look(marks=True) numbers every element on the picture and lists
    them; click(mark=N) clicks the centre of mark N. The fixture JSON
    stands in for the element tree, so nothing real is ever touched."""

    FIXTURE = [
        {"role": "push button", "name": "OK",
         "x": 100, "y": 200, "width": 50, "height": 30},
        {"role": "entry", "name": "Search",
         "x": 300, "y": 40, "width": 200, "height": 24},
        {"role": "menu item", "name": "New window",
         "x": 10, "y": 10, "width": 120, "height": 22},
    ]

    def setUp(self):
        self.s = Server(self, elements=self.FIXTURE)
        self.addCleanup(self.s.close)
        self.s.request("initialize", {"protocolVersion": "2024-11-05"})

    def pointers(self, s=None):
        return [(a["x"], a["y"]) for a in (s or self.s).actions()
                if a["kind"] == "pointer"]

    def buttons(self, s=None):
        return [(a["button"], a["down"]) for a in (s or self.s).actions()
                if a["kind"] == "button"]

    def look_marks(self, **extra):
        args = {"marks": True}
        args.update(extra)
        result = self.s.call_tool("look", args)
        self.assertFalse(result.get("isError"), result)
        return result

    def test_look_marks_returns_mark_list_matching_fixture(self):
        marked = self.look_marks()
        plain = self.s.call_tool("look")
        self.assertFalse(plain.get("isError"), plain)
        text = marked["content"][1]["text"]
        self.assertIn("Marks (click one with click(mark=N)):", text)
        self.assertIn('1. push button "OK" at 100,200 50x30', text)
        self.assertIn('2. entry "Search" at 300,40 200x24', text)
        self.assertIn('3. menu item "New window" at 10,10 120x22', text)
        self.assertNotIn("Marks", plain["content"][1]["text"])
        # the marked picture carries the boxes and numbers: it must differ
        # from the plain one
        self.assertEqual(marked["content"][0]["type"], "image")
        self.assertEqual(marked["content"][0]["mimeType"], "image/jpeg")
        self.assertNotEqual(marked["content"][0]["data"],
                            plain["content"][0]["data"])

    def test_click_by_mark_on_plain_look_lands_on_element_centre(self):
        # default look: screen 1920x1080 shown as a 1280x720 picture, so
        # picture pixel (83.33, 143.33) is the centre of OK's screen box:
        # (100 + 50/2, 200 + 30/2) = (125, 215)
        self.look_marks()
        self.s.clear_actions()
        result = self.s.call_tool("click", {"mark": 1, "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "clicked 1 time(s) at mark 1 with the left button.")
        self.assertEqual(self.pointers(), [(125, 215)])
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False)])

    def test_click_by_mark_on_zoomed_look_lands_on_element_centre(self):
        # zoom into the top-left quarter of the picture: the 960x540 crop
        # maps 1:1 to screen pixels, so Search's centre (400, 52) stays
        # (400, 52)
        self.look_marks(region=[0, 0, 640, 360])
        self.s.clear_actions()
        result = self.s.call_tool("click", {"mark": 2, "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         "clicked 1 time(s) at mark 2 with the left button.")
        self.assertEqual(self.pointers(), [(400, 52)])
        self.assertEqual(self.buttons(),
                         [("left", True), ("left", False)])

    def test_click_unknown_mark_is_an_error(self):
        self.look_marks()
        self.s.clear_actions()
        for bad in (0, 4):
            with self.subTest(mark=bad):
                result = self.s.call_tool("click", {"mark": bad,
                                                    "look_after": False})
                self.assertTrue(result.get("isError"))
                self.assertIn("mark %d is out of range" % bad,
                              result["content"][0]["text"])
                self.assertIn("listed 3 mark(s)", result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_click_mark_before_any_look_with_marks_is_an_error(self):
        result = self.s.call_tool("click", {"mark": 1, "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("no marks yet; call look(marks=True) first",
                      result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_plain_look_after_marks_look_clears_marks(self):
        # marks belong to the picture they were drawn on: a plain look
        # replaces the picture, so click(mark=N) must refuse instead of
        # clicking stale picture coordinates against the new picture
        self.look_marks(region=[0, 0, 640, 360])  # picture 960x540
        plain = self.s.call_tool("look")
        self.assertFalse(plain.get("isError"), plain)
        self.s.clear_actions()
        result = self.s.call_tool("click", {"mark": 1, "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("no marks yet; call look(marks=True) first",
                      result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_failed_marks_look_does_not_keep_stale_marks(self):
        # a marks look updates the picture even when the element list
        # fails; the old marks must not survive and get clicked against
        # the new picture
        self.look_marks()  # marks for the full 1280x720 picture
        with open(self.s.elements_path, "w", encoding="utf-8") as f:
            f.write("{ broken json")
        failed = self.s.call_tool("look", {"marks": True,
                                           "region": [0, 0, 640, 360]})
        self.assertTrue(failed.get("isError"), failed)
        self.assertIn("not valid JSON", failed["content"][0]["text"])
        self.s.clear_actions()
        result = self.s.call_tool("click", {"mark": 1, "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("no marks yet; call look(marks=True) first",
                      result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_click_non_int_mark_is_an_error(self):
        for bad in (1.5, "1", True, None):
            with self.subTest(mark=bad):
                result = self.s.call_tool("click", {"mark": bad,
                                                    "look_after": False})
                if bad is None:
                    # None means "not passed": falls through to the plain
                    # points path, which needs points
                    self.assertTrue(result.get("isError"))
                    self.assertIn("points must be",
                                  result["content"][0]["text"])
                else:
                    self.assertTrue(result.get("isError"))
        self.assertEqual(self.s.actions(), [])

    def test_click_mark_and_points_together_is_an_error(self):
        self.look_marks()
        self.s.clear_actions()
        result = self.s.call_tool("click", {"mark": 1, "points": [[10, 10]],
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("pass points or mark, not both.",
                      result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_click_mark_and_element_together_is_an_error(self):
        self.look_marks()
        self.s.clear_actions()
        result = self.s.call_tool("click", {"mark": 1, "element": "OK",
                                            "look_after": False})
        self.assertTrue(result.get("isError"))
        self.assertIn("pass element or mark, not both.",
                      result["content"][0]["text"])
        self.assertEqual(self.s.actions(), [])

    def test_default_look_has_no_marks(self):
        result = self.s.call_tool("look")
        self.assertFalse(result.get("isError"), result)
        self.assertNotIn("Marks", result["content"][1]["text"])
        self.assertIn("px, focused window:", result["content"][1]["text"])


# --------------------------------------------------------------------------
# real_elements(): the AT-SPI walk, against a fake tree (never the bus)
# --------------------------------------------------------------------------

_SHOWING = "showing"
_SENSITIVE = "sensitive"
_SCREEN = "screen"


class _FakeExtents:
    def __init__(self, x, y, width, height):
        self.x = x
        self.y = y
        self.width = width
        self.height = height


class _FakeComponent:
    def __init__(self, extents):
        self._extents = extents

    def get_extents(self, coord_type):
        return self._extents


class _FakeStateSet:
    def __init__(self, states):
        self._states = frozenset(states)

    def contains(self, state):
        return state in self._states


class _FakeAccessible:
    """Stands in for Atspi.Accessible. State comes from get_state_set()
    only: the real class has no get_showing()/get_sensitive() methods
    (checked against the typelib), so this one defines neither."""

    def __init__(self, name, role, states, children=(), component=None):
        self._name = name
        self._role = role
        self._states = _FakeStateSet(states)
        self._children = list(children)
        self._component = component

    def get_name(self):
        return self._name

    def get_role_name(self):
        return self._role

    def get_state_set(self):
        return self._states

    def get_child_count(self):
        return len(self._children)

    def get_child_at_index(self, i):
        return self._children[i]

    def get_component_iface(self):
        return self._component


class _FakeAtspi:
    StateType = type("StateType", (), {"SHOWING": _SHOWING,
                                       "SENSITIVE": _SENSITIVE})
    CoordType = type("CoordType", (), {"SCREEN": _SCREEN, "WINDOW": _SCREEN})

    def __init__(self, desktop):
        self._desktop = desktop

    def set_timeout(self, answer, start):
        pass

    def get_desktop(self, screen):
        return self._desktop


_MISSING = object()


def _install_fake_atspi(*apps):
    """Patch gi/Atspi so real_elements() walks `apps` instead of the bus.
    Returns a callable that restores the previous sys.modules entries."""
    import types
    desktop = _FakeAccessible("", "desktop", [_SHOWING, _SENSITIVE],
                              children=apps)
    atspi = _FakeAtspi(desktop)
    gi = types.ModuleType("gi")
    gi.require_version = lambda *args: None
    repo = types.ModuleType("gi.repository")
    repo.Atspi = atspi
    gi.repository = repo
    prev = {name: sys.modules.get(name, _MISSING)
            for name in ("gi", "gi.repository")}

    def restore():
        for name, value in prev.items():
            if value is _MISSING:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value

    sys.modules["gi"] = gi
    sys.modules["gi.repository"] = repo
    return restore


def _example_app():
    return _FakeAccessible(
        "org.example.App", "frame", [_SHOWING, _SENSITIVE],
        children=[
            _FakeAccessible("OK", "push button",
                            [_SHOWING, _SENSITIVE],
                            component=_FakeComponent(
                                _FakeExtents(100, 200, 50, 30))),
            _FakeAccessible("Hidden", "push button", [_SENSITIVE],
                            component=_FakeComponent(
                                _FakeExtents(900, 900, 10, 10))),
        ])


class RealElementsTests(unittest.TestCase):
    """real_elements() against a fake gi/Atspi: the walk must find the
    visible button, skip the hidden one, and never touch the real bus."""

    def setUp(self):
        self.addCleanup(_install_fake_atspi(_example_app()))
        # focused_window would shell out to the real niri: pin it instead
        real_fw = qwen_hands.focused_window
        qwen_hands.focused_window = lambda ctx: {
            "app_id": "org.example.App", "title": "App"}
        self.addCleanup(setattr, qwen_hands, "focused_window", real_fw)

    def test_walk_finds_visible_elements_and_skips_hidden(self):
        elements, error = qwen_hands.real_elements({"fake": None})
        self.assertIsNone(error)
        self.assertEqual(elements, [
            {"role": "push button", "name": "OK",
             "x": 100, "y": 200, "width": 50, "height": 30},
        ])

    def test_a_program_of_the_same_name_is_not_read_instead(self):
        """Two windows of one app, or a program that calls itself that."""
        def program(button, pid):
            app = _FakeAccessible(
                "App", "application", [_SHOWING], children=[_FakeAccessible(
                    button, "push button", [_SHOWING, _SENSITIVE],
                    component=_FakeComponent(_FakeExtents(1, 2, 3, 4)))])
            app.get_process_id = lambda: pid
            return app
        self.addCleanup(_install_fake_atspi(program("not this", 7),
                                            program("this", 8)))
        for pid, button in ((8, "this"), (7, "not this"),
                            (9, "not this")):  # in a Flatpak: by its name
            qwen_hands.focused_window = lambda ctx: {
                "app_id": "org.example.App", "title": "App", "pid": pid}
            elements, error = qwen_hands.real_elements({"fake": None})
            self.assertIsNone(error)
            self.assertEqual([e["name"] for e in elements], [button])

    def test_the_names_of_newer_libraries(self):
        def one(name, role):
            return _FakeAccessible(name, role, [_SHOWING, _SENSITIVE],
                                   component=_FakeComponent(
                                       _FakeExtents(1, 2, 3, 4)))
        self.addCleanup(_install_fake_atspi(_FakeAccessible(
            "org.example.App", "frame", [_SHOWING, _SENSITIVE],
            children=[one("OK", "button"), one("Page", "page tab"),
                      one("Wifi", "switch"), one("Plain", "label")])))
        elements, _ = qwen_hands.real_elements({"fake": None})
        self.assertEqual([(e["role"], e["name"]) for e in elements],
                         [("push button", "OK"), ("tab", "Page"),
                          ("switch", "Wifi")])

    def test_says_when_the_window_was_not_read_to_the_end(self):
        def tree(n):
            return _FakeAccessible(
                "org.example.App", "frame", [_SHOWING, _SENSITIVE],
                children=[_FakeAccessible("", "panel", [_SHOWING], children=[
                    _FakeAccessible("b", "button", [_SHOWING, _SENSITIVE],
                                    component=_FakeComponent(
                                        _FakeExtents(1, 2, 3, 4)))
                    for _ in range(150)]) for _ in range(n)])
        for n, cut, seen in ((1, False, 150), (9, True, None)):
            self.addCleanup(_install_fake_atspi(tree(n)))
            ctx = {"fake": None}
            elements, _ = qwen_hands.real_elements(ctx)
            self.assertEqual(ctx["_elements_cut"], cut)
            if seen:
                self.assertEqual(len(elements), seen)

    def test_finds_a_button_under_a_container_that_lacks_showing(self):
        # KWrite regression: the KDE toolbar container reports no
        # SHOWING while its "New File" button does; the old walk
        # pruned the whole container and lost the button with it
        button = _FakeAccessible(
            "New File", "push button", [_SHOWING, _SENSITIVE],
            component=_FakeComponent(_FakeExtents(300, 50, 60, 25)))
        toolbar = _FakeAccessible(
            "toolbar", "panel", [_SENSITIVE], children=[button])
        app = _FakeAccessible(
            "org.example.App", "frame", [_SHOWING, _SENSITIVE],
            children=[toolbar])
        self.addCleanup(_install_fake_atspi(app))
        elements, error = qwen_hands.real_elements({"fake": None})
        self.assertIsNone(error)
        self.assertEqual(elements, [
            {"role": "push button", "name": "New File",
             "x": 300, "y": 50, "width": 60, "height": 25},
        ])

    def test_still_skips_a_hidden_button_under_a_showing_container(self):
        # the fix must not collect invisible targets: a button without
        # SHOWING stays out of the list even when its parent is shown
        hidden = _FakeAccessible(
            "Ghost", "push button", [_SENSITIVE],
            component=_FakeComponent(_FakeExtents(700, 700, 10, 10)))
        box = _FakeAccessible(
            "box", "filler", [_SHOWING, _SENSITIVE], children=[hidden])
        app = _FakeAccessible(
            "org.example.App", "frame", [_SHOWING, _SENSITIVE],
            children=[box])
        self.addCleanup(_install_fake_atspi(app))
        elements, error = qwen_hands.real_elements({"fake": None})
        self.assertIsNone(error)
        self.assertEqual(elements, [])

    def test_walk_survives_stateless_and_broken_nodes(self):
        # a node whose state set is None is still descended into (its
        # children may be fine), and a node that raises must not stop
        # the walk
        class Broken(_FakeAccessible):
            def get_state_set(self):
                raise RuntimeError("dead accessible")

        class Stateless(_FakeAccessible):
            def get_state_set(self):
                return None

        ok = _FakeAccessible(
            "OK", "push button", [_SHOWING, _SENSITIVE],
            component=_FakeComponent(_FakeExtents(100, 200, 50, 30)))
        app = _FakeAccessible(
            "org.example.App", "frame", [_SHOWING, _SENSITIVE],
            children=[Broken("bad", "filler", []),
                      Stateless("mystery", "filler", [], children=[ok])])
        self.addCleanup(_install_fake_atspi(app))
        elements, error = qwen_hands.real_elements({"fake": None})
        self.assertIsNone(error)
        self.assertEqual(elements, [
            {"role": "push button", "name": "OK",
             "x": 100, "y": 200, "width": 50, "height": 30},
        ])


# --------------------------------------------------------------------------
# window_origin(): floating/fast, fullscreen, tiled match, cache
# --------------------------------------------------------------------------

class WindowOriginTests(unittest.TestCase):
    """window_origin() against the fake niri/grim/clipboard. Nothing
    here spawns a process: the fake records every call and the
    screenshot comes from window_shots."""

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.log_path = os.path.join(self.tmp, "actions.jsonl")
        self.fake = qwen_hands.Fake(self.log_path)

    def records(self, kind):
        out = []
        if os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8") as f:
                for line in f:
                    rec = json.loads(line)
                    if rec["kind"] == kind:
                        out.append(rec)
        return out

    def shots(self):
        return [r for r in self.records("niri")
                if "screenshot-window" in r["args"]]

    def tiled_setup(self, with_shot=True):
        """A 160x120 textured screen with a 40x30 window at (52, 36).
        The window's screenshot is that exact crop, so the match is
        unique; returns (ctx, win)."""
        self.fake.outputs = {"fake-output": {"logical": {
            "x": 0, "y": 0, "width": 160, "height": 120}}}
        import numpy as np
        rng = np.random.default_rng(7)
        screen = Image.fromarray(
            rng.integers(0, 256, (120, 160, 3), dtype=np.uint8), "RGB")
        img_path = os.path.join(self.tmp, "screen.png")
        screen.save(img_path, "PNG")
        self.fake.image_path = img_path
        if with_shot:
            buf = io.BytesIO()
            screen.crop((52, 36, 92, 66)).save(buf, "PNG")
            self.fake.window_shots[7] = buf.getvalue()
        ctx = {"fake": self.fake, "screen": qwen_hands.Screen(self.fake)}
        win = {"id": 7, "app_id": "org.example.App", "title": "App",
               "layout": {"window_size": [40, 30]}}
        return ctx, win

    def test_no_layout_keeps_the_window_relative_guess(self):
        # no layout: nothing can be located, fall back to (0, 0) without
        # touching the clipboard or the screen
        self.assertEqual(
            qwen_hands.window_origin({"fake": self.fake}, {"id": 7}),
            (0, 0, None))
        self.assertEqual(self.records("niri"), [])
        self.assertEqual(self.records("grim"), [])

    def test_floating_window_uses_the_niri_numbers(self):
        # floating: tile place + the window's offset inside the tile
        win = {"id": 7, "is_floating": True, "layout": {
            "tile_pos_in_workspace_view": [300, 150],
            "window_offset_in_tile": [10, 20]}}
        self.assertEqual(
            qwen_hands.window_origin({"fake": self.fake}, win),
            (310, 170, None))
        self.assertEqual(self.records("niri"), [])
        self.assertEqual(self.records("grim"), [])

    def test_floating_window_without_an_offset(self):
        win = {"id": 7, "is_floating": True, "layout": {
            "tile_pos_in_workspace_view": [300, 150]}}
        self.assertEqual(
            qwen_hands.window_origin({"fake": self.fake}, win),
            (300, 150, None))

    def test_fullscreen_window_starts_at_zero(self):
        # the window covers the whole fake output: corner is (0, 0)
        ctx = {"fake": self.fake, "screen": qwen_hands.Screen(self.fake)}
        win = {"id": 7, "layout": {"window_size": [1920, 1080]}}
        self.assertEqual(qwen_hands.window_origin(ctx, win), (0, 0, None))
        self.assertEqual(self.shots(), [])
        self.assertEqual(self.records("grim"), [])

    def test_tiled_window_is_matched_in_the_capture(self):
        ctx, win = self.tiled_setup()
        ox, oy, err = qwen_hands.window_origin(ctx, win)
        self.assertIsNone(err)
        self.assertEqual((ox, oy), (52, 36))
        # one screenshot of this window, then one full-screen capture
        self.assertEqual(self.shots()[0]["args"],
                         ["msg", "action", "screenshot-window", "--id",
                          "7", "-d", "false"])
        self.assertEqual(len(self.records("grim")), 1)

    def test_tiled_keeps_a_saved_text_clipboard(self):
        ctx, win = self.tiled_setup()
        self.fake.clip_set("text/plain", b"old clipboard")
        qwen_hands.window_origin(ctx, win)
        self.assertEqual(self.fake.clip_get("text/plain"), b"old clipboard")

    def test_tiled_keeps_a_saved_picture_clipboard(self):
        ctx, win = self.tiled_setup()
        self.fake.clip_set("image/png", b"previous picture")
        qwen_hands.window_origin(ctx, win)
        self.assertEqual(self.fake.clip_get("image/png"), b"previous picture")

    def test_empty_screenshot_is_an_error(self):
        # screenshot-window put nothing on the clipboard (window gone?)
        ctx, win = self.tiled_setup(with_shot=False)
        ox, oy, err = qwen_hands.window_origin(ctx, win)
        self.assertEqual((ox, oy), (0, 0))
        self.assertIn("screenshot is empty", err)

    def test_missing_numpy_is_an_error(self):
        ctx, win = self.tiled_setup()
        prev = sys.modules.get("numpy", _MISSING)
        sys.modules["numpy"] = None  # makes `import numpy` raise ImportError

        def restore():
            if prev is _MISSING:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = prev

        self.addCleanup(restore)
        ox, oy, err = qwen_hands.window_origin(ctx, win)
        self.assertEqual((ox, oy), (0, 0))
        self.assertIn("numpy is not installed", err)

    def test_origin_is_cached_per_window_and_size(self):
        ctx, win = self.tiled_setup()
        first = qwen_hands.window_origin(ctx, win)
        second = qwen_hands.window_origin(ctx, win)
        self.assertEqual(first, second)
        # the second call reused the cache: no new screenshot, no grim
        self.assertEqual(len(self.shots()), 1)
        self.assertEqual(len(self.records("grim")), 1)

    def test_focus_clears_the_cache(self):
        ctx, win = self.tiled_setup()
        qwen_hands.window_origin(ctx, win)
        self.assertIn("win_origins", ctx)
        result = qwen_hands.tool_focus({"id": 7, "look_after": False}, ctx)
        self.assertFalse(result.get("isError"), result)
        self.assertNotIn("win_origins", ctx)
        # the next lookup recomputes instead of serving the old origin
        qwen_hands.window_origin(ctx, win)
        self.assertEqual(len(self.shots()), 2)

    def test_real_elements_shifts_by_the_window_origin(self):
        # integration: a floating window at (200, 100) moves every
        # element's coords by that offset
        self.addCleanup(_install_fake_atspi(_example_app()))
        real_fw = qwen_hands.focused_window
        qwen_hands.focused_window = lambda ctx: {
            "id": 7, "app_id": "org.example.App", "title": "App",
            "is_floating": True,
            "layout": {"tile_pos_in_workspace_view": [200, 100]}}
        self.addCleanup(setattr, qwen_hands, "focused_window", real_fw)
        elements, error = qwen_hands.real_elements({"fake": self.fake})
        self.assertIsNone(error)
        self.assertEqual(elements, [
            {"role": "push button", "name": "OK",
             "x": 300, "y": 300, "width": 50, "height": 30},
        ])

    # --- malformed layout fields must never crash window_origin() ---

    def test_floating_pos_of_wrong_type_falls_through_to_match(self):
        # strings in the tile place are not numbers: the floating branch
        # must skip them (no TypeError on str + int) and locate the
        # window the tiled way instead
        ctx, win = self.tiled_setup()
        win["is_floating"] = True
        win["layout"]["tile_pos_in_workspace_view"] = ["300", "150"]
        win["layout"]["window_offset_in_tile"] = [10, 20]
        self.assertEqual(qwen_hands.window_origin(ctx, win),
                         (52, 36, None))

    def test_floating_offset_of_wrong_type_counts_as_no_offset(self):
        # a string window_offset_in_tile must not be indexed into:
        # it counts as no offset at all
        win = {"id": 7, "is_floating": True, "layout": {
            "tile_pos_in_workspace_view": [300, 150],
            "window_offset_in_tile": "ab"}}
        self.assertEqual(
            qwen_hands.window_origin({"fake": self.fake}, win),
            (300, 150, None))

    def test_fullscreen_size_of_wrong_type_is_not_fatal(self):
        # non-numeric window_size: the fullscreen shortcut must skip it
        # instead of int()-crashing; the tiled path then reports the
        # empty screenshot as an error
        ctx, win = self.tiled_setup(with_shot=False)
        win["layout"]["window_size"] = ["abc", "def"]
        ox, oy, err = qwen_hands.window_origin(ctx, win)
        self.assertEqual((ox, oy), (0, 0))
        self.assertIn("screenshot is empty", err)

    def test_non_iterable_window_size_survives_the_cache_key(self):
        # window_size 5 cannot be tuple()-ed: the cache key must fall
        # back to () and the lookup must still work, cache and all
        ctx = {"fake": self.fake, "screen": qwen_hands.Screen(self.fake)}
        win = {"id": 7, "layout": {"window_size": 5}}
        first = qwen_hands.window_origin(ctx, win)
        second = qwen_hands.window_origin(ctx, win)
        self.assertEqual(first, second)
        self.assertIn("screenshot is empty", first[2])
        # the second call hit the cache: still no screenshot taken twice
        self.assertEqual(len(self.shots()), 1)

    def test_nan_and_infinity_positions_are_not_used(self):
        # NaN/inf coords must fail the number check and fall through to
        # the tiled match instead of crashing int(round(...))
        ctx, win = self.tiled_setup()
        win["is_floating"] = True
        win["layout"]["window_offset_in_tile"] = [10, 20]
        win["layout"]["tile_pos_in_workspace_view"] = [float("nan"), 150]
        self.assertEqual(qwen_hands.window_origin(ctx, win),
                         (52, 36, None))
        ctx.pop("win_origins")  # the next pos must not hit the old cache
        win["layout"]["tile_pos_in_workspace_view"] = [float("inf"), 150]
        self.assertEqual(qwen_hands.window_origin(ctx, win),
                         (52, 36, None))

    def test_is_number_rejects_non_finite_and_huge_values(self):
        # math.isfinite catches NaN/inf; an int too large for a float
        # raises OverflowError inside isfinite and must count as False
        self.assertFalse(qwen_hands._is_number(float("nan")))
        self.assertFalse(qwen_hands._is_number(float("inf")))
        self.assertFalse(qwen_hands._is_number(float("-inf")))
        self.assertFalse(qwen_hands._is_number(10 ** 400))
        self.assertFalse(qwen_hands._is_number("300"))
        self.assertFalse(qwen_hands._is_number(None))
        self.assertTrue(qwen_hands._is_number(300))
        self.assertTrue(qwen_hands._is_number(1.5))

    def test_failed_focus_keeps_the_cache(self):
        # tool_focus only drops the cache once niri accepted the focus;
        # a failed focus must leave the cached origins in place
        ctx, win = self.tiled_setup()
        qwen_hands.window_origin(ctx, win)

        def broken_niri(*args):
            raise OSError("niri down")

        real_niri = self.fake.niri
        self.fake.niri = broken_niri
        self.addCleanup(setattr, self.fake, "niri", real_niri)
        result = qwen_hands.tool_focus({"id": 7, "look_after": False}, ctx)
        self.assertTrue(result.get("isError"), result)
        self.assertIn("win_origins", ctx)


class StopTests(unittest.TestCase):
    """The user takes over: a stop interrupts, refuses, and ends on Enter.

    `test/stop` and `test/enter` act like the user's stop and Enter; the
    evdev watcher that feeds them in real mode is never started in fake
    mode, so these tests never touch a real device.
    """

    def setUp(self):
        self.s = Server(self)
        self.addCleanup(self.s.close)

    def buttons(self, s=None):
        s = s or self.s
        return [(a["button"], a["down"]) for a in s.actions()
                if a["kind"] == "button"]

    def test_stop_mid_drag_releases_button(self):
        # a slow glide gives the stop time to land mid-drag
        self.s = Server(self, speed="slow")
        self.addCleanup(self.s.close)
        # start a drag but do not wait for the answer yet
        self.s.send({"jsonrpc": "2.0", "id": 9001, "method": "tools/call",
                     "params": {"name": "drag", "arguments": {
                         "x1": 640, "y1": 360, "x2": 100, "y2": 100,
                         "look_after": False}}})
        # wait until the button is pressed: the drag is under way
        deadline = time.time() + 10
        while time.time() < deadline:
            if any(a["kind"] == "button" and a["down"]
                   for a in self.s.actions()):
                break
            time.sleep(0.01)
        else:
            self.fail("the drag never pressed the button")
        # the user takes over while the button is still held
        self.s.notify("test/stop")
        resp = self.s.recv()
        self.assertEqual(resp["id"], 9001)
        result = resp["result"]
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)
        # the held button was released: press, then release, no leftovers
        self.assertEqual(self.buttons(), [("left", True), ("left", False)])

    def test_every_tool_but_windows_refuses_while_stopped(self):
        resp = self.s.request("test/stop")
        self.assertEqual(resp.get("result"), {})
        self.s.clear_actions()
        refused = ["look", "focus", "open_app", "move", "click", "elements",
                   "drag", "scroll", "set_speed", "type_text", "press"]
        for name in refused:
            result = self.s.call_tool(name, {})
            self.assertTrue(result.get("isError"),
                            "tool %s was not refused" % name)
            self.assertEqual(result["content"][0]["text"],
                             qwen_hands.STOP_MESSAGE, "tool %s" % name)
        # nothing at all ran while stopped
        self.assertEqual(self.s.actions(), [])
        # `windows` is the one tool that keeps working
        result = self.s.call_tool("windows")
        self.assertFalse(result.get("isError"), result)
        items = json.loads(result["content"][0]["text"])
        self.assertEqual(len(items), 2)

    def test_enter_ends_the_stop(self):
        resp = self.s.request("test/stop")
        self.assertEqual(resp.get("result"), {})
        # while stopped, a click is refused
        result = self.s.call_tool("click", {"points": [[320, 180]],
                                            "look_after": False})
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)
        self.s.clear_actions()
        # Enter on a real keyboard ends the stop (test/enter acts like it)
        resp = self.s.request("test/enter")
        self.assertEqual(resp.get("result"), {})
        # tools work again
        result = self.s.call_tool("click", {"points": [[320, 180]],
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("clicked 1 time(s)", result["content"][0]["text"])
        self.assertEqual(self.buttons(), [("left", True), ("left", False)])

    def test_second_stop_changes_nothing(self):
        # stopping twice in a row is idempotent: both answer {} and the
        # stop stays in force until Enter ends it
        resp = self.s.request("test/stop")
        self.assertEqual(resp.get("result"), {})
        resp = self.s.request("test/stop")
        self.assertEqual(resp.get("result"), {})
        result = self.s.call_tool("click", {"points": [[320, 180]],
                                            "look_after": False})
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)

    def test_enter_when_not_stopped_is_a_noop(self):
        # Enter outside a stop changes nothing and breaks nothing
        resp = self.s.request("test/enter")
        self.assertEqual(resp.get("result"), {})
        self.s.clear_actions()
        result = self.s.call_tool("click", {"points": [[320, 180]],
                                            "look_after": False})
        self.assertFalse(result.get("isError"), result)
        self.assertIn("clicked 1 time(s)", result["content"][0]["text"])
        self.assertEqual(self.buttons(), [("left", True), ("left", False)])

    def test_parse_error_while_stopped_keeps_the_stop(self):
        # broken JSON while stopped: the parse error is still answered,
        # the reader survives, and the stop stays in force
        resp = self.s.request("test/stop")
        self.assertEqual(resp.get("result"), {})
        self.s.send_raw("{not valid json}\n")
        resp = self.s.recv()
        self.assertEqual(resp["error"]["code"], -32700)
        result = self.s.call_tool("click", {"points": [[320, 180]],
                                            "look_after": False})
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)


class StopMidActionTests(unittest.TestCase):
    """A stop that lands while an action is mid-flight must interrupt it.

    The glide of `move` and `click` takes ~500 ms at the slow speed, so
    these tests seed the pointer first (the very first glide of a fresh
    server moves instantly, because there is no known start position),
    wait until the glide is really under way, and only then send the
    stop. Fake mode, so no real device is ever touched.
    """

    def setUp(self):
        self.s = Server(self, speed="slow")
        self.addCleanup(self.s.close)

    def buttons(self):
        return [(a["button"], a["down"]) for a in self.s.actions()
                if a["kind"] == "button"]

    def wait_for_glide(self):
        """Wait until the slow glide has started (its delay was recorded)."""
        deadline = time.time() + 10
        while time.time() < deadline:
            if any(a["kind"] == "delay" and a.get("key") == "glide_ms"
                   for a in self.s.actions()):
                return
            time.sleep(0.005)
        self.fail("the glide never started")

    def seed_pointer(self):
        # an instant move: a fresh pointer has no start position yet
        result = self.s.call_tool("move", {"x": 100, "y": 100})
        self.assertFalse(result.get("isError"), result)
        self.s.clear_actions()

    def test_stop_mid_glide_of_move_interrupts_it(self):
        self.seed_pointer()
        self.s.send({"jsonrpc": "2.0", "id": 9101, "method": "tools/call",
                     "params": {"name": "move",
                                "arguments": {"x": 640, "y": 360}}})
        self.wait_for_glide()
        self.s.notify("test/stop")  # no id: nothing extra to read back
        resp = self.s.recv()
        self.assertEqual(resp["id"], 9101)
        result = resp["result"]
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)

    def test_stop_mid_glide_of_click_does_not_press(self):
        self.seed_pointer()
        self.s.send({"jsonrpc": "2.0", "id": 9102, "method": "tools/call",
                     "params": {"name": "click", "arguments": {
                         "points": [[640, 360]], "look_after": False}}})
        self.wait_for_glide()
        self.s.notify("test/stop")
        resp = self.s.recv()
        self.assertEqual(resp["id"], 9102)
        result = resp["result"]
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)
        # the stop landed before the press: no button event at all
        self.assertEqual(self.buttons(), [])

    def test_stop_during_settle_blocks_the_followup_look(self):
        # scroll ends with a look_after phase: settle sleep, then look.
        # At the slow speed the settle lasts 800 ms, so a stop sent
        # inside that window must still stop the call: the look that
        # follows the stop must not run, and the answer must be the
        # stop message, not a screenshot.
        self.s.send({"jsonrpc": "2.0", "id": 9103, "method": "tools/call",
                     "params": {"name": "scroll", "arguments": {
                         "x": 640, "y": 360, "amount": 3}}})
        # wait until the action is done and the settle sleep started
        deadline = time.time() + 10
        while time.time() < deadline:
            if any(a["kind"] == "delay" and a.get("key") == "settle_ms"
                   for a in self.s.actions()):
                break
            time.sleep(0.005)
        else:
            self.fail("scroll never reached its settle phase")
        self.s.notify("test/stop")
        resp = self.s.recv()
        self.assertEqual(resp["id"], 9103)
        result = resp["result"]
        self.assertTrue(result.get("isError"), result)
        self.assertIn(qwen_hands.STOP_MESSAGE, result["content"][0]["text"])

    def test_stop_between_points_of_a_multi_point_click(self):
        # a two-point click: point 0 is pressed and released, then the
        # slow click_gap pause runs before point 1. A stop inside that
        # pause must cancel point 1 and answer with the stop message.
        self.seed_pointer()
        self.s.send({"jsonrpc": "2.0", "id": 9104, "method": "tools/call",
                     "params": {"name": "click", "arguments": {
                         "points": [[640, 360], [200, 200]],
                         "look_after": False}}})
        # wait until point 0 was pressed and released again
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.buttons() == [("left", True), ("left", False)]:
                break
            time.sleep(0.005)
        else:
            self.fail("the first point was never clicked")
        # the stop lands inside the click_gap pause before point 1
        self.s.notify("test/stop")
        resp = self.s.recv()
        self.assertEqual(resp["id"], 9104)
        result = resp["result"]
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["content"][0]["text"],
                         qwen_hands.STOP_MESSAGE)
        # only point 0 ran: exactly one press/release pair, nothing after
        self.assertEqual(self.buttons(), [("left", True), ("left", False)])


class ReaderThreadTests(unittest.TestCase):
    """The stdin reader thread must never be able to wedge the server.

    A byte sequence that is not valid UTF-8 crashes the reader's
    iteration before any parsing happens. Whatever crashes the thread,
    the shutdown sentinel must still reach the main loop, or the server
    hangs forever instead of exiting on EOF.
    """

    def setUp(self):
        self.s = Server(self)
        self.addCleanup(self.s.close)

    def test_invalid_utf8_does_not_wedge_the_server(self):
        # invalid UTF-8: the reader thread's iteration dies on it
        self.s.proc.stdin.write(b"\xff\xfe not utf-8\n")
        self.s.proc.stdin.flush()
        time.sleep(0.3)  # let the crash happen
        # the server must still exit cleanly once stdin closes
        self.s.proc.stdin.close()
        try:
            self.s.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.s.proc.kill()
            self.fail("the server hung after invalid UTF-8 on stdin "
                      "(reader thread died without the shutdown sentinel)")


class BenchSmokeTests(unittest.TestCase):
    """bench.py (speed item S8) must run end-to-end in fake mode.

    Smoke test only: a short run must exit 0 and print the latency
    table. The numbers themselves are a baseline for NOTES.md and are
    not asserted here.
    """

    def test_bench_runs_and_prints_latencies(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "bench.py"),
             "--iterations", "3"],
            capture_output=True, text=True, timeout=180, cwd=HERE)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("p50", proc.stdout)
        # every measurement must show up in the table
        for name in ("look", "move", "click", "elements"):
            self.assertIn(name, proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)