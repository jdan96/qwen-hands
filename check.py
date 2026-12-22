#!/usr/bin/env python3
"""Does qwen-hands work on this computer? Prints one line per part.

    python3 check.py           looks only: nothing moves, nothing is typed
    python3 check.py --mouse   also moves the pointer to test the mouse
    python3 check.py --ask     Mac: let macOS ask for the missing permissions
"""

import glob
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
bad = 0


def line(ok, name, text, fix=""):
    global bad
    bad += ok is False
    print("%s %-16s %s" % ({True: "ok  ", False: "FAIL", None: "note"}[ok],
                           name, text + (" -> " + fix if fix and ok is not True else "")))


def attempt(name, func, fix="run ./install.sh"):
    start = time.monotonic()
    try:
        text = func()
        line(True, name, "%s (%d ms)" % (text, (time.monotonic() - start) * 1000))
        return True
    except Exception as e:
        line(False, name, str(e) or repr(e), fix)
        return False


def main():
    mac = sys.platform == "darwin"
    for module, package in (("evdev", "python-evdev"), ("PIL", "python-pillow"),
                            ("numpy", "python-numpy"))[1 if mac else 0:]:
        try:
            __import__(module)
        except ImportError:
            line(False, module, "missing", "run ./install.sh" if mac else
                 "install " + package)
    if bad:
        return 1
    import qwen_hands as q
    d = q.desktop()
    if d.name == "macos":
        return mac_main(q, d)
    line(d.name not in ("generic", "gnome") or None, "desktop", d.name)
    line(os.access("/dev/uinput", os.W_OK), "virtual mouse", "/dev/uinput",
         "run ./install.sh, then log out and in")
    readable = [p for p in glob.glob("/dev/input/event*") if os.access(p, os.R_OK)]
    line(bool(readable), "stop watcher", "%d input devices readable" % len(readable),
         "run ./install.sh, then log out and in")

    def screen():
        s = q.Screen(None)
        s.ensure()
        return "%dx%d" % (s.width, s.height)

    def picture():
        s = q.Screen(None)
        s.ensure()
        raw = q.real_grim(0, 0, s.width, s.height)
        w, h, _ = q.ppm_pixels(raw)
        return "%dx%d" % (w, h)

    attempt("screen", screen)
    attempt("picture", picture)
    if d.name == "kde":
        def fast():
            cap = d.helper()
            if cap is None:
                raise RuntimeError("capture/qh-kwin is not built")
            cap.grab(0, 0, 64, 64)
            return "KWin allows it"
        attempt("fast pictures", fast)
    attempt("windows", lambda: "%d open" % len(d.windows()))
    chars = q.layout_char_map({})
    line(bool(chars), "keyboard", "%d characters can be typed" % len(chars),
         "install libxkbcommon")
    popup = q.noctalia_popup() or q.Popup.command()
    line(bool(popup) or None, "popup", "available" if popup else "none",
         "install layer-shell-qt and qt6-declarative")
    line(bool(shutil.which("bwrap")) or None, "run_code sandbox",
         "bwrap" if shutil.which("bwrap") else "missing", "install bubblewrap")
    if "--mouse" in sys.argv and not bad:
        mouse(q, d)
    print("\nAll good." if not bad else "\n%d problem(s) to fix." % bad)
    return 1 if bad else 0


