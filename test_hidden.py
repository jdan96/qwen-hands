import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import qh_hidden
import qwen_hands as q

FAKE = """
import sys
print("ready", flush=True)
for line in sys.stdin:
    if line.strip() == "s":
        print("ok", flush=True)
    else:
        open(sys.argv[1], "a").write(line)
"""


class SeatTests(unittest.TestCase):
    def test_says_what_an_input_device_is_told(self):
        with tempfile.TemporaryDirectory() as folder:
            out = os.path.join(folder, "out")
            seat = qh_hidden.Seat((800, 600), [sys.executable, "-c", FAKE,
                                               out])
            for event in ((3, 0, 5), (3, 1, 7), (1, 0x110, 1), (1, 0x110, 0),
                          (1, 30, 1), (2, 8, -2)):
                seat.write(*event)
            seat.syn()
            seat.close()
            with open(out) as f:
                self.assertEqual(f.read().split("\n")[:-1], [
                    "m 5 7 800 600", "b 272 1", "b 272 0", "k 30 1", "w -2"])

    def test_one_that_does_not_start(self):
        with self.assertRaises(RuntimeError):
            qh_hidden.Seat((8, 6), [sys.executable, "-c", "pass"])

    def test_the_users_caps_lock_does_not_count_there(self):
        with mock.patch.dict(os.environ, {"QWEN_HANDS_SEAT": "1"}):
            self.assertFalse(q.caps_lock_on())


@unittest.skipUnless(shutil.which("sway") and shutil.which("dbus-run-session")
                     and os.access(qh_hidden.SEAT, os.X_OK),
                     "needs sway and hidden/build.sh")
class DesktopTests(unittest.TestCase):
    def test_nothing_of_the_users_desktop_is_in_there(self):
        show = ("import os; print({k: os.environ.get(k) for k in "
                "('WAYLAND_DISPLAY', 'NIRI_SOCKET', 'DISPLAY', "
                "'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')})")
        env = dict(os.environ, NIRI_SOCKET="/users/niri", DISPLAY=":7",
                   DBUS_SESSION_BUS_ADDRESS="unix:path=/users/bus")
        out = subprocess.run(
            [sys.executable, qh_hidden.__file__, sys.executable, "-c", show],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = eval(out.stdout.strip().splitlines()[-1])
        self.assertIsNone(got["NIRI_SOCKET"])
        self.assertNotEqual(got["DISPLAY"], ":7")
        self.assertNotIn("/users/", got["DBUS_SESSION_BUS_ADDRESS"])
        self.assertNotEqual(got["XDG_RUNTIME_DIR"],
                            os.environ.get("XDG_RUNTIME_DIR"))
        self.assertFalse(os.path.exists(got["XDG_RUNTIME_DIR"]))


if __name__ == "__main__":
    unittest.main()
