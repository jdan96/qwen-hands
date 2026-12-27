#!/usr/bin/env python3
"""The hidden desktop: programs run, are looked at and clicked in a place of
their own, while the user goes on with their mouse and keyboard.

`python3 qh_hidden.py` is an MCP server like qwen_hands.py. It starts a sway
without a screen, a message bus of its own and a mouse and keyboard that exist
only in there (hidden/qh-seat), then runs qwen_hands.py inside. All of it ends
with the server. QWEN_HANDS_HIDDEN_SIZE=1600x1000 sets the size of the screen,
QWEN_HANDS_HIDDEN_VIEW=1 opens a small window that shows what happens there,
QWEN_HANDS_HIDDEN_FILM=FOLDER keeps every picture. QWEN_HANDS_HIDDEN_X=1 is for
games and other X11 programs: they get a display of their own and the graphics
card draws.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SEAT = os.path.join(HERE, "hidden", "qh-seat")
OUTSIDE = ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "SWAYSOCK",
           "NIRI_SOCKET", "HYPRLAND_INSTANCE_SIGNATURE", "I3SOCK",
           "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION",
           "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID", "XAUTHORITY",
           "AT_SPI_BUS_ADDRESS", "XDG_SESSION_ID", "QWEN_HANDS_DESKTOP")
CONFIG = """output HEADLESS-1 resolution %s
xwayland %s
default_border none
default_floating_border none
focus_on_window_activation focus
"""


class Seat:
    """Takes the events of an evdev UInput, for the mouse and keyboard in
    there: Pointer does not know the difference."""

    def __init__(self, size, command=(SEAT,)):
        self.size, self.xy, self.lines = size, [0, 0], []
        self.lock = threading.Lock()
        self.it = subprocess.Popen(list(command), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE)
        if self.it.stdout.readline().strip() != b"ready":
            raise RuntimeError("the hidden mouse and keyboard did not start")

    def write(self, kind, code, value):
        if kind == 3:      # EV_ABS: x, then y
            self.xy[code] = value
            if code == 1:
                self.lines.append("m %d %d %d %d" % (*self.xy, *self.size))
        elif kind == 2:    # EV_REL: the wheel
            self.lines.append("w %d" % value)
        elif kind == 1:    # EV_KEY; from 0x110 on they are mouse buttons
            self.lines.append("%s %d %d" % (
                "b" if 0x110 <= code < 0x120 else "k", code, value))

    def syn(self):
        """Returns when the compositor has handled it: then a key can not
        overtake the click before it."""
        with self.lock:
            lines, self.lines = self.lines + ["s\n"], []
            self.it.stdin.write("\n".join(lines).encode())
            self.it.stdin.flush()
            if self.it.stdout.readline().strip() != b"ok":
                raise RuntimeError("the hidden desktop has ended")

    def close(self):
        self.it.stdin.close()
        self.it.wait(2)
        self.it.stdout.close()


def inside(argv):
    """Runs on the new bus: start sway and the rest, then the command."""
    env, started = os.environ, []
    folder = env["XDG_RUNTIME_DIR"]
    log = open(os.path.join(folder, "log"), "ab")
    x11 = env.get("QWEN_HANDS_HIDDEN_X") == "1"

    def start(*command):
        started.append(subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=log))

    def wait_for(prefix):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            for name in sorted(os.listdir(folder)):
                if name.startswith(prefix) and not name.endswith(".lock"):
                    return name
            time.sleep(0.02)
        raise SystemExit("the hidden desktop did not start; see %s" % log.name)
    try:
        config = os.path.join(folder, "sway.conf")
        with open(config, "w", encoding="utf-8") as f:
            f.write(CONFIG % (env.get("QWEN_HANDS_HIDDEN_SIZE", "1600x1000"),
                              "force" if x11 else "disable"))
        start("sway", "-c", config)
        env["SWAYSOCK"] = os.path.join(folder, wait_for("sway-ipc"))
        env["WAYLAND_DISPLAY"] = wait_for("wayland-")
        if x11:
            # only sway knows which number its X display got
            subprocess.call(["swaymsg", "-q", "exec", "echo $DISPLAY > "
                             + os.path.join(folder, "x-new") + " && mv "
                             + os.path.join(folder, "x-new") + " "
                             + os.path.join(folder, "x-display")],
                            stdout=log, stderr=log)
            with open(os.path.join(folder, wait_for("x-display")),
                      encoding="utf-8") as f:
                env["DISPLAY"] = f.read().strip()
        # programs tell what is in their windows over the same bus
        env["AT_SPI_BUS_ADDRESS"] = env["DBUS_SESSION_BUS_ADDRESS"]
        for registry in ("/usr/lib/at-spi2-registryd",
                         "/usr/libexec/at-spi2-registryd"):
            if os.access(registry, os.X_OK):
                start(registry)
                break
        if env.get("QWEN_HANDS_HIDDEN_VIEW") == "1":
            start(sys.executable, os.path.join(HERE, "qh_view.py"),
                  "--camera", os.path.join(folder, "view.jpg"))
        if env.get("QWEN_HANDS_HIDDEN_FILM"):
            start(sys.executable, os.path.join(HERE, "qh_view.py"),
                  "--camera", env["QWEN_HANDS_HIDDEN_FILM"])
        return subprocess.call(argv)
    finally:
        for p in reversed(started):
            p.terminate()
        for p in started:
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()


def main(argv):
    if argv[:1] == ["--inside"]:
        return inside(argv[1:])
    for name in ("sway", "dbus-run-session"):
        if not shutil.which(name):
            sys.exit("qwen-hands hidden desktop: %s is not installed" % name)
    if not os.access(SEAT, os.X_OK):
        sys.exit("qwen-hands hidden desktop: run hidden/build.sh first")
    env = {k: v for k, v in os.environ.items() if k not in OUTSIDE}
    # sockets have short names, so not in a deep temporary folder
    parent = os.environ.get("XDG_RUNTIME_DIR") or None
    with tempfile.TemporaryDirectory(prefix="qh-hidden-", dir=parent,
                                     ignore_cleanup_errors=True) as folder:
        env.setdefault("QWEN_HANDS_SPEED", "instant")  # nobody watches
        env.update(
            XDG_RUNTIME_DIR=folder, WLR_BACKENDS="headless",
            WLR_LIBINPUT_NO_DEVICES="1", XDG_SESSION_TYPE="wayland",
            WLR_RENDERER=env.get("WLR_RENDERER") or (
                "gles2" if env.get("QWEN_HANDS_HIDDEN_X") == "1"
                else "pixman"),
            QWEN_HANDS_SEAT="1", QWEN_HANDS_NO_CUE="1",
            QT_QPA_PLATFORM="wayland", GDK_BACKEND="wayland",
            QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1", GTK_A11Y="atspi")
        if env.get("QWEN_HANDS_HIDDEN_VIEW") == "1":
            # on the user's own screen; it goes when the picture is gone
            subprocess.Popen(
                [sys.executable, os.path.join(HERE, "qh_view.py"),
                 os.path.join(folder, "view.jpg")], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return subprocess.call(
            ["dbus-run-session", "--", sys.executable,
             os.path.abspath(__file__), "--inside"] + (
                argv or [sys.executable, os.path.join(HERE, "qwen_hands.py")]),
            env=env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