def mac_main(q, d):
    if not os.access(d.path(), os.X_OK):
        line(False, "helper", "capture/qh-mac is not built", "run ./install.sh")
        return 1
    if "--ask" in sys.argv:
        subprocess.run([d.path(), "ask"])
    s = d.status()
    settings = "System Settings > Privacy & Security > "
    print("Permissions belong to the app this runs in: %s" % s["app"])
    for key, pane, use in (
            ("accessibility", "Accessibility", "mouse, keyboard, focus, elements"),
            ("input_monitoring", "Input Monitoring", "sees you take over"),
            ("screen_recording", "Screen & System Audio Recording",
             "pictures, window titles")):
        line(s[key], key.replace("_", " "),
             use + (": allowed" if s[key] else ": NOT allowed"),
             "allow %s in %s%s, then restart it" % (s["app"], settings, pane))
    if s["secure_input"]:
        line(None, "secure input", "an app hides the keyboard from others now "
             "(a password field, or Secure Keyboard Entry in a terminal): "
             "Esc cannot stop the AI and Enter cannot allow it again; moving "
             "the mouse still stops it")
    if s["missing_functions"]:
        line(None, "macOS", "without " + ", ".join(s["missing_functions"]) +
             ": focusing a window by id may not work")

    def screen():
        size = q.Screen(None)
        size.ensure()
        return "%dx%d points, %d display(s)" % (size.width, size.height,
                                                len(d.outputs()))

    def picture():
        size = q.Screen(None)
        size.ensure()
        d.capture(0, 0, 8, 8)  # starts the stream
        start = time.monotonic()
        w, h, _ = q.ppm_pixels(d.capture(0, 0, size.width, size.height, 100000))
        return "%dx%d pixels in %d ms once running" % (
            w, h, (time.monotonic() - start) * 1000)

    def sandbox():
        import tempfile
        import qh_sandbox
        with tempfile.TemporaryDirectory() as work:
            r = qh_sandbox.run("print(6 * 7)", None, [], work, timeout_s=20)
        if r["output"].strip() != "42":
            raise RuntimeError(r["output"])
        return "sandbox-exec"

    attempt("screen", screen)
    if s["screen_recording"]:
        attempt("picture", picture)
    attempt("windows", lambda: "%d open" % len(d.windows()))
    attempt("keyboard", lambda: "%d characters can be typed as keys, the rest "
                                "as text" % len(d.char_map()))
    attempt("run_code sandbox", sandbox)
    if "--mouse" in sys.argv and not bad:
        mac_mouse(q, d)
    print("\nAll good." if not bad else "\n%d problem(s) to fix." % bad)
    return 1 if bad else 0


def mac_mouse(q, d):
    """The pointer goes where it is sent, and the stop watcher sees the
    user's input but not ours."""
    p = subprocess.Popen([d.path(), "watch"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE)
    os.set_blocking(p.stdout.fileno(), False)

    def words(seconds):
        end, data = time.monotonic() + seconds, b""
        while time.monotonic() < end:
            data += p.stdout.read() or b""
            time.sleep(0.05)
        return [w.split()[0] for w in data.decode().splitlines() if w]

    try:
        line("watching" in words(1.5), "stop watcher", "running")
        print("Hands off the mouse for 3 seconds...")
        words(1)
        mouse(q, d)
        ours = [w for w in words(0.5) if w != "watching"]
        line(not ours, "own events", "ignored by the watcher" if not ours else
             "%d seen as yours (or you touched something)" % len(ours))
        print("Now move the mouse, then press Esc (8 seconds)...")
        seen = words(8)
        line("move" in seen, "your mouse", "seen" if "move" in seen else "NOT seen")
        line("esc" in seen, "your Esc key", "seen" if "esc" in seen else "NOT seen")
    finally:
        p.kill()
        p.wait()


def mouse(q, d):
    ctx = q.make_context(None)
    ctx["screen"].ensure()
    q._popup.show(not q.noctalia_popup())
    for x, y in ((0.25, 0.5), (0.75, 0.5), (0.5, 0.5)):
        x, y = int(ctx["screen"].width * x), int(ctx["screen"].height * y)
        ctx["pointer"].glide(x, y, 0.4)
        time.sleep(0.3)
        if hasattr(d, "cursor"):
            cx, cy = d.cursor()
            line(abs(cx - x) <= 2 and abs(cy - y) <= 2, "mouse",
                 "sent %d,%d, pointer at %d,%d" % (x, y, cx, cy))
        else:
            line(None, "mouse", "sent to %d,%d: did the pointer go there?" % (x, y))
    time.sleep(1)
    q._popup.show(False)


if __name__ == "__main__":
    sys.exit(main())
