#!/usr/bin/env python3
"""Does qwen-hands work on this computer? Prints one line per part.

    python3 check.py           looks only: nothing moves, nothing is typed
    python3 check.py --mouse   also moves the pointer to test the mouse
"""

import glob
import os
import shutil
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
    for module, package in (("evdev", "python-evdev"), ("PIL", "python-pillow"),
                            ("numpy", "python-numpy")):
        try:
            __import__(module)
        except ImportError:
            line(False, module, "missing", "install " + package)
    if bad:
        return 1
    import qwen_hands as q
    d = q.desktop()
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
