import os
import shutil
import signal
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


class SettingsTests(unittest.TestCase):
    def test_the_size_of_a_screen(self):
        self.assertEqual(qh_hidden.size_of("1920x1080"), (1920, 1080))
        self.assertEqual(qh_hidden.size_of("2560X1440@120Hz"), (2560, 1440))

    def test_all_is_off_until_it_is_asked_for(self):
        got = qh_hidden.settings({})
        self.assertFalse(any(got[k] for k in ("sound", "view", "x11", "film",
                                              "resize", "name")))
        self.assertEqual((got["size"], got["workspace"]),
                         ("1600x1000", "hands"))
        got = qh_hidden.settings({"QWEN_HANDS_HIDDEN_WORKSPACE": "",
                                  "QWEN_HANDS_HIDDEN_SOUND": "1"})
        self.assertEqual((got["sound"], got["workspace"]), (True, ""))

    def test_programs_are_found_as_a_shell_finds_them(self):
        self.assertEqual(qh_hidden.which("sh"), shutil.which("sh"))
        for name in ("no-such-program", "/", "./no-such-program"):
            self.assertIsNone(qh_hidden.which(name))


class EndTests(unittest.TestCase):
    def test_a_program_that_was_missed_at_first_ends_too(self):
        """While one becomes another program, its environment looks empty."""
        program = subprocess.Popen(["sleep", "60"])
        self.addCleanup(program.kill)
        looks = iter([[], [program.pid]])
        keeper = mock.Mock(folder=tempfile.mkdtemp(), view=None, guests={},
                           helpers=[])
        with mock.patch.object(qh_hidden, "inhabitants",
                               lambda *_: next(looks)):
            qh_hidden.Keeper.end(keeper)
        self.assertEqual(program.wait(5), -signal.SIGKILL)
        self.assertFalse(os.path.exists(keeper.folder))


@unittest.skipUnless(shutil.which("sway") and shutil.which("dbus-daemon")
                     and os.access(qh_hidden.SEAT, os.X_OK),
                     "needs sway and hidden/build.sh")
class DesktopTests(unittest.TestCase):
    def run_in_there(self, *command, **more):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("QWEN_HANDS_HIDDEN")}
        # what the user has does not count: no window opens there
        env.update(NIRI_SOCKET="/users/niri", DISPLAY=":7",
                   WAYLAND_DISPLAY="users-own",
                   DBUS_SESSION_BUS_ADDRESS="unix:path=/users/bus")
        env.pop("PULSE_SERVER", None)
        return subprocess.run(
            [sys.executable, qh_hidden.__file__] + list(command),
            env=dict(env, **more), capture_output=True, text=True, timeout=30)

    def test_a_command_gives_its_answer_and_its_exit_code(self):
        out = self.run_in_there("--", "sh", "-c", "echo hello; exit 7")
        self.assertEqual((out.returncode, out.stdout), (7, "hello\n"))
        out = self.run_in_there("no-such-program")
        self.assertEqual(out.returncode, 127)
        self.assertIn("no-such-program", out.stderr)

    def test_sound_is_a_choice(self):
        show = "echo $PULSE_SERVER $PIPEWIRE_RUNTIME_DIR"
        self.assertEqual(self.run_in_there("sh", "-c", show).stdout, "\n")
        home = os.environ.get("XDG_RUNTIME_DIR")
        if home:
            out = self.run_in_there("sh", "-c", show,
                                    QWEN_HANDS_HIDDEN_SOUND="1")
            self.assertEqual(out.stdout, "unix:%s/pulse/native %s\n" % (
                home, os.environ.get("PIPEWIRE_RUNTIME_DIR") or home))

    def test_a_desktop_that_does_not_start_says_why(self):
        with tempfile.TemporaryDirectory() as folder:
            sway = os.path.join(folder, "sway")
            with open(sway, "w") as f:
                f.write("#!/bin/sh\necho no graphics here >&2\nexit 1\n")
            os.chmod(sway, 0o755)
            out = self.run_in_there("true", PATH=folder + ":" +
                                    os.environ["PATH"])
        self.assertEqual(out.returncode, 1)
        self.assertIn("no graphics here", out.stderr)

    def test_nothing_of_the_users_desktop_is_in_there(self):
        show = ("import os; print({k: os.environ.get(k) for k in "
                "('WAYLAND_DISPLAY', 'NIRI_SOCKET', 'DISPLAY', "
                "'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')})")
        out = self.run_in_there(sys.executable, "-c", show)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = eval(out.stdout.strip().splitlines()[-1])
        self.assertNotEqual(got["WAYLAND_DISPLAY"], "users-own")
        self.assertIsNone(got["NIRI_SOCKET"])
        self.assertNotEqual(got["DISPLAY"], ":7")
        self.assertNotIn("/users/", got["DBUS_SESSION_BUS_ADDRESS"])
        self.assertNotEqual(got["XDG_RUNTIME_DIR"],
                            os.environ.get("XDG_RUNTIME_DIR"))
        self.assertFalse(os.path.exists(got["XDG_RUNTIME_DIR"]))

    def test_what_runs_in_a_container_ends_too(self):
        """Its XDG_RUNTIME_DIR is another one, as with Steam's games."""
        out = self.run_in_there(
            "sh", "-c", "XDG_RUNTIME_DIR=/nowhere setsid sleep 60 "
            ">/dev/null 2>&1 & echo $!")
        pid = int(out.stdout)
        self.addCleanup(qh_hidden.signal_all, [pid], signal.SIGKILL)
        self.assertFalse(qh_hidden.alive(pid))


if __name__ == "__main__":
    unittest.main()
