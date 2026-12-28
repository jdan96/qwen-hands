"""Tests for qh_sandbox: what the box allows and what it blocks."""

import base64
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

import qh_sandbox

needs_bwrap = unittest.skipUnless(qh_sandbox.available(), "no sandbox tool")
linux_only = unittest.skipIf(sys.platform == "darwin",
                             "Linux paths; test_qh_macos.py has the Mac's")


@needs_bwrap
class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="qh-sandbox-test-")
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def handler(self, name, args):
        self.calls.append((name, args))
        if name == "add":
            return args["a"] + args["b"]
        if name == "fail":
            raise ValueError("nope")
        if name == "windows":
            return [{"id": 7}]
        if name == "grab":
            from PIL import Image
            buf = io.BytesIO()
            Image.new("RGB", (4, 3), (255, 0, 0)).save(buf, "PNG")
            return {"x": 0, "y": 0, "png_b64": base64.b64encode(buf.getvalue()).decode()}
        return None

    def run_code(self, code, **kw):
        kw.setdefault("timeout_s", 10)
        return qh_sandbox.run(code, self.handler, ["add", "fail", "grab", "noop",
                                                   "windows"], self.work, **kw)

    def test_api_call_and_output(self):
        r = self.run_code("print(api.add(a=2, b=3))")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["output"].strip(), "5")
        self.assertEqual(self.calls, [("add", {"a": 2, "b": 3})])

    def test_loop_of_calls(self):
        r = self.run_code("print(sum(api.add(a=i, b=1) for i in range(50)))")
        self.assertEqual(r["output"].strip(), str(sum(range(50)) + 50))
        self.assertEqual(r["calls"], 50)

    def test_a_list_goes_through_json_loads(self):
        """windows() was text once, and saved programs parse it."""
        r = self.run_code("import json\nw = json.loads(api.windows())\n"
                          "print(w[0]['id'], json.loads('[1]'), json.loads("
                          "'{\"a\": 2}', object_hook=len))")
        self.assertEqual(r["output"].strip(), "7 [1] 1")

    def test_handler_error_becomes_sandbox_error(self):
        r = self.run_code("try:\n api.fail()\nexcept SandboxError as e:\n print('caught', e)")
        self.assertIn("caught ValueError: nope", r["output"])

    def test_unknown_function_is_refused(self):
        # a program that bypasses `api` and writes to the socket itself
        r = self.run_code(
            "import os, socket, stat, json\n"
            "for fd in range(3, 256):\n"
            " try:\n  st = os.fstat(fd)\n except OSError:\n  continue\n"
            " if stat.S_ISSOCK(st.st_mode):\n"
            "  s = socket.socket(fileno=fd)\n"
            "  s.sendall(b'{\"id\": 1, \"fn\": \"rm_rf\", \"args\": {}}\\n')\n"
            "  print(s.recv(4096).decode())\n  break")
        self.assertIn("unknown api function", r["output"])
        self.assertEqual(self.calls, [])

    def test_grab_returns_pillow_image(self):
        r = self.run_code("g = api.grab()\nprint(g['image'].size, g['image'].getpixel((0, 0)))")
        self.assertIn("(4, 3) (255, 0, 0)", r["output"], r)

    def test_no_network(self):
        r = self.run_code(
            "import socket\n"
            "try:\n socket.create_connection(('1.1.1.1', 80), timeout=2); print('CONNECTED')\n"
            "except OSError as e:\n print('blocked', e)")
        self.assertIn("blocked", r["output"])
        self.assertNotIn("CONNECTED", r["output"])

    @linux_only
    def test_home_input_devices_and_wayland_are_hidden(self):
        home = os.path.expanduser("~")
        run_dir = "/run/user/%d" % os.getuid()
        r = self.run_code(
            "import os\n"
            "for p in [%r, '/dev/input', %r, '/etc/passwd']:\n"
            " print(p, os.path.exists(p))" % (home, run_dir))
        for line in r["output"].strip().splitlines():
            self.assertTrue(line.endswith("False"), line)

    @linux_only
    def test_our_environment_is_not_in_the_box(self):
        """Not in the program's own, nor in that of any process it can see:
        AI apps give a server their keys that way."""
        with mock.patch.dict(os.environ, {"QH_TEST_KEY": "a-made-up-key"}):
            r = self.run_code(
                "import glob, os\n"
                "seen = 0\n"
                "for path in glob.glob('/proc/[0-9]*/environ'):\n"
                " text = open(path, 'rb').read()\n"
                " seen += 1\n"
                " print(path, b'a-made-up' + b'-key' in text)\n"
                "print('processes', seen, 'QH_TEST_KEY' in os.environ)")
        self.assertTrue(r["ok"], r)
        self.assertNotIn("True", r["output"])
        self.assertRegex(r["output"], r"processes [1-9]")

    @linux_only
    def test_the_users_key_store_is_closed(self):
        """The kernel's own (keyctl): a box shares it, and tickets and tokens
        can be in there."""
        calls = qh_sandbox.KEY_CALLS.get(os.uname().machine)
        if not calls:
            self.skipTest("the numbers of its calls are not known here")
        r = self.run_code(
            "import ctypes, os\n"
            "libc = ctypes.CDLL(None, use_errno=True)\n"
            "for call in (b'user', b'x', b'y', 1, -3), (b'user', b'x', None, 0), "
            "(0, -3, 0):\n"
            " got = libc.syscall(%d + [5, 4, 3].index(len(call)), *call)\n"
            " print(got, os.strerror(ctypes.get_errno()))\n"
            "print(os.getpid() > 0, len(os.listdir('/usr')) > 0)\n"
            "try: names = open('/proc/keys').read()\n"  # of all their keys
            "except OSError: names = ''\nprint(len(names))" % calls[0][1])
        self.assertEqual(r["output"].splitlines(),
                         ["-1 Operation not permitted"] * 3 +
                         ["True True", "0"], r)

    def test_writes_only_in_work(self):
        r = self.run_code(
            "open('ok.txt', 'w').write('hi')\n"
            "try:\n open('/usr/evil.txt', 'w')\nexcept OSError as e:\n print('blocked')")
        self.assertIn("blocked", r["output"])
        with open(os.path.join(self.work, "ok.txt")) as f:
            self.assertEqual(f.read(), "hi")

    def test_timeout_kills_runaway_loop(self):
        t = time.monotonic()
        r = self.run_code("while True: pass", timeout_s=1)
        self.assertEqual(r["reason"], "timeout")
        self.assertLess(time.monotonic() - t, 5)

    def test_user_stop_ends_run(self):
        t0 = time.monotonic()
        r = self.run_code("import time\nwhile True:\n api.noop()\n time.sleep(0.01)",
                          stopped=lambda: time.monotonic() - t0 > 0.5)
        self.assertEqual(r["reason"], "stopped")
        self.assertIn("user took over", r["output"])

    def test_call_budget(self):
        r = self.run_code("while True: api.noop()", max_calls=20)
        self.assertEqual(r["reason"], "budget")
        self.assertEqual(r["calls"], 20)

    def test_output_is_cut(self):
        r = self.run_code("print('x' * 100000)")
        self.assertLess(len(r["output"]), qh_sandbox.OUTPUT_LIMIT + 100)
        self.assertIn("output cut", r["output"])

    @linux_only
    def test_child_processes_die_with_the_box(self):
        r = self.run_code(
            "import subprocess\n"
            "p = subprocess.Popen(['/usr/bin/sleep', '30'])\n"
            "print('child', p.pid)\nwhile True: pass", timeout_s=1)
        self.assertEqual(r["reason"], "timeout")
        # the sleep ran in the box's PID namespace, so its pid there is small;
        # check from outside that no `sleep 30` from this test survives
        time.sleep(0.3)
        out = os.popen("pgrep -f '^/usr/bin/sleep 30$'").read().strip()
        self.assertEqual(out, "")


if __name__ == "__main__":
    unittest.main()
