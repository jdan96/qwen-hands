#!/usr/bin/env python3
"""qwen-hands: MCP server (stdin/stdout, newline-delimited JSON-RPC 2.0).

Piece 1: protocol, coordinates, look, windows/focus/open_app, fake mode.
Piece 2: pointer (move, click). Keyboard and stop pieces come later.

External commands (all optional in QWEN_HANDS_FAKE=FILE mode):
  grim     screenshot (PPM; scaled and encoded with Pillow, no ffmpeg)
  niri     window manager queries/actions
"""

import base64
import io
import json
import math
import os
import queue
import re
import selectors
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from PIL import Image, ImageDraw

MAX_SIDE = int(os.environ.get("QWEN_HANDS_MAX_SIDE", "1280"))  # longest side of a picture, in pixels
PICTURE_FORMAT = os.environ.get("QWEN_HANDS_FORMAT", "jpeg").lower()  # jpeg or png
JPEG_QUALITY = 85  # sharp enough for small digits and text; 2 ms vs 17 ms for PNG
MAX_ENLARGE = 2.0  # never enlarge a picture beyond this factor
SMALL_SIDE = 640  # longest side of a `small` look's picture (16:9 -> 640x360)

# Speed: every delay in the code comes from this table; there are no other
# sleeps.
SPEEDS = ("instant", "fast", "normal", "slow")
SPEED_TABLE = {
    #                       instant   fast     normal    slow
    "glide_ms":      (0,       60,      200,     500),
    "click_gap_ms":  (15,      40,      120,     350),
    "type_delay_ms": (0,       3,       15,      50),
    "settle_ms":     (120,     250,     450,     800),
}
DEFAULT_SPEED = "fast"


SETTLE_STABLE_S = 0.1    # screen unchanged this long after a change = settled
SETTLE_CAP_S = 1.0       # longest wait while the screen keeps changing
SETTLE_SKIP_TOP = 110    # the bar and the qwen-hands bubble animate up there...
SETTLE_BAR_H = 44        # ...the bar is this tall; below it only the bubble's
SETTLE_BUBBLE_HALF_W = 640  # centred band is skipped, so a URL bar still counts
SETTLE_NAV_S = 0.5       # after Return or a click in a browser, a page may start changing this late
SETTLE_NAV_STABLE_S = 0.3  # ...and a first quick change (a pressed link) is not the load yet
SETTLE_BUSY_COUNT = 3     # a tile changing this often...
SETTLE_BUSY_SPAN_S = 0.25  # ...over at least this long animates by itself
SETTLE_GRID = (8, 6)     # settle watches the screen as 8x6 tiles
SETTLE_UNCHANGED_S = 0.35  # "did not change" only after this long without a change
SETTLE_UNCHANGED_CLICK_S = 0.5  # ...after a click or Return, which can act late
SETTLE_NAV_TITLE_STABLE_S = 0.15  # a browser whose title changed: the load began
SHOT_FRESH_S = 1.0       # a settle capture this young, with no action since, serves look()
BROWSER_APPS = ("brave", "chrom", "firefox", "librewolf", "vivaldi", "opera",
                "zen", "edge", "epiphany", "qutebrowser", "floorp", "safari",
                "thebrowser")


def _settle_off(ctx):
    if ctx.get("fake") is not None or "map" not in ctx \
            or os.environ.get("QWEN_HANDS_FIXED_SETTLE"):
        return True
    # KDE and GNOME take a whole-screen picture per capture: too slow to poll
    return desktop().name in ("kde", "gnome") and ctx.get("capture") is None


def _watch_rect(ctx):
    map_ = ctx["map"]
    if map_.rect is None:
        map_.refresh_default()  # no picture yet: the default view
    if map_.rect is None:
        screen = ctx["screen"]
        screen.ensure()
        return (0, 0, screen.width, screen.height)
    return map_.rect


def settle_begin(ctx):
    """Checksum the watched rectangle just before an action, so settle()
    can tell a change that is already over from no change at all. Also
    forgets a page-load flag left by an earlier action. Real mode only."""
    ctx.pop("_nav", None)
    ctx.pop("_base", None)
    if _settle_off(ctx):
        return
    try:
        rect = _watch_rect(ctx)
        ctx["_base"] = (rect, _probe(ctx, rect, store=False))
        ctx["_base_title"] = (focused_window(ctx) or {}).get("title")
    except Exception as e:  # never fail an action because of the watcher
        log("settle baseline failed (%s)" % e)


def _in_browser(ctx):
    win = focused_window(ctx) or {}
    app = str(win.get("app_id") or "").lower()
    return any(b in app for b in BROWSER_APPS)


def settle(ctx, wait_s=None):
    """Wait after an action until the screen has settled (S1).

    Returns True when the screen changed, False when it surely did not
    (compared with the settle_begin() checksum taken before the action),
    None when it cannot tell. ctx["_changed_box"] is then the screen
    rectangle around what changed (None when unknown).

    Real mode watches the last picture's screen rectangle in tiles (minus
    the bar and the bubble). Once the tiles that changed have stayed still
    for SETTLE_STABLE_S, the wait ends. A tile that keeps changing for
    SETTLE_BUSY_SPAN_S (a spinner, a clock, a video) animates by itself
    and is ignored. When nothing changes it ends after the speed's settle
    time, at least SETTLE_UNCHANGED_S with a baseline (SETTLE_NAV_S after a
    click or Return in a browser, where a page load starts late); when the
    screen keeps changing, after SETTLE_CAP_S. Fake mode keeps the fixed
    wait the tests measure; QWEN_HANDS_FIXED_SETTLE=1 forces fixed waits.
    """
    record_delay(ctx, "settle_ms")
    quiet = ms(ctx, "settle_ms") if wait_s is None else wait_s
    nav = ctx.pop("_nav", False) if wait_s is None else False
    base = ctx.pop("_base", None)
    base_title = ctx.pop("_base_title", None)
    ctx["_changed_box"] = None
    if _settle_off(ctx):
        time.sleep(quiet if wait_s is None or ctx.get("fake") is None
                   else min(quiet, 0.05))
        return None
    try:
        rect = _watch_rect(ctx)
        stable = SETTLE_STABLE_S
        browser = nav and _in_browser(ctx)
        if browser:
            quiet = max(quiet, SETTLE_NAV_S)
            stable = SETTLE_NAV_STABLE_S
        start = time.monotonic()
        known = base is not None and base[0] == rect
        if known:  # an animation may start late: be sure before saying "no change"
            quiet = max(quiet, SETTLE_UNCHANGED_CLICK_S if nav
                        else SETTLE_UNCHANGED_S)
        prev = base[1] if known else _probe(ctx, rect)
        n = len(prev)
        first = [None] * n   # when each tile first changed
        last = [None] * n    # when each tile last changed
        count = [0] * n      # how often it changed
        while True:
            cur = _probe(ctx, rect)
            now = time.monotonic()
            if len(cur) != n:  # size changed: compare as one tile
                prev, n = cur, len(cur)
                first, last, count = [now] * n, [now] * n, [1] * n
            for t in range(n):
                if cur[t] != prev[t]:
                    if first[t] is None:
                        first[t] = now
                    last[t], count[t] = now, count[t] + 1
            prev = cur
            # a tile that keeps changing animates on its own (a terminal
            # spinner, a clock, a video): it is not the action's effect
            busy = [count[t] >= SETTLE_BUSY_COUNT and
                    last[t] - first[t] >= SETTLE_BUSY_SPAN_S
                    for t in range(n)]
            moved = [t for t in range(n) if last[t] is not None and not busy[t]]
            if browser and base_title is not None and \
                    (focused_window(ctx) or {}).get("title") != base_title:
                stable = SETTLE_NAV_TITLE_STABLE_S  # the page load began
            if moved and all(now - last[t] >= stable for t in moved):
                ctx["_changed_box"] = _tiles_box(rect, moved, n)
                return True
            if not moved and now - start >= quiet:
                if any(t is not None for t in last):
                    return None  # only self-animating tiles moved: send a picture
                return False if known else None  # nothing happened
            if not any(t is not None for t in last):
                # short sleeps: a change between the probe and the start of
                # the wait would otherwise go unseen until the end
                _wait_for_change(ctx, rect, min(
                    0.1, start + quiet - time.monotonic()))
            if now - start >= max(quiet, SETTLE_CAP_S) + (wait_s or 0):
                ctx["_changed_box"] = _tiles_box(rect, moved, n) if moved else None
                return True  # still moving (a video, a spinner): give up
    except Exception as e:  # never fail an action because of the watcher
        log("settle watch failed (%s); using the fixed wait" % e)
        time.sleep(quiet)
        return None


def _wait_for_change(ctx, rect, seconds):
    """Sleep until the screen below the bar changes or `seconds` pass, with
    the capture helper's damage wait (no polling). Without it: return."""
    cap = ctx.get("capture")
    if cap is None or seconds <= 0.02 or not hasattr(cap, "wait"):
        return
    x, y, w, h = rect
    top = max(0, SETTLE_SKIP_TOP - y)
    if h - top < 20:
        return
    try:
        cap.wait(x, y + top, w, h - top, int(seconds * 1000))
    except Exception as e:
        log("capture helper wait failed (%s)" % e)


def _tile_rects(rect, pw, ph, screen_w=None):
    """The tiles settle watches, as (x0, y0, x1, y1) in the rectangle's own
    pixels: a grid below the bubble's band, plus the parts of that band
    beside the bubble (where a browser's address bar is)."""
    import numpy as np
    x, y = rect[0], rect[1]
    cols, rows = SETTLE_GRID
    top = SETTLE_SKIP_TOP - y
    top = top if 0 < top and ph > top + 20 else 0
    hs = np.linspace(top, ph, rows + 1).astype(int)
    ws = np.linspace(0, pw, cols + 1).astype(int)
    tiles = [(int(ws[c]), int(hs[r]), int(ws[c + 1]), int(hs[r + 1]))
             for r in range(rows) for c in range(cols)]
    band0, band1 = max(0, SETTLE_BAR_H - y), top
    if band1 - band0 >= 4:
        mid = (screen_w or pw) // 2 - x
        left = min(pw, max(0, mid - SETTLE_BUBBLE_HALF_W))
        right = max(0, min(pw, mid + SETTLE_BUBBLE_HALF_W))
        if left >= 16:
            tiles.append((0, band0, left, band1))
        if pw - right >= 16:
            tiles.append((right, band0, pw, band1))
    return tiles


def _tiles_box(rect, moved, n):
    """Screen rectangle around the moved tiles (None when unknown)."""
    x, y, w, h = rect
    try:
        tiles = _tile_rects(rect, w, h, _SCREEN_W[0])
    except ImportError:
        return None
    if len(tiles) != n or not moved:
        return None
    x0 = min(tiles[t][0] for t in moved); y0 = min(tiles[t][1] for t in moved)
    x1 = max(tiles[t][2] for t in moved); y1 = max(tiles[t][3] for t in moved)
    return (x + x0, y + y0, x1 - x0, y1 - y0)


_SCREEN_W = [None]


def ppm_pixels(raw):
    """(width, height, offset of the first pixel) of binary PPM bytes."""
    if raw[:2] != b"P6":
        raise ValueError("not a PPM")
    fields, i = [], 2
    while len(fields) < 3:
        while raw[i:i + 1].isspace():
            i += 1
        if raw[i:i + 1] == b"#":
            i = raw.index(b"\n", i) + 1
            continue
        j = i
        while not raw[j:j + 1].isspace():
            j += 1
        fields.append(int(raw[i:j]))
        i = j
    return fields[0], fields[1], i + 1


def _probe(ctx, rect, store=True):
    """Checksums of a screen rectangle, one per settle tile (_tile_rects).
    One capture of the whole rectangle, kept in ctx["_shot"] so the look
    that follows a settle reuses it instead of capturing again."""
    import zlib
    x, y, w, h = rect
    raw = capture(ctx, x, y, w, h)
    if store:
        ctx["_shot"] = (tuple(rect), raw, time.monotonic(),
                        ctx.get("_acts", 0))
    try:
        pw, ph, off = ppm_pixels(raw)
        import numpy as np
    except (ValueError, IndexError, ImportError):
        return (zlib.crc32(raw),)
    screen = ctx.get("screen")
    _SCREEN_W[0] = getattr(screen, "width", None) or None
    a = np.frombuffer(raw, dtype=np.uint8, count=pw * ph * 3,
                      offset=off).reshape(ph, pw * 3)
    return tuple(zlib.crc32(np.ascontiguousarray(a[y0:y1, x0 * 3:x1 * 3]))
                 for x0, y0, x1, y1 in _tile_rects(rect, pw, ph, _SCREEN_W[0]))


def take_shot(ctx, rect):
    """The settle capture of `rect` if it is fresh and nothing acted since."""
    shot = ctx.pop("_shot", None)
    if getattr(ctx.get("capture"), "fine", False):
        return None  # a Retina display has more pixels than settle looked at
    if shot and shot[0] == tuple(rect) and shot[3] == ctx.get("_acts", 0) \
            and time.monotonic() - shot[2] < SHOT_FRESH_S:
        return shot[1]
    return None


def capture(ctx, x, y, w, h, side=None):
    """PPM (real) or PNG (fake) bytes of a screen rectangle: the persistent
    capture helper when it runs, grim otherwise. `side` asks a "fine" helper
    (macOS) for all the pixels of a Retina display, scaled down to that
    longest side; without it a picture has one pixel per screen pixel."""
    fake = ctx.get("fake")
    if fake:
        return fake.grim(x, y, w, h)
    cap = ctx.get("capture")
    if getattr(cap, "fine", False):
        return cap.grab_ppm(x, y, w, h, side)  # there is nothing to fall back to
    if cap is not None:
        try:
            return cap.grab_ppm(x, y, w, h)
        except Exception as e:
            log("capture helper failed (%s); using grim" % e)
            ctx["capture"] = None
    return real_grim(x, y, w, h)


def finish(ctx, look_after, text, may_skip=True):
    """The end of an acting tool: with look_after, wait for the screen and
    return a picture, or a short text when the screen surely did not change;
    without, return `text`. look_after "small" sends a small picture;
    "changed" sends only the part of the screen that changed."""
    if not look_after:
        return {"content": [{"type": "text", "text": text}]}
    changed = settle(ctx)
    if changed is False and may_skip and not ctx.get("stopped"):
        return {"content": [{"type": "text", "text": text +
                             " The screen below the top bar did not change, "
                             "so no picture was sent (call look to check)."}]}
    if ctx.pop("_auto_crop", False):
        ctx["map"].refresh_default()  # an automatic crop is not a zoom to keep
    if look_after == "changed":
        box = ctx.get("_changed_box") if changed else None
        if box and ctx.get("screen") is not None:
            sw, sh = ctx["screen"].width, ctx["screen"].height
            pad = CHANGED_PAD
            x0, y0 = max(0, box[0] - pad), max(0, box[1] - pad)
            x1 = min(sw, box[0] + box[2] + pad)
            y1 = min(sh, box[1] + box[3] + pad)
            if (x1 - x0) * (y1 - y0) <= CHANGED_MAX_SHARE * sw * sh:
                ctx["_look_rect"] = (x0, y0, x1 - x0, y1 - y0)
                ctx["_auto_crop"] = True
                result = tool_look({}, ctx)
                if not result.get("isError"):
                    result["content"][-1]["text"] = (
                        "Only the part that changed is shown; look() shows "
                        "the whole screen. " + result["content"][-1]["text"])
                return result
        return tool_look({}, ctx)
    return tool_look({"small": True} if look_after == "small" else {}, ctx)


CHANGED_PAD = 48          # screen pixels around the changed tiles
CHANGED_MAX_SHARE = 0.5   # a bigger change sends the whole picture


def look_after_arg(args):
    """args["look_after"]: True (default), False, "small" or "changed";
    else None."""
    value = args.get("look_after", True)
    if isinstance(value, bool) or value in ("small", "changed"):
        return value
    return None


LOOK_AFTER_ERROR = 'look_after must be true, false, "small" or "changed".'


def ms(ctx, key):
    """Delay for `key` at the context's speed, in seconds.

    QWEN_HANDS_GLIDE_MS sets the mouse glide time at every speed (e.g. 250
    for a demo recording where the movement should be seen)."""
    if key == "glide_ms" and os.environ.get("QWEN_HANDS_GLIDE_MS"):
        try:
            return max(0.0, float(os.environ["QWEN_HANDS_GLIDE_MS"])) / 1000
        except ValueError:
            pass
    return SPEED_TABLE[key][SPEEDS.index(ctx.get('speed', DEFAULT_SPEED))] / 1000


# The speed lives as one word in this file; QWEN_HANDS_SPEED overrides it.
SPEED_FILE = os.path.join(os.path.expanduser("~"), ".config", "qwen-hands",
                          "speed")


def log(msg):
    """Log to stderr; stdout carries only protocol messages."""
    sys.stderr.write("qwen-hands: %s\n" % msg)
    sys.stderr.flush()


def speed_file_mtime(path):
    """The file's mtime, or None when it does not exist / cannot be read."""
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def read_speed_word(path):
    """The one word in the speed file, stripped; None when unreadable."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    except (OSError, UnicodeDecodeError):  # garbage bytes count as unreadable
        return None


def check_speed_word(word, source):
    """A valid speed word, or None (with a note on stderr) when invalid."""
    if word is None:
        return None
    if word not in SPEEDS:
        log("invalid speed %r in %s; using %r" % (word, source, DEFAULT_SPEED))
        return None
    return word


def resolve_speed():
    """The current speed: env QWEN_HANDS_SPEED > speed file > default.

    A missing or unreadable file means the default. An invalid word is
    logged and falls back to the default. When the env variable is set
    it always wins, even when its value is invalid: then the default is
    used and the file is not consulted.
    """
    env = os.environ.get("QWEN_HANDS_SPEED")
    if env is not None:
        word = check_speed_word(env.strip() or None, "QWEN_HANDS_SPEED")
        return word if word is not None else DEFAULT_SPEED
    word = check_speed_word(read_speed_word(SPEED_FILE), "speed file")
    return word if word is not None else DEFAULT_SPEED


def refresh_speed(ctx):
    """Once per tool call: re-read the speed file when its mtime changed.

    No thread, no watcher: the mtime is checked here and the file is
    only re-read when it changed. The env override, when set, always
    wins and the file is never consulted.
    """
    if os.environ.get("QWEN_HANDS_SPEED") is not None:
        return  # env wins; file changes are irrelevant
    mtime = speed_file_mtime(SPEED_FILE)
    if mtime == ctx.get("_speed_mtime"):
        return
    ctx["_speed_mtime"] = mtime
    ctx["speed"] = resolve_speed()


def write_speed_file(word):
    """Save `word` to the speed file (creating parent dirs); return mtime."""
    os.makedirs(os.path.dirname(SPEED_FILE), exist_ok=True)
    with open(SPEED_FILE, "w", encoding="utf-8") as f:
        f.write(word + "\n")
    return speed_file_mtime(SPEED_FILE)


def record_delay(ctx, key):
    """Record the delay a tool call waits for, in fake mode only.

    Tests assert per-speed values from these events. Real mode has no
    fake, and some unit tests call tools with a bare ctx: guard both.
    """
    fake = ctx.get("fake")
    if fake is None:
        return
    fake.record("delay", key=key,
                ms=SPEED_TABLE[key][SPEEDS.index(ctx.get("speed",
                                                               DEFAULT_SPEED))])


FOCUSED_APPS = ("qwen-hands", "qwen_hands.py")


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def is_focused_app(app_id):
    a = (app_id or "").strip()
    return any(a == name for name in FOCUSED_APPS)


def err_result(message):
    """A normal tool result with isError: true (never a protocol error)."""
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


# The exact message every tool returns while the user has taken over.
STOP_MESSAGE = ("The user took over. Do nothing more. End your turn and "
                "say where you stopped.")


def num(value, name):
    """Accept ints and integral floats; reject everything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("%s must be a number" % name)
    return value


def int_num(value, name):
    v = num(value, name)
    if not float(v).is_integer():
        raise ValueError("%s must be an integer" % name)
    return int(v)


# --------------------------------------------------------------------------
# elements: the focused window's buttons, fields and menus
# --------------------------------------------------------------------------

# Roles worth offering for a click; anything else is noise.
ELEMENT_ROLES = ("push button", "check box", "radio button", "toggle button",
                 "menu item", "entry", "password text", "combo box", "menu",
                 "list item", "tab", "slider", "spin button")

MAX_ELEMENTS = 100  # the listing and the AT-SPI walk both stop here


def load_fake_elements():
    """Read the QWEN_HANDS_FAKE_ELEMENTS fixture; return (elements, error).

    The fixture is a JSON array of objects with the keys role, name, x, y,
    width, height (screen pixels; the last four are integers). Exactly one
    of the two return values is None; the error message is ready for
    err_result.
    """
    path = os.environ.get("QWEN_HANDS_FAKE_ELEMENTS")
    if not path:
        return None, ("no element fixture: set QWEN_HANDS_FAKE_ELEMENTS to "
                      "a JSON file of elements.")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        return None, ("cannot read element fixture %s (%s)."
                      % (path, e.strerror or e))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "element fixture %s is not valid JSON." % path
    if not isinstance(data, list):
        return None, ("element fixture %s must hold a JSON array of "
                      "elements." % path)
    elements = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            return None, ("element fixture %s: element %d is not an "
                          "object." % (path, i))
        try:
            elements.append({
                "role": str(item["role"]),
                "name": str(item["name"]),
                "x": int_num(item["x"], "x"),
                "y": int_num(item["y"], "y"),
                "width": int_num(item["width"], "width"),
                "height": int_num(item["height"], "height"),
            })
        except (KeyError, TypeError, ValueError) as e:
            return None, ("element fixture %s: element %d is bad (%s)."
                          % (path, i, e))
    return elements, None


def real_elements(ctx):
    """Walk the focused window over AT-SPI; (elements, error), one None.

    Defensive and lazy: gi/Atspi are imported here only, so importing
    this module never fails without them. Budgets keep a hung or huge
    toolkit from stalling the server.
    """
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except Exception as e:
        return None, "AT-SPI not available: %s." % e
    try:
        win = focused_window(ctx)
        if win is None:
            return None, "no focused window; focus one and try again."
        # AT-SPI reports window-relative coords on Wayland: shift every
        # element by the window's screen origin so boxes are real pixels
        ox, oy, win_err = window_origin(ctx, win)
        if win_err:
            return None, win_err
        desktop = Atspi.get_desktop(0)
        app = None
        for i in range(desktop.get_child_count()):
            candidate = desktop.get_child_at_index(i)
            if candidate is None:
                continue
            try:
                # match by process id (niri gives it); fall back to the name,
                # where "kwrite" must match the app id "org.kde.kwrite"
                pid = win.get("pid")
                name = (candidate.get_name() or "").lower()
                app_id = (win.get("app_id") or "").lower()
                if (pid and candidate.get_process_id() == pid) or \
                        (name and (name == app_id or
                                   app_id.endswith("." + name))):
                    app = candidate
                    break
            except Exception:
                continue
        if app is None:
            return None, ("no AT-SPI application matches the focused "
                          "window; is the toolkit accessibility-aware?")
        elements = []
        # breadth-first walk: at most 1000 nodes, at most depth 32
        queue = [(app, 0)]
        visited = 0
        while queue and visited < 1000 and len(elements) < MAX_ELEMENTS:
            node, depth = queue.pop(0)
            if node is None or depth > 32:
                continue
            visited += 1
            try:
                # states decide collection only, never descent: KDE
                # containers (the KWrite toolbar) often report no SHOWING
                # while their visible children do, so pruning hidden
                # nodes here would hide the targets inside them
                states = node.get_state_set()
                showing = (states is not None
                           and states.contains(Atspi.StateType.SHOWING)
                           and states.contains(Atspi.StateType.SENSITIVE))
                if showing:
                    role = node.get_role_name()
                    if role in ELEMENT_ROLES:
                        comp = node.get_component_iface()
                        if comp is not None:
                            extents = comp.get_extents(
                                Atspi.CoordType.SCREEN)
                            name = (node.get_name() or "")[:200]
                            elements.append({
                                "role": role,
                                "name": name,
                                "x": int(extents.x) + ox,
                                "y": int(extents.y) + oy,
                                "width": int(extents.width),
                                "height": int(extents.height),
                            })
                for i in range(node.get_child_count()):
                    queue.append((node.get_child_at_index(i), depth + 1))
            except Exception:
                continue  # one bad accessible must not stop the walk
        return elements, None
    except Exception as e:
        return None, "AT-SPI not available: %s." % e


def mac_elements():
    """The same from a Mac's own accessibility tree, with the same role
    names and with boxes in screen coordinates."""
    try:
        return desktop().elements(MAX_ELEMENTS), None
    except (OSError, RuntimeError) as e:
        return None, "accessibility not available: %s." % e


def find_elements(ctx):
    """The focused window's elements; (elements, error), one is None."""
    if ctx.get("fake") is not None:
        return load_fake_elements()
    elements, error = mac_elements() if desktop().name == "macos" \
        else real_elements(ctx)
    if not error:
        ctx["_elements"] = (time.monotonic(), ctx.get("_acts", 0), elements)
    return elements, error


def find_element(ctx, name):
    """The element named `name` (the first match); (element, error).
    Reuses the list read by the last elements() or look(marks=True) when it
    is under 3 s old and at most this one action ran since."""
    cached = ctx.get("_elements")
    if cached and time.monotonic() - cached[0] < 3 and \
            ctx.get("_acts", 0) - cached[1] <= 1:
        elements, error = cached[2], None
    else:
        elements, error = find_elements(ctx)
    if error:
        return None, error
    for el in elements:
        if el["name"] == name:
            return el, None
    return None, ("no element named \"%s\"; call elements() first to "
                  "list them." % name)


# --------------------------------------------------------------------------
# fake mode
# --------------------------------------------------------------------------

class Fake:
    """QWEN_HANDS_FAKE=FILE: log every external action as one JSON line.

    QWEN_HANDS_FAKE_IMAGE (optional): path of the picture `look` returns.
    """

    def __init__(self, path):
        self.path = path
        # outputs / windows / focused-window fixtures, for tests.
        # `niri msg -j outputs` is an object keyed by output name, e.g.
        # {"DP-5": {"logical": {"x":0, "y":0, "width":2560, "height":1440}}}
        self.outputs = {"fake-output": {"logical": {"x": 0, "y": 0,
                                                    "width": 1920,
                                                    "height": 1080}}}
        self.windows = [
            {"id": 11, "app_id": "org.example.Terminal",
             "title": "Terminal", "is_focused": True},
            {"id": 12, "app_id": "firefox", "title": "Mozilla Firefox",
             "is_focused": False},
        ]
        self.image_path = os.environ.get("QWEN_HANDS_FAKE_IMAGE")
        # fake clipboard (mime -> bytes) and the picture each window's
        # screenshot-window puts on it, for tests
        self._clipboard = {}
        self.window_shots = {}
        # fixed picture size for a fake capture: 640x480, or the image file's
        self.fake_size = (640, 480)
        if self.image_path:
            try:
                self.fake_size = png_size(self.image_path) or self.fake_size
            except OSError:
                pass

    def record(self, kind, **fields):
        rec = {"kind": kind}
        rec.update(fields)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def niri(self, *args):
        """`niri msg ...` -> recorded; result parsed from stdout JSON if any."""
        self.record("niri", args=list(args))
        if len(args) >= 3 and args[0] == "msg" and args[1] == "action" \
                and "screenshot-window" in args:
            # the shot for this window lands on the fake clipboard
            if "--id" in args:
                try:
                    wid = int(args[args.index("--id") + 1])
                except (ValueError, IndexError):
                    wid = None
            else:
                focused = [w for w in self.windows if w.get("is_focused")]
                wid = focused[0].get("id") if focused else None
            self._clipboard["image/png"] = self.window_shots.get(wid)
            return ""
        if len(args) >= 3 and args[0] == "msg" and args[1] == "-j":
            topic = args[2]
            if topic == "outputs":
                return json.dumps(self.outputs)
            if topic == "windows":
                return json.dumps(self.windows)
            if topic == "focused-window":
                focused = [w for w in self.windows if w.get("is_focused")]
                return json.dumps(focused[0] if focused else None)
        return ""

    def clip_get(self, mime):
        return self._clipboard.get(mime)

    def clip_set(self, mime, data):
        if data is None:
            self._clipboard.pop(mime, None)
        else:
            self._clipboard[mime] = data

    def grim(self, x, y, w, h):
        self.record("grim", x=x, y=y, w=w, h=h)
        # behave like grim -g: return only the asked rectangle
        if self.image_path and os.path.exists(self.image_path):
            with Image.open(self.image_path) as im:
                # the fake picture stands for the whole fake screen
                lg = next(iter(self.outputs.values()))["logical"]
                if im.size != (lg["width"], lg["height"]):
                    im = im.convert("RGB").resize((lg["width"], lg["height"]))
                iw, ih = im.size
                box = (min(max(0, x), iw - 1), min(max(0, y), ih - 1))
                box += (min(iw, max(box[0] + 1, x + w)),
                        min(ih, max(box[1] + 1, y + h)))
                buf = io.BytesIO()
                im.convert("RGB").crop(box).save(buf, "PNG", compress_level=1)
                return buf.getvalue()
        return png_bytes_from_size(max(1, w), max(1, h))

    def spawn(self, argv):
        self.record("spawn", argv=argv)

    def wtype(self, argv):
        self.record("wtype", argv=argv)

    def run_detached(self, argv):
        self.record("run-detached", argv=argv)


def png_size(path):
    """(width, height) from a PNG IHDR, without any image library."""
    with open(path, "rb") as f:
        head = f.read(24)
    if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n" \
            and head[12:16] == b"IHDR":
        import struct
        w, h = struct.unpack(">II", head[16:24])
        return (w, h)
    return None


def png_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def png_bytes_from_size(w, h):
    """Minimal valid 1-bit PNG of the given size (black), stdlib only."""
    import struct
    import zlib

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x00" * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def scale_image(raw, cap=None):
    """Scale raw image bytes (PPM or PNG) and encode as PNG.

    Longest side at most `cap` (MAX_SIDE by default; SMALL_SIDE for a
    `small` look). Whole integer downscale factors use Pillow `reduce`,
    anything else `resize` BILINEAR; pictures smaller than cap /
    MAX_ENLARGE are enlarged, never beyond MAX_ENLARGE.
    Returns (png_bytes, width, height).
    """
    if cap is None:
        cap = MAX_SIDE
    img = Image.open(io.BytesIO(raw))
    src_w, src_h = img.size
    longest = max(src_w, src_h)
    if longest > cap:
        factor = longest / float(cap)
        whole = int(round(factor))
        if whole >= 2 and abs(factor - whole) < 1e-6:
            img = img.reduce(whole)
        else:
            tw = max(1, int(round(src_w / factor)))
            th = max(1, int(round(src_h / factor)))
            img = img.resize((tw, th), Image.BILINEAR)
    elif longest < cap / MAX_ENLARGE:
        target = min(cap, int(longest * MAX_ENLARGE))
        scale = target / float(longest)
        tw = max(1, int(round(src_w * scale)))
        th = max(1, int(round(src_h * scale)))
        img = img.resize((tw, th), Image.BILINEAR)
    out_w, out_h = img.size
    return encode_picture(img), out_w, out_h


def encode_picture(img):
    """Encode a Pillow image for the model: JPEG (default) or PNG."""
    buf = io.BytesIO()
    if PICTURE_FORMAT == "png":
        img.save(buf, format="PNG", compress_level=1)
    else:
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def picture_mime(data):
    return "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"


# --------------------------------------------------------------------------
# real mode: external commands
# --------------------------------------------------------------------------

def desktop():
    """The desktop backend (qh_desktop): niri, sway, hyprland, x11, kde,
    gnome, macos or generic, picked once from the session."""
    import qh_desktop
    return qh_desktop.current()


def desktop_msg(d, args):
    """Answer a `niri msg ...` query from another desktop's backend, in
    niri's JSON shape, so the rest of the server does not care."""
    args = list(args)
    if args[:2] == ["msg", "-j"] and len(args) == 3:
        query = {"outputs": d.outputs, "windows": d.windows,
                 "focused-window": d.focused_window,
                 "keyboard-layouts": d.keyboard_layouts}.get(args[2])
        if query is not None:
            return json.dumps(query())
    if args[:3] == ["msg", "action", "focus-window"] and "--id" in args:
        d.focus(int(args[args.index("--id") + 1]))
        return ""
    raise RuntimeError("%s is not available on this desktop (%s)"
                       % (" ".join(args[1:3]), d.name))


def real_niri(*args):
    """Run `niri msg ...` (or the whole argv when not starting with msg).
    On other desktops the backend answers in niri's shape."""
    d = desktop()
    if d.name != "niri":
        return desktop_msg(d, args)
    cmd = ["niri"] + list(args)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if p.returncode != 0:
        raise RuntimeError("niri failed: %s" % (p.stderr or p.stdout).strip())
    return p.stdout


def real_grim(x, y, w, h):
    """grim -t ppm -g 'x,y WxH' -  -> PPM bytes (other desktops: their
    backend's capture, also PPM)."""
    d = desktop()
    if d.name != "niri":
        return d.capture(x, y, w, h)
    geo = "%d,%d %dx%d" % (x, y, w, h)
    p = subprocess.run(["grim", "-t", "ppm", "-g", geo, "-"],
                       capture_output=True, timeout=15)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("grim failed: %s" % p.stderr.decode(errors="replace").strip())
    return p.stdout


def real_clipboard_get(mime):
    """Clipboard bytes of type `mime`, or None when it holds none."""
    try:
        p = subprocess.run(["wl-paste", "--type", mime],
                           capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0 or not p.stdout:
        return None
    return p.stdout


def real_clipboard_set(mime, data):
    """Put `data` on the clipboard as `mime`; best effort, never raises."""
    try:
        subprocess.run(["wl-copy", "--type", mime], input=data,
                       capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def real_spawn(argv):
    """Start a program detached: through niri (niri msg action spawn), or
    directly on other desktops. Raises when it cannot be started."""
    if desktop().name == "macos":
        desktop().spawn(argv)
        return
    if desktop().name != "niri":
        if shutil.which(argv[0]) is None and not os.path.exists(argv[0]):
            raise RuntimeError("%s is not installed" % argv[0])
        subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return
    p = subprocess.run(["niri", "msg", "action", "spawn", "--"] + argv,
                       capture_output=True, text=True, timeout=10)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip() or "niri refused")


def real_wtype(argv):
    """Run a fully built `wtype ...` argv; non-zero exit is an error. On a
    desktop without wtype (X11, KDE, GNOME) its backend's typing command
    does the same, or it fails saying why."""
    d = desktop()
    if d.name == "macos":
        d.wtype(argv)
        return
    if d.name not in ("niri", "sway", "hyprland", "generic"):
        argv = translate_wtype(d, argv)
    p = subprocess.run(argv, capture_output=True, text=True,
                       timeout=10 + 0.1 * sum(len(a) for a in argv))
    if p.returncode != 0:
        raise RuntimeError("wtype failed: %s" % (p.stderr or p.stdout).strip())


def translate_wtype(d, argv):
    """A wtype argv as the backend's own typing command."""
    if "--" in argv:
        new = d.type_command(argv[argv.index("--") + 1])
    elif "-k" in argv:
        mods = [argv[i + 1] for i, a in enumerate(argv) if a == "-M"]
        mods = ["super" if m == "logo" else m for m in mods]
        new = d.key_command(mods, argv[argv.index("-k") + 1])
    else:
        new = None
    if new is None:
        raise RuntimeError("this desktop (%s) has no typing tool for that "
                           "(characters outside the keyboard layout, or an "
                           "unknown key name)" % d.name)
    return new


def real_run_detached(argv):
    subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


# --------------------------------------------------------------------------
# coordinate mapping
# --------------------------------------------------------------------------

def primary_output_name():
    """Name of the output at logical (0,0), the one Screen measures."""
    try:
        out = json.loads(real_niri("msg", "-j", "outputs"))
    except Exception:
        return None
    entries = list(out.items()) if isinstance(out, dict) else \
        [(e.get("name"), e) for e in out]
    for key, entry in entries:
        logical = (entry or {}).get("logical") or {}
        if logical.get("x") == 0 and logical.get("y") == 0:
            return (entry or {}).get("name") or key
    return entries[0][0] if entries else None


class Screen:
    """Logical screen size from `niri msg -j outputs`."""

    def __init__(self, fake):
        self.fake = fake
        self.width = 0
        self.height = 0

    def ensure(self):
        # a Mac's main display changes when a laptop is docked: ask each time
        if self.width and self.height and \
                (self.fake or desktop().name != "macos"):
            return
        out = json.loads(self.fake.niri("msg", "-j", "outputs")
                         if self.fake else real_niri("msg", "-j", "outputs"))
        if not out:
            raise RuntimeError("niri reported no outputs")
        # `niri msg -j outputs` is an object keyed by output name, e.g.
        # {"DP-5": {..., "logical": {"x":0, "y":0, "width":2560, ...}}};
        # take the output at logical (0,0) (the primary), else the first.
        entries = list(out.values()) if isinstance(out, dict) else list(out)
        chosen = entries[0]
        for entry in entries:
            logical = entry.get("logical") or {}
            if logical.get("x") == 0 and logical.get("y") == 0:
                chosen = entry
                break
        logical = chosen.get("logical") or {}
        w = int(logical.get("width") or 0)
        h = int(logical.get("height") or 0)
        if not (w > 0 and h > 0):
            mode = chosen.get("current_mode") or {}
            w = int(mode.get("width") or 0)
            h = int(mode.get("height") or 0)
        if not (w > 0 and h > 0):
            raise RuntimeError("niri outputs has no usable size")
        self.width, self.height = w, h


class Map:
    """Pixel of the last picture -> pixel of the screen.

    Keeps the picture's screen rectangle (x, y, w, h) and its scaled size
    (img_w, img_h). Before the first picture: whole screen scaled to
    MAX_SIDE.
    """

    def __init__(self, screen, fake):
        self.screen = screen
        self.fake = fake
        self.rect = None   # screen rectangle of the last picture
        self.img_w = 0     # scaled picture width in pixels
        self.img_h = 0     # scaled picture height in pixels

    def describe(self):
        if self.rect is None:
            return "whole screen %dx%d scaled to %d" % (
                self.screen.width, self.screen.height, MAX_SIDE)
        x, y, w, h = self.rect
        return "picture %dx%d at screen (%d,%d)+%dx%d" % (
            self.img_w, self.img_h, x, y, w, h)

    def refresh_default(self):
        """Whole screen scaled to MAX_SIDE, as the pre-first-picture map."""
        self.screen.ensure()
        scale = min(MAX_SIDE / float(max(self.screen.width,
                                         self.screen.height)), 2.0)
        self.rect = (0, 0, self.screen.width, self.screen.height)
        self.img_w = max(1, int(round(self.screen.width * scale)))
        self.img_h = max(1, int(round(self.screen.height * scale)))

    def to_screen(self, x, y):
        """Picture pixel -> screen pixel, as ints."""
        if self.rect is None:
            self.refresh_default()
        x = num(x, "x")
        y = num(y, "y")
        rx, ry, rw, rh = self.rect
        sx = rx + x * rw / float(self.img_w)
        sy = ry + y * rh / float(self.img_h)
        return int(round(sx)), int(round(sy))

    def check(self, x, y):
        """Validate against the current picture; name its size on failure."""
        if self.rect is None:
            self.refresh_default()
        x = num(x, "x")
        y = num(y, "y")
        if not (0 <= x < self.img_w and 0 <= y < self.img_h):
            raise ValueError(
                "(%g, %g) is outside the picture; it is %dx%d pixels"
                % (x, y, self.img_w, self.img_h))
        sx, sy = self.to_screen(x, y)
        # Rounding a picture coordinate near the edge can land one pixel
        # past the picture's screen rectangle; keep clicks inside it.
        # (to_screen() itself must stay unclamped: look(region=...) uses
        # it with x2 == img_w to reach the rectangle's outer edge.)
        rx, ry, rw, rh = self.rect
        return (min(max(sx, rx), rx + rw - 1),
                min(max(sy, ry), ry + rh - 1))

    def set_picture(self, screen_rect, img_w, img_h):
        self.rect = tuple(screen_rect)
        self.img_w = max(1, int(img_w))
        self.img_h = max(1, int(img_h))


# --------------------------------------------------------------------------
# pointer
# --------------------------------------------------------------------------

POINTER_BUTTONS = ("left", "right", "middle")
GLIDE_STEP_S = 0.008  # one glide step, in seconds (~8 ms)
GLIDE_MIN_STEPS = 10  # SPEC: a drag glide has at least 10 steps


class Pointer:
    """The virtual pointer: one evdev UInput device, made when first needed.

    In fake mode (QWEN_HANDS_FAKE=FILE) no device is ever created: every
    move is recorded as a `pointer` {x, y} event and every press or
    release as a `button` {button, down} event.
    """

    ENTER, TAB = 28, 15  # what key_code() takes for these two keys

    def __init__(self, ctx):
        self.ctx = ctx
        self.fake = ctx["fake"]
        self.evdev = None  # evdev module, imported only for real use
        self.ui = None     # evdev.UInput, created lazily by ensure()
        self.x = None      # last known pointer position, screen pixels
        self.y = None
        self._ensure_lock = threading.Lock()

    def ensure(self):
        """Create the UInput device on first real use (never in fake mode).
        A call during the start-up warm-up waits for it on the lock."""
        if self.fake or self.ui is not None:
            return
        with self._ensure_lock:  # the start-up warm-up may be creating it now
            if self.ui is None:
                self._create()

    def warm_up(self):
        """Real mode: create the device in the background at server start, so
        the first move does not wait 0.5 s for the compositor."""
        if self.fake:
            return
        def run():
            try:
                self.ensure()
            except Exception as e:  # the first real call reports it properly
                log("pointer warm-up failed: %s" % e)
        threading.Thread(target=run, daemon=True).start()

    def _create(self):
        import evdev
        self.evdev = evdev
        screen = self.ctx["screen"]
        screen.ensure()

        def abs_code(code, maximum):
            info = evdev.AbsInfo(value=0, min=0, max=maximum,
                                 fuzz=0, flat=0, resolution=0)
            return (code, info)

        ui = evdev.UInput({
            evdev.ecodes.EV_ABS: [abs_code(evdev.ecodes.ABS_X, screen.width - 1),
                           abs_code(evdev.ecodes.ABS_Y, screen.height - 1)],
            evdev.ecodes.EV_KEY: [evdev.ecodes.BTN_LEFT, evdev.ecodes.BTN_RIGHT,
                           evdev.ecodes.BTN_MIDDLE] + sorted(
                {getattr(evdev.ecodes, "KEY_" + k) for k in
                 set(UINPUT_KEY_NAMES.values())} | set(range(1, 249))),
            evdev.ecodes.EV_REL: [evdev.ecodes.REL_WHEEL],
        }, name="qwen-hands")
        time.sleep(0.5)  # let the compositor pick up the new device, or the first moves are lost
        self.ui = ui  # only now: ensure() callers wait on the lock until here

    def move(self, x, y):
        """Move to a screen pixel; record it in fake mode."""
        self.ensure()
        x, y = int(round(x)), int(round(y))
        self.x, self.y = x, y
        if self.ui is None:
            self.fake.record("pointer", x=x, y=y)
            return
        self.ui.write(self.evdev.ecodes.EV_ABS, self.evdev.ecodes.ABS_X, x)
        self.ui.write(self.evdev.ecodes.EV_ABS, self.evdev.ecodes.ABS_Y, y)
        self.ui.syn()

    def button(self, name, down):
        """Press (`down` true) or release a button by name; fake-mode only
        records. Real presses need the evdev codes, resolved lazily."""
        self.ensure()
        if name not in POINTER_BUTTONS:
            raise ValueError("button must be one of %s"
                             % ", ".join(POINTER_BUTTONS))
        if self.ui is None:
            self.fake.record("button", button=name, down=bool(down))
            return
        code = getattr(self.evdev.ecodes, "BTN_%s" % name.upper())
        self.ui.write(self.evdev.ecodes.EV_KEY, code, 1 if down else 0)
        self.ui.syn()

    def key(self, key_name, down):
        """Press or release a keyboard key (an evdev KEY_* name), real mode."""
        self.ensure()
        code = getattr(self.evdev.ecodes, key_name)
        self.ui.write(self.evdev.ecodes.EV_KEY, code, 1 if down else 0)
        self.ui.syn()

    def key_code(self, code, down):
        """Press or release a key by its evdev number, real mode."""
        self.ensure()
        self.ui.write(self.evdev.ecodes.EV_KEY, code, 1 if down else 0)
        self.ui.syn()

    def press(self, name):
        self.button(name, True)

    def release(self, name):
        self.button(name, False)

    def wheel(self, notches):
        """Scroll: positive notches up, negative down."""
        self.ensure()
        if self.ui is None:
            self.fake.record("wheel", notches=int(notches))
            return
        self.ui.write(self.evdev.ecodes.EV_REL, self.evdev.ecodes.REL_WHEEL,
                            int(notches))
        self.ui.syn()

    def glide(self, x, y, duration):
        """Move to (x, y) along a straight line in ~8 ms steps, easing out.

        `duration` is the total glide time in seconds (from the speed
        table). Without a known start position, or with no time to glide,
        it moves straight there.
        """
        if self.ctx.get("stopped"):
            return
        if duration <= 0 or self.x is None or self.y is None:
            self.move(x, y)
            return
        record_delay(self.ctx, "glide_ms")
        x0, y0 = self.x, self.y
        # at least 10 steps (SPEC), even at the fastest speed; the step
        # interval shrinks so the glide still lasts about `duration`
        steps = max(GLIDE_MIN_STEPS, int(round(duration / GLIDE_STEP_S)))
        step_s = duration / steps
        for i in range(1, steps):
            if self.ctx.get("stopped"):
                return  # stop interrupts the glide; no landing move
            t = i / float(steps)
            eased = 1 - (1 - t) ** 2  # ease-out: fast start, slow end
            self.move(x0 + (x - x0) * eased, y0 + (y - y0) * eased)
            time.sleep(step_s)
        self.move(x, y)  # land exactly on target


class MacPointer(Pointer):
    """The same on a Mac: events made by capture/qh-mac (real mode only)."""

    ENTER, TAB = 36, 48  # macOS virtual key codes

    def __init__(self, ctx):
        super().__init__(ctx)
        self.down = None  # the button held now

    def warm_up(self):
        """Nothing to create: the helper starts with the first action, so an
        idle server on a Mac is only this process."""

    def _create(self):
        self.ui = desktop()

    def move(self, x, y):
        self.ensure()
        self.x, self.y = int(round(x)), int(round(y))
        self.ui.do("move %d %d" % (self.x, self.y))

    def button(self, name, down):
        self.ensure()
        if name not in POINTER_BUTTONS:
            raise ValueError("button must be one of %s"
                             % ", ".join(POINTER_BUTTONS))
        self.ui.hold("button %d" % POINTER_BUTTONS.index(name), down)
        self.down = name if down else None

    def key(self, key_name, down):
        self.ensure()
        code = self.ui.key_number(key_name)
        self.ui.key(code, down)

    def key_code(self, code, down):
        self.ensure()
        self.ui.key(code, down)

    def wheel(self, notches):
        self.ensure()
        self.ui.do("wheel %d" % int(notches))

    def glide(self, x, y, duration):
        """A Mac follows a drag only when it moves in steps, with a short
        rest at both ends; a single jump is ignored."""
        if self.down is None:
            super().glide(x, y, duration)
            return
        time.sleep(0.03)
        super().glide(x, y, max(duration, 0.15))
        time.sleep(0.05)


# --------------------------------------------------------------------------
# tool: look
# --------------------------------------------------------------------------

def draw_marks(png, elements, map_):
    """Numbered boxes on the picture at each element; (png, marks).

    Element screen boxes become picture coordinates through the map's
    rectangle. Every mark carries its 1-based number, the element's name
    and role and its screen box, plus the centre in picture pixels, so
    click(mark=N) can re-find the target. Drawing is best effort: on any
    failure the undecorated picture comes back with an empty mark list.
    """
    rx, ry, rw, rh = map_.rect
    kx = map_.img_w / float(rw)   # screen delta -> picture delta
    ky = map_.img_h / float(rh)
    marks = []
    try:
        img = Image.open(io.BytesIO(png)).convert("RGB")
        draw = ImageDraw.Draw(img)
        for i, el in enumerate(elements[:MAX_ELEMENTS], 1):
            x1 = (el["x"] - rx) * kx
            y1 = (el["y"] - ry) * ky
            x2 = x1 + el["width"] * kx
            y2 = y1 + el["height"] * ky
            draw.rectangle([x1, y1, x2, y2], outline="red", width=2)
            draw.text((x1 + 2, y1 + 2), str(i), fill="red")
            marks.append({
                "number": i,
                "name": el["name"],
                "role": el["role"],
                "x": el["x"], "y": el["y"],
                "width": el["width"], "height": el["height"],
                "pic_x": x1 + el["width"] * kx / 2.0,
                "pic_y": y1 + el["height"] * ky / 2.0,
            })
        return encode_picture(img), marks
    except Exception as e:
        log("mark drawing failed (%s); sending the picture undecorated" % e)
        return png, []


def tool_look(args, ctx):
    """look(region=None, marks=False, small=False): screenshot with grim;
    region in last-picture pixels. With marks, number every element on the
    picture. With small, cap the picture at SMALL_SIDE (640) instead of
    MAX_SIDE for a quick check; small combines freely with marks and region
    (drawing and coordinate mapping work at any picture size)."""
    # a stop that landed while a tool was running must also stop its
    # look_after phase: a screenshot after the user took over is exactly
    # what the stop must prevent
    if ctx.get("stopped"):
        return err_result(STOP_MESSAGE)
    fake = ctx["fake"]
    map_ = ctx["map"]
    if map_.rect is None:
        map_.refresh_default()

    marks_wanted = args.get("marks", False)
    if not isinstance(marks_wanted, bool):
        return err_result("marks must be true or false.")

    small_wanted = args.get("small", False)
    if not isinstance(small_wanted, bool):
        return err_result("small must be true or false.")

    region = args.get("region")
    look_rect = ctx.pop("_look_rect", None)
    if look_rect is not None:  # a screen rectangle from finish or window=True
        grab = tuple(int(v) for v in look_rect)
    elif region is None:
        rx, ry, rw, rh = map_.rect
        grab = (rx, ry, rw, rh)
    else:
        if not isinstance(region, (list, tuple)) or len(region) != 4:
            return err_result(
                "region must be [x1,y1,x2,y2] in pixels of the last picture "
                "(it is %dx%d); call look() with no region to see the whole "
                "picture again." % (map_.img_w, map_.img_h))
        x1, y1, x2, y2 = region
        try:
            x1 = num(x1, "x1"); y1 = num(y1, "y1")
            x2 = num(x2, "x2"); y2 = num(y2, "y2")
        except ValueError as e:
            return err_result(str(e))
        # upper bounds are inclusive: x2 == img_w reaches the right edge
        # (region [x1,y1,x2,y2] covers pixels x1..x2-1)
        if not (0 <= x1 < map_.img_w and 0 <= x2 <= map_.img_w
                and 0 <= y1 < map_.img_h and 0 <= y2 <= map_.img_h):
            return err_result(
                "region is outside the picture; it is %dx%d pixels. "
                "Use look() with no region to see the whole picture."
                % (map_.img_w, map_.img_h))
        if x2 <= x1 or y2 <= y1:
            return err_result(
                "region [x1,y1,x2,y2] must have x2 > x1 and y2 > y1 "
                "(picture is %dx%d)." % (map_.img_w, map_.img_h))
        sx1, sy1 = map_.to_screen(x1, y1)
        sx2, sy2 = map_.to_screen(x2, y2)
        grab = (min(sx1, sx2), min(sy1, sy2),
                abs(sx2 - sx1), abs(sy2 - sy1))
        if grab[2] < 1 or grab[3] < 1:
            return err_result("region is too small to capture; call look() "
                              "with no region to see the whole picture.")

    gx, gy, gw, gh = grab
    label = {}
    label_thread = None
    if not fake:  # real mode: run the niri query alongside the capture
        def read_label():
            win = focused_window(ctx) or {}
            ctx["_seen_focus"] = (win.get("id"), win.get("title"))
            app = win.get("app_id") or "?"
            title = win.get("title") or ""
            label["v"] = ("%s (%s)" % (title, app) if title else app) \
                if win else "none"
        label_thread = threading.Thread(target=read_label, daemon=True)
        label_thread.start()
    try:
        png = take_shot(ctx, grab) if region is None or \
            look_rect is not None else None
        if png is None:
            png = capture(ctx, gx, gy, gw, gh,
                          SMALL_SIDE if small_wanted else MAX_SIDE)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        return err_result("screenshot failed (%s); try again, or call "
                          "windows() to check the session." % e)

    # scale to picture size with Pillow (PPM or PNG in, PNG out)
    try:
        png, src_w, src_h = scale_image(
            png, cap=SMALL_SIDE if small_wanted else None)
    except Exception as e:
        log("scaling failed (%s); sending unscaled picture" % e)
        src_w, src_h = png_size_of(png) or (gw, gh)

    before = (map_.rect, map_.img_w, map_.img_h, list(ctx.get("marks", [])))
    map_.set_picture((gx, gy, gw, gh), src_w, src_h)
    ctx["marks"] = []  # the picture changed: old marks must not resolve

    marks = []
    if marks_wanted:
        elements, error = find_elements(ctx)
        if error:  # the model never sees this picture: keep the old map
            map_.rect, map_.img_w, map_.img_h, _ = before
            ctx["marks"] = []  # marks never outlive a failed marks look
            return err_result(error)
        png, marks = draw_marks(png, elements, map_)
        ctx["marks"] = marks  # click(mark=N) resolves these

    if label_thread is not None:
        label_thread.join(2)
    text = "%dx%d px, focused window: %s" % (
        src_w, src_h, label["v"] if "v" in label else focused_label(ctx))
    text += "\n" + scale_note(ctx, (gx, gy, gw, gh), src_w)
    if marks_wanted:
        text += "\nMarks (click one with click(mark=N)):"
        for m in marks:
            text += '\n%d. %s "%s" at %d,%d %dx%d' % (
                m["number"], m["role"], m["name"], m["x"], m["y"],
                m["width"], m["height"])
    return {
        "content": [
            {"type": "image", "data": base64.b64encode(png).decode("ascii"),
             "mimeType": picture_mime(png)},
            {"type": "text", "text": text},
        ],
    }


def png_size_of(data):
    """(width, height) of PNG (IHDR) or JPEG (SOF) bytes, stdlib only."""
    if data[:2] == b"\xff\xd8":
        return jpeg_size_of(data)
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" \
            and data[12:16] == b"IHDR":
        import struct
        w, h = struct.unpack(">II", data[16:24])
        if w > 0 and h > 0:
            return (w, h)
    return None


def jpeg_size_of(data):
    """(width, height) from a JPEG's SOF marker, or None."""
    import struct
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return (w, h) if w and h else None
        i += 2 + seg
    return None


class NiriWatch:
    """One `niri msg -j event-stream` child for the server's life: the
    focused window, the keyboard layouts and a counter of layout changes,
    read from memory instead of spawning `niri msg` per call (6-14 ms each).
    Real mode only. While the stream is down, callers fall back to niri msg.
    """

    LAYOUT_EVENTS = ("WindowLayoutsChanged", "WindowFocusChanged",
                     "WindowClosed", "WorkspaceActivated", "WindowsChanged",
                     "WorkspacesChanged", "WorkspaceActiveWindowChanged")

    def __init__(self):
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)  # wakes waiters per event
        self.windows = {}
        self.focused = None
        self.layouts = None      # {"names": [...], "current_idx": n}
        self.generation = 0      # bumps when windows may have moved
        self.ready = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        while True:
            try:
                p = subprocess.Popen(["niri", "msg", "-j", "event-stream"],
                                     stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)
                for line in p.stdout:
                    try:
                        self.apply(json.loads(line))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
                p.wait()
            except OSError as e:
                log("niri event stream unavailable (%s)" % e)
            with self.lock:
                self.ready = False
            time.sleep(2)

    def apply(self, ev):
        """Fold one event into the state."""
        (kind, body), = ev.items()
        with self.lock:
            if kind == "WindowsChanged":
                self.windows = {w["id"]: w for w in body["windows"]}
                self.focused = next((w["id"] for w in body["windows"]
                                     if w.get("is_focused")), None)
                self.ready = True
            elif kind == "WindowOpenedOrChanged":
                w = body["window"]
                if w["id"] not in self.windows:
                    self.generation += 1
                self.windows[w["id"]] = w
                if w.get("is_focused"):
                    self._focus(w["id"])
            elif kind == "WindowClosed":
                self.windows.pop(body["id"], None)
                if self.focused == body["id"]:
                    self.focused = None
            elif kind == "WindowFocusChanged":
                self._focus(body["id"])
            elif kind == "WindowLayoutsChanged":
                for wid, layout in body["changes"]:
                    if wid in self.windows:
                        self.windows[wid] = dict(self.windows[wid],
                                                 layout=layout)
            elif kind == "KeyboardLayoutsChanged":
                self.layouts = dict(body["keyboard_layouts"])
            elif kind == "KeyboardLayoutSwitched" and self.layouts:
                self.layouts = dict(self.layouts, current_idx=body["idx"])
            if kind in self.LAYOUT_EVENTS:
                self.generation += 1
            self.changed.notify_all()

    def _focus(self, wid):
        self.focused = wid
        for k, w in self.windows.items():
            if bool(w.get("is_focused")) != (k == wid):
                self.windows[k] = dict(w, is_focused=(k == wid))

    def snapshot(self):
        """(known, window ids, focused id)."""
        with self.lock:
            return self.ready, set(self.windows), self.focused

    def wait_new_window(self, before_ids, before_focus, timeout):
        """The window that appeared or took the focus since the snapshot
        (a copy), or None after `timeout` seconds. Wakes on each event."""
        end = time.monotonic() + timeout
        with self.lock:
            while True:
                new = [w for k, w in self.windows.items() if k not in before_ids]
                if new:
                    focused = [w for w in new if w.get("is_focused")]
                    return json.loads(json.dumps((focused or new)[-1]))
                if self.focused is not None and self.focused != before_focus:
                    return json.loads(json.dumps(self.windows.get(self.focused)))
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self.changed.wait(left)

    def focused_window(self):
        """(known, window dict or None)."""
        with self.lock:
            if not self.ready:
                return False, None
            w = self.windows.get(self.focused)
            return True, (json.loads(json.dumps(w)) if w else None)

    def keyboard_layout(self):
        """(names tuple, current index) or None."""
        with self.lock:
            if not self.layouts:
                return None
            return (tuple(self.layouts.get("names") or ()),
                    self.layouts.get("current_idx", 0))


def keyboard_layout(ctx):
    """(layout names, current index): from the event stream, else niri msg."""
    watch = ctx.get("niri_watch")
    if watch is not None:
        got = watch.keyboard_layout()
        if got is not None:
            return got
    try:
        data = json.loads(real_niri("msg", "-j", "keyboard-layouts"))
        return tuple(data.get("names") or ()), int(data.get("current_idx", 0))
    except Exception:
        return (), 0


def focused_window(ctx, fresh=False):
    """The focused window's niri dict, or None. From the event stream when
    it runs (fresh=True asks niri directly, e.g. right after a focus)."""
    fake = ctx["fake"]
    watch = ctx.get("niri_watch")
    if watch is not None and not fresh and not fake:
        known, win = watch.focused_window()
        if known:
            return win
    out = fake.niri("msg", "-j", "focused-window") if fake \
        else real_niri("msg", "-j", "focused-window")
    try:
        win = json.loads(out) if out.strip() else None
    except json.JSONDecodeError:
        win = None
    return win if isinstance(win, dict) else None


def focused_label(ctx):
    win = focused_window(ctx)
    if not win:
        return "none"
    app = win.get("app_id") or "?"
    title = win.get("title") or ""
    return "%s (%s)" % (title, app) if title else app


def _is_number(value):
    """True when a niri layout field can safely be used as a number."""
    if not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)  # rejects NaN and infinity
    except OverflowError:
        return False  # an int too large for a coordinate


def window_origin(ctx, win):
    if ctx.get("fake") is None and desktop().name == "x11":
        return 0, 0, None  # X11 accessibility boxes are screen pixels already
    if ctx.get("fake") is None and desktop().name == "macos":
        return win["screen_pos"][0], win["screen_pos"][1], None  # never cached
    return _window_origin(ctx, win)


def _window_origin(ctx, win):
    """Screen position of a window's top-left corner; (x, y, error).

    niri states floating windows' tile place and fullscreen windows'
    coverage directly; a tiled window's screenshot must be matched
    inside a full-screen capture. Results are cached per (window id,
    window size) until a layout change clears the cache.
    """
    fake = ctx.get("fake")
    layout = win.get("layout") if isinstance(win, dict) else None
    if not isinstance(layout, dict):
        return 0, 0, None  # no layout info: keep the old window-relative guess
    wsize = layout.get("window_size")
    # window_size can be malformed; only a list/tuple makes a safe cache key
    key = (win.get("id"), tuple(wsize) if isinstance(wsize, (list, tuple))
           else ())
    watch = ctx.get("niri_watch")
    if watch is not None and ctx.get("win_origins_gen") != watch.generation:
        ctx["win_origins_gen"] = watch.generation  # windows moved: re-find
        ctx.pop("win_origins", None)
    cache = ctx.setdefault("win_origins", {})
    if key in cache:
        return cache[key]
    origin = _find_window_origin(ctx, fake, win, layout)
    cache[key] = origin
    return origin


def _find_window_origin(ctx, fake, win, layout):
    # desktops other than niri say exactly where each window is
    pos = win.get("screen_pos")
    if isinstance(pos, (list, tuple)) and len(pos) == 2 \
            and _is_number(pos[0]) and _is_number(pos[1]):
        return int(pos[0]), int(pos[1]), None
    # floating: niri gives the tile's place inside the workspace view
    if win.get("is_floating"):
        pos = layout.get("tile_pos_in_workspace_view")
        off = layout.get("window_offset_in_tile")
        if not isinstance(off, (list, tuple)):
            off = []  # a malformed offset counts as no offset
        if isinstance(pos, (list, tuple)) and len(pos) == 2 \
                and _is_number(pos[0]) and _is_number(pos[1]):
            dx = off[0] if len(off) > 0 and _is_number(off[0]) else 0
            dy = off[1] if len(off) > 1 and _is_number(off[1]) else 0
            return int(round(pos[0] + dx)), int(round(pos[1] + dy)), None
    # fullscreen: the window covers its whole output, so the corner is 0,0
    screen = ctx.get("screen")
    wsize = layout.get("window_size")
    if screen is not None and isinstance(wsize, (list, tuple)) \
            and len(wsize) == 2 and _is_number(wsize[0]) \
            and _is_number(wsize[1]):
        try:
            screen.ensure()
        except (OSError, RuntimeError, subprocess.TimeoutExpired,
                json.JSONDecodeError):
            pass
        else:
            if (int(wsize[0]), int(wsize[1])) == (screen.width,
                                                  screen.height):
                return 0, 0, None
    # tiled: match the window's own screenshot inside a full-screen capture
    try:
        import numpy as np
    except ImportError:
        return 0, 0, ("cannot locate the window on screen: numpy is not "
                      "installed.")
    cmd = ["msg", "action", "screenshot-window", "-d", "false"]
    if win.get("id") is not None:
        cmd = ["msg", "action", "screenshot-window", "--id",
               str(win["id"]), "-d", "false"]
    clip_get = fake.clip_get if fake else real_clipboard_get
    clip_set = fake.clip_set if fake else real_clipboard_set
    try:
        # save the clipboard, take the window's screenshot (which lands on
        # the clipboard), read it back, then put the clipboard as it was
        saved_mime, saved = "image/png", clip_get("image/png")
        if saved is None:
            saved_mime, saved = "text/plain", clip_get("text/plain")
        try:
            if fake:
                fake.niri(*cmd)
                shot = clip_get("image/png")
            else:
                real_niri(*cmd)
                # niri fills the clipboard a little later: wait for the new
                # picture, or the old clipboard would be put back first and
                # then overwritten by the late screenshot
                shot, end = None, time.monotonic() + 2.0
                while time.monotonic() < end:
                    got = clip_get("image/png")
                    if got and got != saved:
                        shot = got
                        break
                    time.sleep(0.03)
        finally:
            if saved is not None:
                clip_set(saved_mime, saved)
        if shot is None:
            return 0, 0, ("cannot locate the window on screen: the window "
                          "screenshot is empty.")
        if screen is None:
            return 0, 0, ("cannot locate the window on screen: niri "
                          "reported no screen size.")
        screen.ensure()
        full = (fake.grim(0, 0, screen.width, screen.height) if fake
                else real_grim(0, 0, screen.width, screen.height))
        ox, oy = _match_window(full, shot, np)
    except (OSError, RuntimeError, subprocess.TimeoutExpired,
            json.JSONDecodeError, ValueError) as e:
        return 0, 0, "cannot locate the window on screen (%s)." % e
    return ox, oy, None


def _match_window(full, shot, np):
    """(x, y) of `shot` inside `full`; coarse 4x pass, then 1x refine."""
    from PIL import Image
    screen = Image.open(io.BytesIO(full)).convert("RGB")
    window = Image.open(io.BytesIO(shot)).convert("RGB")
    sw, sh = screen.size
    ww, wh = window.size
    if ww > sw or wh > sh:
        raise ValueError("the window picture is larger than the screen")
    factor = 4
    cs_w, cs_h = max(1, sw // factor), max(1, sh // factor)
    cw, ch = max(1, ww // factor), max(1, wh // factor)
    if cw >= cs_w or ch >= cs_h:
        factor, cw, ch = 1, ww, wh
    small_screen = np.asarray(screen.resize((cs_w, cs_h)),
                              dtype=np.int32) if factor > 1 else None
    small_window = None
    if factor > 1:
        small_window = np.asarray(window.resize((cw, ch)), dtype=np.int32)
    best, best_xy = None, (0, 0)
    if small_window is not None:
        # coarse search: squared difference at every coarse position
        for y in range(0, cs_h - ch + 1):
            for x in range(0, cs_w - cw + 1):
                patch = small_screen[y:y + ch, x:x + cw]
                diff = int(((patch - small_window) ** 2).sum())
                if best is None or diff < best:
                    best, best_xy = diff, (x * factor, y * factor)
        # refine near the coarse best at full resolution
        rx0 = max(0, best_xy[0] - factor)
        ry0 = max(0, best_xy[1] - factor)
        rx1 = min(sw - ww, best_xy[0] + factor)
        ry1 = min(sh - wh, best_xy[1] + factor)
        arr = np.asarray(screen, dtype=np.int32)
        warr = np.asarray(window, dtype=np.int32)
        best = None
        for y in range(ry0, ry1 + 1):
            for x in range(rx0, rx1 + 1):
                diff = int(((arr[y:y + wh, x:x + ww] - warr) ** 2).sum())
                if best is None or diff < best:
                    best, best_xy = diff, (x, y)
    else:
        arr = np.asarray(screen, dtype=np.int32)
        warr = np.asarray(window, dtype=np.int32)
        for y in range(0, sh - wh + 1):
            for x in range(0, sw - ww + 1):
                diff = int(((arr[y:y + wh, x:x + ww] - warr) ** 2).sum())
                if best is None or diff < best:
                    best, best_xy = diff, (x, y)
    return best_xy


# --------------------------------------------------------------------------
# tools: windows, focus, open_app
# --------------------------------------------------------------------------

def tool_windows(args, ctx):
    fake = ctx["fake"]
    try:
        out = fake.niri("msg", "-j", "windows") if fake \
            else real_niri("msg", "-j", "windows")
        wins = json.loads(out)
    except (OSError, RuntimeError, json.JSONDecodeError,
            subprocess.TimeoutExpired) as e:
        return err_result("windows failed (%s); check that niri is running." % e)
    if not isinstance(wins, list):
        return err_result("niri returned unexpected window data; "
                          "call look() to see the screen.")
    items = []
    for w in wins:
        if not isinstance(w, dict):
            continue
        app = w.get("app_id")
        # hide this server's own terminal windows
        if is_focused_app(app) and (w.get("title") or "").strip() in \
                ("qwen-hands", "qwen_hands.py"):
            continue
        items.append({
            "id": w.get("id"),
            "app": app,
            "title": w.get("title"),
            "focused": bool(w.get("is_focused")),
        })
    return {"content": [{"type": "text",
                         "text": json.dumps(items, ensure_ascii=False)}]}


def tool_focus(args, ctx):
    fake = ctx["fake"]
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    try:
        wid = int_num(args.get("id"), "id")
    except ValueError as e:
        return err_result("%s; call windows() to list window ids." % e)
    try:
        if fake:
            fake.niri("msg", "action", "focus-window", "--id", str(wid))
        else:
            real_niri("msg", "action", "focus-window", "--id", str(wid))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        return err_result("focus failed (%s); call windows() to list window "
                          "ids." % e)
    if not fake:  # niri accepts an unknown id silently: check it worked
        now = focused_window(ctx, fresh=True) or {}
        if now.get("id") != wid:
            return err_result("window %d did not get the focus (it may be "
                              "closed); call windows() to list window ids."
                              % wid)
    # the new window sits somewhere else on screen: old origin guesses
    # are stale, so the next elements()/click(mark=N) recomputes them
    ctx.pop("win_origins", None)
    note_focus(ctx)
    if look_after:
        return finish(ctx, look_after, "done.", may_skip=False)
    return {"content": [{"type": "text", "text": "focused window %d" % wid}]}


def tool_open_app(args, ctx):
    fake = ctx["fake"]
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return err_result("command must be a non-empty string, e.g. "
                          "\"firefox\".")
    try:
        argv = shlex.split(command)
    except ValueError as e:
        return err_result("cannot parse command (%s); quote it properly, "
                          "e.g. \"firefox\"." % e)
    if not argv:
        return err_result("command is empty; give a program to run, e.g. "
                          "\"firefox\".")
    # GNOME cannot list windows from outside: nothing to wait for there
    before = None if fake or desktop().name == "gnome" \
        else _windows_snapshot(ctx)
    try:
        if fake:
            fake.spawn(argv)
        else:
            real_spawn(argv)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        return err_result("could not start the program (%s); check the "
                          "command and try again." % e)
    text = "started: %s" % command
    if before is not None:
        # already open: a single-instance app may only raise its window
        wait_s = OPEN_APP_WAIT_RUNNING_S if _app_has_window(argv, before[2]) \
            else OPEN_APP_WAIT_S
        win = _wait_new_window(ctx, before, wait_s)
        if win:
            text += "; its window is %s %r (%s)." % (
                win.get("id"), win.get("title") or "", win.get("app_id") or "?")
            note_focus(ctx)
        else:
            text += ("; no new window in %g s (it may still be loading: "
                     "look again, or call windows())." % wait_s)
    if look_after:
        return finish(ctx, look_after, text, may_skip=False)
    return {"content": [{"type": "text", "text": text}]}


OPEN_APP_WAIT_S = 6.0          # longest wait for a new program's window
OPEN_APP_WAIT_RUNNING_S = 1.0  # ...when one of its windows is already open


def _windows_snapshot(ctx):
    """(window ids, focused id, window dicts) before open_app starts."""
    watch = ctx.get("niri_watch")
    if watch is not None:
        known, ids, focused = watch.snapshot()
        if known:
            with watch.lock:
                wins = [dict(w) for w in watch.windows.values()]
            return ids, focused, wins
    d = desktop()
    try:
        if d.name != "niri":
            ids, focused = d.window_ids()
            return ids, focused, d.windows() if d.name in ("sway", "hyprland",
                                                          "macos") \
                else []  # app ids only where listing is cheap
        wins = json.loads(real_niri("msg", "-j", "windows"))
    except Exception:
        return None
    wins = [w for w in wins if isinstance(w, dict)]
    return ({w.get("id") for w in wins},
            next((w.get("id") for w in wins if w.get("is_focused")), None),
            wins)


def _wait_new_window(ctx, before, timeout):
    """A window that appeared or took the focus after open_app, or None."""
    ids, focused, _ = before
    watch = ctx.get("niri_watch")
    if watch is not None and watch.snapshot()[0]:
        end = time.monotonic() + timeout
        while not ctx.get("stopped"):  # wake up now and then to see a stop
            win = watch.wait_new_window(ids, focused,
                                        min(0.25, end - time.monotonic()))
            if win or time.monotonic() >= end:
                return win
        return None
    # other desktops: poll the cheap id list, then fetch the one window
    d = desktop()
    end = time.monotonic() + timeout
    while time.monotonic() < end and not ctx.get("stopped"):
        try:
            now_ids, active = d.window_ids()
        except Exception:
            return None
        new = now_ids - ids
        target = next(iter(new), None) if new else \
            (active if active is not None and active != focused else None)
        if target is not None:
            if active in new:
                target = active
            for w in d.windows():
                if w.get("id") == target:
                    return w
            return {"id": target}
        time.sleep(0.05)
    return None


def _app_has_window(argv, wins):
    """Does a window already belong to this command (by app id)?"""
    words = set()
    for a in argv:
        base = os.path.basename(a).lower()
        for part in re.split(r"[-_.]", base):
            if len(part) >= 4 and part not in ("gnome", "flatpak", "org",
                                               "com", "run", "kde", "bin"):
                words.add(part)
    return any(any(wd in (w.get("app_id") or "").lower() for wd in words)
               for w in wins)


# --------------------------------------------------------------------------
# tools: move, click, drag, scroll
# --------------------------------------------------------------------------

def tool_move(args, ctx):
    """move(x, y): glide the pointer to a pixel of the last picture."""
    map_ = ctx["map"]
    try:
        x = num(args.get("x"), "x")
        y = num(args.get("y"), "y")
    except ValueError as e:
        return err_result(str(e))
    try:
        sx, sy = map_.check(x, y)
    except ValueError as e:
        return err_result(str(e))
    # glide there in ~8 ms steps at the current speed; instant speed
    # (duration 0) and an unknown start position move straight there
    ctx["pointer"].glide(sx, sy, ms(ctx, "glide_ms"))
    if ctx.get("stopped"):
        # the user took over mid-glide: the move never completed
        return err_result(STOP_MESSAGE)
    return {"content": [{"type": "text",
                         "text": "pointer at screen (%d, %d)" % (sx, sy)}]}


def tool_click(args, ctx):
    """click(points=None, button='left', count=1, look_after=True,
    element=None, mark=None)."""
    map_ = ctx["map"]
    pointer = ctx["pointer"]

    element = args.get("element")
    if element is not None and not isinstance(element, str):
        return err_result("element must be the name of an element, as a "
                          "string.")

    mark = args.get("mark")

    element_target = None
    if element is not None:
        if args.get("points") is not None:
            return err_result("pass points or element, not both.")
        if mark is not None:
            return err_result("pass element or mark, not both.")
        el, error = find_element(ctx, element)
        if error:
            return err_result(error)
        # element boxes are already screen pixels: click their centre
        # directly, without the picture-to-screen mapping
        element_target = (el["x"] + el["width"] // 2,
                          el["y"] + el["height"] // 2)

    mark_target = None
    if mark is not None:
        if args.get("points") is not None:
            return err_result("pass points or mark, not both.")
        try:
            mark = int_num(mark, "mark")
        except ValueError as e:
            return err_result(str(e))
        marks = ctx.get("marks") or []
        if not marks:
            return err_result("no marks yet; call look(marks=True) first, "
                              "then click(mark=N).")
        if not (1 <= mark <= len(marks)):
            return err_result("mark %d is out of range; the last look with "
                              "marks listed %d mark(s)."
                              % (mark, len(marks)))
        m = marks[mark - 1]
        try:
            # the mark's centre in picture pixels, mapped like any other
            # point so zoom transforms apply
            mark_target = map_.check(m["pic_x"], m["pic_y"])
        except ValueError as e:
            return err_result(str(e))

    points = args.get("points")
    if element_target is None and mark_target is None:
        if not isinstance(points, (list, tuple)) or not points or \
                not all(isinstance(p, (list, tuple)) and len(p) == 2
                        for p in points):
            return err_result("points must be a non-empty list of [x, y] "
                              "pairs in pixels of the last picture, or "
                              "pass element instead.")
    button = args.get("button", "left")
    if not isinstance(button, str) or button not in POINTER_BUTTONS:
        return err_result("button must be one of %s."
                          % ", ".join(POINTER_BUTTONS))
    try:
        count = int_num(args.get("count", 1), "count")
    except ValueError as e:
        return err_result(str(e))
    if count < 1:
        return err_result("count must be at least 1.")
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    hold_s, error = hold_arg(args, ctx, CLICK_HOLD_MS)
    if error:
        return error
    ctx["_nav"] = True  # a click may load a page: settle waits for it

    # map every point first: one bad point means nothing is clicked
    if element_target is not None:
        targets = [element_target]
    elif mark_target is not None:
        targets = [mark_target]
    else:
        targets = []
        for p in points:
            try:
                targets.append(map_.check(p[0], p[1]))
            except ValueError as e:
                return err_result(str(e))

    glide_s = ms(ctx, "glide_ms")
    gap_s = ms(ctx, "click_gap_ms")

    pressed = None  # not None while the button is logically pressed
    try:
        for i, (sx, sy) in enumerate(targets):
            if ctx.get("stopped"):
                # interrupted by a stop; finally releases the button
                return err_result(STOP_MESSAGE)
            if i > 0:
                record_delay(ctx, "click_gap_ms")
                time.sleep(gap_s)  # pause between points
            pointer.glide(sx, sy, glide_s)
            if ctx.get("stopped"):
                # the stop landed mid-glide: nothing gets pressed
                return err_result(STOP_MESSAGE)
            for c in range(count):
                if c > 0:
                    record_delay(ctx, "click_gap_ms")
                    time.sleep(gap_s)  # pause between repeats
                pressed = button
                pointer.press(button)
                if hold_s:
                    time.sleep(hold_s)  # games read input once a frame
                pointer.release(button)
                pressed = None
    finally:
        # a pressed button is always released, also after an exception
        if pressed is not None:
            try:
                pointer.release(pressed)
            except Exception as e:
                log("could not release button: %r" % e)

    note_focus(ctx)  # the click may have focused another window: expected
    if look_after:
        return finish(ctx, look_after, "done.")
    where = ("element \"%s\"" % element) if element is not None \
        else ("mark %d" % mark) if mark is not None \
        else "%d point(s)" % len(targets)
    return {"content": [{"type": "text",
                         "text": "clicked %d time(s) at %s with the %s "
                                 "button." % (count, where, button)}]}


CLICK_HOLD_MS = 15   # a click's press-to-release time (real mode)
PRESS_HOLD_MS = 30   # a key press's press-to-release time
MAX_HOLD_MS = 10000


def hold_arg(args, ctx, default_ms):
    """(seconds, error): the hold_ms argument, or the real-mode default."""
    value = args.get("hold_ms")
    if value is None:
        return (default_ms / 1000.0 if ctx.get("fake") is None else 0), None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or \
            not 0 <= value <= MAX_HOLD_MS:
        return 0, err_result("hold_ms must be a number from 0 to %d."
                             % MAX_HOLD_MS)
    return value / 1000.0, None


def tool_drag(args, ctx):
    """drag(x1, y1, x2, y2, button='left', look_after=True)."""
    map_ = ctx["map"]
    pointer = ctx["pointer"]

    try:
        x1 = num(args.get("x1"), "x1")
        y1 = num(args.get("y1"), "y1")
        x2 = num(args.get("x2"), "x2")
        y2 = num(args.get("y2"), "y2")
    except ValueError as e:
        return err_result(str(e))
    button = args.get("button", "left")
    if not isinstance(button, str) or button not in POINTER_BUTTONS:
        return err_result("button must be one of %s."
                          % ", ".join(POINTER_BUTTONS))
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)

    # map both points first: one bad point means nothing is dragged
    try:
        sx1, sy1 = map_.check(x1, y1)
        sx2, sy2 = map_.check(x2, y2)
    except ValueError as e:
        return err_result(str(e))

    glide_s = ms(ctx, "glide_ms")

    pressed = None  # not None while the button is logically pressed
    try:
        pointer.glide(sx1, sy1, glide_s)  # move to the start point
        if ctx.get("stopped"):
            return err_result(STOP_MESSAGE)
        pressed = button
        pointer.press(button)
        pointer.glide(sx2, sy2, glide_s)  # glide to the end point
        if ctx.get("stopped"):
            # interrupted by a stop; finally releases the button
            return err_result(STOP_MESSAGE)
        pointer.release(button)
        pressed = None
    finally:
        # a pressed button is always released, also after an exception
        if pressed is not None:
            try:
                pointer.release(pressed)
            except Exception as e:
                log("could not release button: %r" % e)

    if look_after:
        return finish(ctx, look_after, "done.")
    return {"content": [{"type": "text",
                         "text": "dragged from screen (%d, %d) to "
                                 "(%d, %d) with the %s button."
                                 % (sx1, sy1, sx2, sy2, button)}]}


def tool_scroll(args, ctx):
    """scroll(x, y, amount, look_after=True).

    `amount` is in wheel notches; positive scrolls down, negative up.
    Pointer.wheel counts positive notches as up, so it is negated here.
    """
    map_ = ctx["map"]
    pointer = ctx["pointer"]

    try:
        x = num(args.get("x"), "x")
        y = num(args.get("y"), "y")
        amount = int_num(args.get("amount"), "amount")
    except ValueError as e:
        return err_result(str(e))
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    try:
        sx, sy = map_.check(x, y)
    except ValueError as e:
        return err_result(str(e))

    pointer.move(sx, sy)
    pointer.wheel(-amount)  # SPEC: positive amount = down; wheel: + is up
    if look_after:
        return finish(ctx, look_after, "done.")
    return {"content": [{"type": "text",
                         "text": "scrolled %d notch(es) %s at screen "
                                 "(%d, %d)."
                                 % (abs(amount),
                                    "down" if amount >= 0 else "up",
                                    sx, sy)}]}


def tool_set_speed(args, ctx):
    """set_speed(speed): check the word, save it, and use it right away.

    A bad word is an error result; the speed file is not touched.
    QWEN_HANDS_SPEED, when set, always overrides the file (SPEC), so
    with the env set the word is still saved but the running session
    keeps the env speed.
    """
    word = args.get("speed")
    if not isinstance(word, str) or word not in SPEEDS:
        return err_result("speed must be one of %s." % ", ".join(SPEEDS))
    ctx["_speed_mtime"] = write_speed_file(word)
    if os.environ.get("QWEN_HANDS_SPEED") is None:
        ctx["speed"] = word  # this and all later calls use the new speed
    return {"content": [{"type": "text", "text": "speed: %s" % word}]}


def run_wtype(argv_list, ctx):
    """Run each fully built `wtype ...` argv, in order.

    Fake mode records every argv; real mode runs it. Returns None on
    success, or an error result dict when a run fails.
    """
    fake = ctx.get("fake")
    for argv in argv_list:
        if ctx.get("stopped"):
            # a stop between pieces of text interrupts the typing
            return err_result(STOP_MESSAGE)
        try:
            if fake:
                fake.wtype(argv)
            else:
                real_wtype(argv)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
            return err_result("wtype failed (%s)." % e)
    return None


_LAYOUT = {"key": None, "map": None, "failed_at": 0.0}
KEYPAD_CODES = set(range(71, 84)) | {55, 74, 78, 96, 98, 117, 118, 121}


def layout_char_map(ctx=None):
    """{character: (evdev code, [modifier evdev codes])} for the keyboard
    layout the compositor is using right now (xkbcli dump-keymap-wayland +
    libxkbcommon, the active layout's group). Characters that need dead
    keys, or that are missing, are not in it. Empty dict when anything is
    unavailable; a failure is retried after 30 s."""
    key = keyboard_layout(ctx) if ctx is not None else None
    if _LAYOUT["map"] is not None and _LAYOUT["key"] == key:
        return _LAYOUT["map"]
    if _LAYOUT["map"] == {} and _LAYOUT["key"] == key and \
            time.monotonic() - _LAYOUT["failed_at"] < 30:
        return {}
    group = key[1] if key else 0
    result = {}
    try:
        if desktop().name == "macos":
            result = desktop().char_map()
            _LAYOUT["key"], _LAYOUT["map"] = key, result
            return result
        import ctypes
        text = desktop().keymap()
        if not text:
            raise RuntimeError("no keymap")
        x = ctypes.CDLL("libxkbcommon.so.0")
        x.xkb_context_new.restype = ctypes.c_void_p
        x.xkb_keymap_new_from_string.restype = ctypes.c_void_p
        x.xkb_keymap_new_from_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                                 ctypes.c_int, ctypes.c_int]
        for f in ("xkb_keymap_min_keycode", "xkb_keymap_max_keycode"):
            getattr(x, f).argtypes = [ctypes.c_void_p]
        x.xkb_keymap_num_levels_for_key.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                                    ctypes.c_uint32]
        x.xkb_keymap_key_get_syms_by_level.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32))]
        x.xkb_keymap_key_get_mods_for_level.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t]
        x.xkb_keymap_key_get_mods_for_level.restype = ctypes.c_size_t
        x.xkb_keymap_mod_get_index.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        x.xkb_keymap_mod_get_index.restype = ctypes.c_uint32
        x.xkb_keysym_to_utf32.restype = ctypes.c_uint32
        context = x.xkb_context_new(0)
        keymap = x.xkb_keymap_new_from_string(context, text, 1, 0)
        if not keymap:
            raise RuntimeError("keymap did not compile")
        def bit(name):
            i = x.xkb_keymap_mod_get_index(keymap, name)
            return 0 if i == 0xFFFFFFFF else (1 << i)
        shift = bit(b"Shift")
        altgr = bit(b"Mod5") | bit(b"LevelThree")
        best = {}
        for kc in range(x.xkb_keymap_min_keycode(keymap),
                        x.xkb_keymap_max_keycode(keymap) + 1):
            code = kc - 8
            if not 1 <= code <= 248 or code in KEYPAD_CODES:
                continue
            for level in range(x.xkb_keymap_num_levels_for_key(keymap, kc,
                                                               group)):
                syms = ctypes.POINTER(ctypes.c_uint32)()
                if x.xkb_keymap_key_get_syms_by_level(keymap, kc, group, level,
                                                      ctypes.byref(syms)) != 1:
                    continue
                cp = x.xkb_keysym_to_utf32(syms[0])
                if cp < 32 or cp == 127:
                    continue
                masks = (ctypes.c_uint32 * 8)()
                n = x.xkb_keymap_key_get_mods_for_level(keymap, kc, group,
                                                        level, masks, 8)
                for m in masks[:n]:
                    if m & ~(shift | altgr):
                        continue  # needs Ctrl/Alt/NumLock/Lock: skip
                    mods = ([42] if m & shift else []) + ([100] if m & altgr else [])
                    ch = chr(cp)
                    if ch not in best or (len(mods), code) < (len(best[ch][1]), best[ch][0]):
                        best[ch] = (code, mods)
        result = best
    except Exception as e:
        log("layout map unavailable (%s); typing goes through wtype" % e)
        _LAYOUT["failed_at"] = time.monotonic()
    _LAYOUT["key"], _LAYOUT["map"] = key, result
    return result


def type_uinput(text, ctx):
    """Type `text` as real key presses in the user's layout. Every character
    must be in layout_char_map() (or be a newline or tab)."""
    chars = layout_char_map(ctx)
    pointer = ctx["pointer"]
    gap = max(ms(ctx, "type_delay_ms"), 0.002)
    for ch in text:
        if ctx.get("stopped"):
            return
        if ch == "\n":
            code, mods = pointer.ENTER, []
        elif ch == "\t":
            code, mods = pointer.TAB, []
        else:
            code, mods = chars[ch]
        held = []
        try:
            for m in mods:
                pointer.key_code(m, True)
                held.append(m)
            pointer.key_code(code, True)
            pointer.key_code(code, False)
        finally:
            for m in reversed(held):
                try:
                    pointer.key_code(m, False)
                except Exception:
                    pass
        time.sleep(gap)


def tool_type_text(args, ctx):
    """type_text(text, look_after=True): type text through wtype.

    Each character goes out with a per-speed gap (`wtype -d <ms>`).
    wtype does not handle "\\n" reliably, so the text is split into
    lines and Return is pressed between the chunks instead.
    """
    text = args.get("text")
    if not isinstance(text, str) or not text:
        return err_result("text must be a non-empty string.")
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    failure = focus_guard(ctx)
    if failure:
        return failure
    chars = {} if ctx.get("fake") is not None or \
        os.environ.get("QWEN_HANDS_KEYS") == "wtype" else layout_char_map(ctx)
    delay = str(int(round(ms(ctx, "type_delay_ms") * 1000)))
    # Real key presses in the user's layout for every character it has
    # (Chromium drops some characters, e.g. ".", from wtype's swapped-in
    # keymap); only the runs it lacks (an emoji, a dash) go through wtype,
    # in short pieces so a stop takes effect between them.
    for typeable, run in _runs(text, chars):
        if ctx.get("stopped"):
            return err_result(STOP_MESSAGE)
        if typeable:
            try:
                type_uinput(run, ctx)
            except Exception as e:
                return err_result("typing failed (%s)." % e)
            continue
        argv_list = []
        for i, line in enumerate(run.split("\n")):
            if i:  # wtype gets "\n" wrong; press Return between lines instead
                argv_list.append(["wtype", "-k", "Return"])
            for k in range(0, len(line), WTYPE_PIECE):
                # wtype rejects "-d 0" ("Invalid sleep time"): no flag = no delay
                argv_list.append(["wtype"] + (["-d", delay] if delay != "0"
                                              else [])
                                 + ["--", line[k:k + WTYPE_PIECE]])
        failure = run_wtype(argv_list, ctx)
        if failure:
            return failure
    if ctx.get("stopped"):
        return err_result(STOP_MESSAGE)
    if look_after:
        return finish(ctx, look_after, "done.")
    return {"content": [{"type": "text",
                         "text": "typed %d character(s)." % len(text)}]}


WTYPE_PIECE = 20  # characters per wtype call: a stop lands between calls


def _runs(text, chars):
    """Split text into (typeable with uinput, run) pieces, in order."""
    runs = []
    for ch in text:
        ok = bool(chars) and (ch in chars or ch in "\n\t")
        if runs and runs[-1][0] == ok:
            runs[-1][1].append(ch)
        else:
            runs.append((ok, [ch]))
    return [(ok, "".join(r)) for ok, r in runs]


def focus_guard(ctx):
    """Refuse to type or press keys when the focused window changed since
    the model's last picture or click (real mode). Inside run_code its own
    guard does this. Returns an error result, or None."""
    seen = ctx.get("_seen_focus")
    if ctx.get("fake") is not None or ctx.get("_in_code") or seen is None:
        return None
    now = focused_window(ctx) or {}
    if now.get("id") == seen[0]:
        return None
    now = focused_window(ctx, fresh=True) or {}  # not a stale event
    if now.get("id") == seen[0]:
        return None
    ctx["_seen_focus"] = (now.get("id"), now.get("title"))
    return err_result("focus moved from %r to %r since your last picture, so "
                      "nothing was typed (the keys would land in the wrong "
                      "window). Look again, focus the right window, then "
                      "type." % (seen[1], now.get("title")))


def note_focus(ctx):
    """Remember the focused window as the one the model now expects."""
    if ctx.get("fake") is None:
        win = focused_window(ctx) or {}
        ctx["_seen_focus"] = (win.get("id"), win.get("title"))


KNOWN_MODIFIERS = ("ctrl", "shift", "alt", "super")

# Keys sent as real key codes through the qwen-hands uinput device. Browsers
# (Chromium, Brave) ignore some keys from wtype's virtual keyboard, e.g.
# arrows; a uinput key looks like a real keyboard to every app. Letters and
# digits use the user's layout; punctuation is left to wtype, whose keymap
# knows the character.
UINPUT_KEY_NAMES = {
    "ctrl": "LEFTCTRL", "control": "LEFTCTRL", "control_l": "LEFTCTRL",
    "control_r": "RIGHTCTRL", "shift": "LEFTSHIFT", "shift_l": "LEFTSHIFT",
    "shift_r": "RIGHTSHIFT", "alt": "LEFTALT", "alt_l": "LEFTALT",
    "alt_r": "RIGHTALT", "super": "LEFTMETA", "super_l": "LEFTMETA",
    "super_r": "RIGHTMETA", "logo": "LEFTMETA", "meta": "LEFTMETA",
    "return": "ENTER", "enter": "ENTER", "kp_enter": "KPENTER",
    "escape": "ESC", "esc": "ESC", "tab": "TAB", "space": "SPACE",
    "backspace": "BACKSPACE", "delete": "DELETE", "insert": "INSERT",
    "home": "HOME", "end": "END", "page_up": "PAGEUP", "pageup": "PAGEUP",
    "prior": "PAGEUP", "page_down": "PAGEDOWN", "pagedown": "PAGEDOWN",
    "next": "PAGEDOWN", "up": "UP", "down": "DOWN", "left": "LEFT",
    "right": "RIGHT", "arrowup": "UP", "arrowdown": "DOWN",
    "arrowleft": "LEFT", "arrowright": "RIGHT", "menu": "COMPOSE",
    "print": "SYSRQ", "caps_lock": "CAPSLOCK",
}
UINPUT_KEY_NAMES.update({"f%d" % n: "F%d" % n for n in range(1, 13)})
UINPUT_KEY_NAMES.update({c: c.upper() for c in "abcdefghijklmnopqrstuvwxyz"})
UINPUT_KEY_NAMES.update({str(d): str(d) for d in range(10)})


def uinput_key(name):
    """evdev KEY_* name for a key or modifier name, or None (use wtype)."""
    suffix = UINPUT_KEY_NAMES.get(name.lower())
    return "KEY_" + suffix if suffix else None


def tool_press(args, ctx):
    """press(keys, look_after=True): press one key or a modifier combo.

    keys is like "Return", "ctrl+l" or "ctrl+shift+s". Modifiers are
    held with -M and released with -m around the key; the key name is
    passed to wtype as it is written.
    """
    keys = args.get("keys")
    if not isinstance(keys, str) or not keys:
        return err_result("keys must be a non-empty string, e.g. "
                          "\"ctrl+l\".")
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    hold_s, error = hold_arg(args, ctx, PRESS_HOLD_MS)
    if error:
        return error
    failure = focus_guard(ctx)
    if failure:
        return failure
    parts = keys.split("+")
    key = parts[-1]
    if not key:
        return err_result("keys must end with a key name, e.g. "
                          "\"ctrl+l\", not a trailing \"+\".")
    modifiers = []
    for token in parts[:-1]:
        mod = token.lower()
        if mod not in KNOWN_MODIFIERS:
            return err_result("unknown modifier \"%s\"; known modifiers "
                              "are %s." % (token, ", ".join(KNOWN_MODIFIERS)))
        modifiers.append(mod)
    codes = [uinput_key(t) for t in modifiers + [key]]
    if len(key) == 1 and ctx.get("fake") is None:
        spot = layout_char_map(ctx).get(key.lower())
        if spot and not spot[1]:
            codes[-1] = spot[0]  # e.g. ctrl+z on an AZERTY layout
    if key.lower() in ("return", "enter", "kp_enter"):
        ctx["_nav"] = True  # Return may load a page: settle waits for it
    if ctx.get("fake") is None and all(codes) and \
            os.environ.get("QWEN_HANDS_KEYS", "uinput") != "wtype":
        pointer = ctx["pointer"]
        held = []
        try:
            for code in codes[:-1]:
                pointer.key(code, True)
                held.append(code)
            last = pointer.key_code if isinstance(codes[-1], int) \
                else pointer.key
            last(codes[-1], True)
            time.sleep(max(hold_s, 0.01))  # hold_ms: games, walking
            last(codes[-1], False)
        except Exception as e:
            return err_result("key press failed (%s)." % e)
        finally:
            for code in reversed(held):
                try:
                    pointer.key(code, False)
                except Exception:
                    pass
        if modifiers:
            note_focus(ctx)
        if look_after:
            return finish(ctx, look_after, "done.")
        return {"content": [{"type": "text", "text": "pressed %s." % keys}]}
    argv = ["wtype"]
    wt = {"super": "logo"}  # wtype calls the Super/Windows key "logo"
    for mod in modifiers:
        argv += ["-M", wt.get(mod, mod)]
    argv += ["-k", key]
    for mod in reversed(modifiers):
        argv += ["-m", wt.get(mod, mod)]
    failure = run_wtype([argv], ctx)
    if failure:
        return failure
    if look_after:
        return finish(ctx, look_after, "done.")
    return {"content": [{"type": "text", "text": "pressed %s." % keys}]}


def tool_elements(args, ctx):
    """elements(window=None): list the focused window's buttons, fields
    and menus, so click(element=...) can target them.

    Each line gives the role, the name to click by, and the screen box.
    window is optional; only the focused window is inspected for now.
    """
    window = args.get("window")
    if window is not None and not isinstance(window, str):
        return err_result("window must be a string, or left out; only the "
                          "focused window is inspected for now.")
    elements, error = find_elements(ctx)
    if error:
        return err_result(error)
    if not elements:
        return {"content": [{"type": "text",
                             "text": "0 elements; the focused window "
                                     "shows nothing clickable."}]}
    shown = elements[:MAX_ELEMENTS]
    lines = ["%d element%s:"
             % (len(elements), "" if len(elements) == 1 else "s")]
    for i, el in enumerate(shown, 1):
        lines.append('%d. %s "%s" at %d,%d %dx%d'
                     % (i, el["role"], el["name"], el["x"], el["y"],
                        el["width"], el["height"]))
    if len(elements) > len(shown):
        lines.append("... and %d more." % (len(elements) - len(shown)))
    return {"content": [{"type": "text", "text": "\n".join(lines)}]}


# --------------------------------------------------------------------------
# tool table (keyboard/stop tools come in later pieces)
# --------------------------------------------------------------------------

LOOK_AFTER_PROP = {
    "type": ["boolean", "string"],
    "description": "true (default): wait for the screen, then a picture; "
                   "\"small\": a small one; \"changed\": only the part "
                   "that changed; false: text only.",
}
HOLD_PROP = {"type": "number",
             "description": "ms to hold before releasing (default 15 for "
                            "clicks, 30 for keys; longer for games)."}


TOOLS = [
    {
        "name": "look",
        "description": "Screenshot of the whole screen, or of a region of "
                       "the last picture (given in that picture's pixels) "
                       "to zoom in. look() with no region always zooms "
                       "back out to the whole screen; pictures after "
                       "actions keep the current zoom. "
                       "Returns the picture and the focused window. With "
                       "marks, numbers every element on the picture and "
                       "lists the numbers. With small, the picture is "
                       "capped at 640 px longest side for a quick check; "
                       "small combines with marks and region.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4, "maxItems": 4,
                    "description": "[x1,y1,x2,y2] in pixels of the last "
                                   "picture; zooms into that part.",
                },
                "marks": {
                    "type": "boolean",
                    "description": "when true, draws a numbered box on "
                                   "each element and appends the mark "
                                   "list (number, name, role, screen "
                                   "box) to the text; click(mark=N) then "
                                   "clicks that mark's centre (default "
                                   "false).",
                },
                "small": {
                    "type": "boolean",
                    "description": "when true, caps the picture at 640 px "
                                   "longest side (fast mode, e.g. 640x360 "
                                   "for a 16:9 screen); works together "
                                   "with marks and region (default false).",
                },
                "window": {
                    "type": "boolean",
                    "description": "when true, shows only the focused "
                                   "window, at full detail.",
                },
                "wait_change_ms": {
                    "type": "number",
                    "description": "first wait up to this many ms for the "
                                   "screen to change (a download, a "
                                   "reply, an opponent's move), then look.",
                },
            },
        },
    },
    {
        "name": "windows",
        "description": "List windows: id, app, title, focused.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "focus",
        "description": "Focus a window by its id (from windows()).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "window id"},
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["id"],
        },
    },
    {
        "name": "open_app",
        "description": "Start a program detached, e.g. \"firefox\". Returns once its window appears (the reply names it), at most 6 s.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string",
                            "description": "program to run"},
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["command"],
        },
    },
    {
        "name": "move",
        "description": "Move the pointer to a pixel of the last picture "
                       "(a quick glide there, per the current speed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number",
                      "description": "x in pixels of the last picture"},
                "y": {"type": "number",
                      "description": "y in pixels of the last picture"},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "click",
        "description": "Click one or more points in order, gliding between them, or "
                       "one element by name or by mark number from the last "
                       "look(marks=True). Returns a picture (see look_after).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "points": {
                    "type": "array",
                    "items": {"type": "array",
                              "items": {"type": "number"},
                              "minItems": 2, "maxItems": 2},
                    "minItems": 1,
                    "description": "[x, y] pairs in pixels of the last "
                                   "picture, clicked in order.",
                },
                "element": {
                    "type": "string",
                    "description": "name of an element from the elements() "
                                   "list, clicked instead of points.",
                },
                "mark": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "number from the last look(marks=True) "
                                   "list; clicks that element's centre. "
                                   "Not together with points or element.",
                },
                "button": {
                    "type": "string",
                    "enum": list(POINTER_BUTTONS),
                    "description": "which button to click (default left).",
                },
                "count": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "clicks per point; 2 is a double-click "
                                   "(default 1).",
                },
                "hold_ms": HOLD_PROP,
                "look_after": LOOK_AFTER_PROP,
            },
        },
    },
    {
        "name": "elements",
        "description": "List the buttons, fields and menus of the focused "
                       "window, with their names and screen boxes, so "
                       "click(element=...) can target them. At most 100 "
                       "are listed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string",
                    "description": "which window to inspect; only the "
                                   "focused window is inspected for now.",
                },
            },
        },
    },
    {
        "name": "drag",
        "description": "Press a button at one pixel of the last picture, glide to "
                       "another pixel and release it. The glide follows the current "
                       "speed. Returns a picture (see look_after).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {
                    "type": "number",
                    "description": "x of the press, in pixels of the last "
                                   "picture.",
                },
                "y1": {
                    "type": "number",
                    "description": "y of the press, in pixels of the last "
                                   "picture.",
                },
                "x2": {
                    "type": "number",
                    "description": "x of the release, in pixels of the "
                                   "last picture.",
                },
                "y2": {
                    "type": "number",
                    "description": "y of the release, in pixels of the "
                                   "last picture.",
                },
                "button": {
                    "type": "string",
                    "enum": list(POINTER_BUTTONS),
                    "description": "which button to drag with "
                                   "(default left).",
                },
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "scroll",
        "description": "Move the pointer to a pixel of the last picture and scroll "
                       "there: a positive amount scrolls down, a negative amount up,"
                       " in wheel notches. Returns a picture (see look_after).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {
                    "type": "number",
                    "description": "x of the scroll point, in pixels of "
                                   "the last picture.",
                },
                "y": {
                    "type": "number",
                    "description": "y of the scroll point, in pixels of "
                                   "the last picture.",
                },
                "amount": {
                    "type": "integer",
                    "description": "wheel notches; positive scrolls down, "
                                   "negative scrolls up.",
                },
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["x", "y", "amount"],
        },
    },
    {
        "name": "set_speed",
        "description": "Set the speed of every pointer delay (glides, "
                       "click gaps, settle waits) and save it to the "
                       "speed file, so later server runs keep it. The "
                       "QWEN_HANDS_SPEED environment variable, when set, "
                       "overrides this.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "speed": {
                    "type": "string",
                    "enum": list(SPEEDS),
                    "description": "the speed word: instant, fast, normal "
                                   "or slow.",
                },
            },
            "required": ["speed"],
        },
    },
    {
        "name": "type_text",
        "description": "Type text with the keyboard. Newlines in the text press "
                       "Return between the lines. Returns a picture (see "
                       "look_after).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "the text to type.",
                },
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["text"],
        },
    },
    {
        "name": "press",
        "description": "Press a key or a modifier combo, e.g. \"Return\", \"ctrl+l\" or "
                       "\"ctrl+shift+s\". Known modifiers: ctrl, shift, alt, super. "
                       "Returns a picture (see look_after).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "string",
                    "description": "a key or modifier combo, joined with "
                                   "\"+\", e.g. \"ctrl+shift+s\".",
                },
                "hold_ms": HOLD_PROP,
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["keys"],
        },
    },
    {
        "name": "run_actions",
        "description": "Actions run in order; {\"tool\": \"wait\", \"args\": {\"ms\": 2000, \"until_change\": true}} waits (ending early once the screen changed when until_change is set). Run several actions in ONE call, in order, then "
                       "return one picture. Use it whenever you already "
                       "know the next steps, e.g. every safe click at once. "
                       "All coordinates refer to the picture you have now. "
                       "Stops at the first action that fails and says which. "
                       "Between actions it waits for the screen only where "
                       "needed (after a click, open_app, focus, Return or a "
                       "key combo, or when the kind of action changes); add "
                       "\"settle\": true or false to an action to choose.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "actions": {
                    "type": "array",
                    "description": "list of {\"tool\": NAME, \"args\": {...}}; "
                                   "NAME is click, move, drag, scroll, "
                                   "type_text, press, focus or open_app, and "
                                   "args are that tool's arguments. "
                                   "Example: [{\"tool\": \"click\", \"args\": "
                                   "{\"points\": [[120, 80]]}}, {\"tool\": "
                                   "\"type_text\", \"args\": {\"text\": \"hi\"}}]",
                    "items": {"type": "object"},
                },
                "look_after": LOOK_AFTER_PROP,
            },
            "required": ["actions"],
        },
    },
    {
        "name": "run_code",
        "description": "Run a short Python program that looks, decides and "
                       "acts in a loop, for repetitive work (many clicks, "
                       "reading a grid, retrying until something appears). "
                       "It runs in a sandbox with an `api` object; inside "
                       "it, coordinates are SCREEN pixels. Functions: "
                       "api.grab(region=[x, y, w, h]) -> {'image': Pillow "
                       "image, 'x', 'y', 'w', 'h'}; api.click(points=[[x, y]], "
                       "button='left'); api.move(x=, y=); api.drag(x1=, y1=, "
                       "x2=, y2=); api.scroll(x=, y=, amount=); "
                       "api.type_text(text=); api.press(keys='ctrl+s'); "
                       "api.windows(); api.focus(id=); api.elements(); "
                       "api.settle() (wait for the screen to settle); "
                       "api.wait(ms=). A failed call raises SandboxError. "
                       "print() what you want to read back (first 4000 "
                       "characters). api.grab pictures are exact pixels "
                       "(lossless). No network, no files outside its work "
                       "folder. The user can stop it at any time. After "
                       "the program it returns a picture like look() "
                       "(look_after=false to skip it). Save a program that "
                       "works with save_as=NAME (start it with a # comment "
                       "saying what it does, and read inputs from the "
                       "`args` dict), then run it later with skill=NAME and "
                       "args={...} instead of writing it again; skills can "
                       "import each other. Pass "
                       "`window` (an id from windows()) to focus it first; "
                       "if focus moves to another window while the "
                       "program runs, the program is stopped so keys "
                       "never land in the wrong app.\n"
                       "Example:\n"
                       "g = api.grab(region=[100, 100, 400, 300])\n"
                       "img = g['image']\n"
                       "print(img.getpixel((10, 10)))\n"
                       "api.click(points=[[g['x'] + 10, g['y'] + 10]])",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string",
                         "description": "the Python program."},
                "window": {"type": "integer",
                           "description": "window id to focus before "
                                          "the program starts."},
                "timeout_s": {"type": "number",
                              "description": "wall-clock limit in seconds "
                                             "(default 60, at most 600)."},
                "save_as": {"type": "string",
                            "description": "save the program as a skill "
                                           "with this name (a-z, 0-9, _) "
                                           "when it runs without error."},
                "skill": {"type": "string",
                          "description": "run a saved skill instead of "
                                         "code."},
                "args": {"type": "object",
                         "description": "inputs for the program, readable "
                                        "inside it as the dict `args`."},
                "look_after": LOOK_AFTER_PROP,
            },
        },
    },
]

BATCH_TOOLS = ("click", "move", "drag", "scroll", "type_text", "press",
               "focus", "open_app", "wait")
LOOK_AFTER_TOOLS = ("click", "drag", "scroll", "type_text", "press",
                    "focus", "open_app")


def scale_note(ctx, rect, pic_w):
    """One line on where the picture sits on the screen and its scale."""
    screen = ctx.get("screen")
    sw = getattr(screen, "width", None)
    sh = getattr(screen, "height", None)
    scale = rect[2] / float(pic_w or 1)
    where = ("the whole %dx%d screen" % (sw, sh)
             if sw and tuple(rect) == (0, 0, sw, sh)
             else "screen x %d-%d, y %d-%d" % (rect[0], rect[0] + rect[2],
                                               rect[1], rect[1] + rect[3]))
    return "Picture shows %s; 1 picture px = %s screen px." % (
        where, ("%.2f" % scale).rstrip("0").rstrip("."))


def _text_of(result):
    return "\n".join(c.get("text", "") for c in result.get("content", [])
                     if c.get("type") == "text")


def _settle_after(action, nxt):
    """Should run_actions wait for the screen after `action`, before `nxt`?

    An explicit "settle": true/false on the action wins. Otherwise it waits
    after open_app, focus, Return/Escape/Tab and key combos (a launcher, a
    menu or a page opens), when the next action is of another kind (type
    after a click), and between clicks or drags (the first may open a menu).
    It does not wait between plain key presses, between typed texts, between
    scrolls, or after a move."""
    if "settle" in action:
        return bool(action["settle"])
    tool = action["tool"]
    if tool in ("move", "wait"):
        return False
    if tool in ("open_app", "focus", "click", "drag"):
        return True
    if tool == "press":
        keys = str((action.get("args") or {}).get("keys", "")).lower()
        if "+" in keys or keys in ("return", "enter", "kp_enter", "escape",
                                   "esc", "tab"):
            return True
    return nxt.get("tool") != tool


def batch_wait(args, ctx):
    """run_actions' wait: {"ms": N} sleeps N ms; with "until_change": true it
    ends early once the screen changed and settled."""
    wait_ms = args.get("ms", 500)
    if isinstance(wait_ms, bool) or not isinstance(wait_ms, (int, float)) or \
            not 0 <= wait_ms <= 30000:
        return err_result("wait: ms must be a number from 0 to 30000.")
    if args.get("until_change"):
        settle_begin(ctx)
        changed = settle(ctx, wait_s=wait_ms / 1000.0)
        return {"content": [{"type": "text", "text":
                             "changed." if changed else "nothing changed."}]}
    end = time.monotonic() + wait_ms / 1000.0
    while time.monotonic() < end and not ctx.get("stopped"):
        time.sleep(min(0.05, max(0.0, end - time.monotonic())))
    return {"content": [{"type": "text", "text": "waited."}]}


def tool_run_actions(args, ctx):
    """run_actions(actions, look_after=True): several actions, one picture."""
    actions = args.get("actions")
    if not isinstance(actions, list) or not actions:
        return err_result('actions must be a non-empty list of '
                          '{"tool": NAME, "args": {...}}.')
    if len(actions) > 100:
        return err_result("at most 100 actions per call.")
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    for i, action in enumerate(actions, 1):  # check them all before acting
        if not isinstance(action, dict) or action.get("tool") not in BATCH_TOOLS:
            return err_result("action %d: tool must be one of %s; nothing ran."
                              % (i, ", ".join(BATCH_TOOLS)))
        if not isinstance(action.get("args") or {}, dict):
            return err_result("action %d: args must be an object; nothing ran."
                              % i)
        if "settle" in action and not isinstance(action["settle"], bool):
            return err_result("action %d: settle must be true or false; "
                              "nothing ran." % i)
    failure = None
    for i, action in enumerate(actions, 1):
        if ctx.get("stopped"):
            return err_result(STOP_MESSAGE)
        last = i == len(actions)
        wait = (look_after and not ctx.get("stopped")) if last else \
            _settle_after(action, actions[i])
        sub = dict(action.get("args") or {})
        if action["tool"] in LOOK_AFTER_TOOLS:
            sub["look_after"] = False
        cue_key(ctx, action["tool"], sub)
        if wait:
            settle_begin(ctx)
        else:
            ctx.pop("_nav", None)
        func = batch_wait if action["tool"] == "wait" else \
            TOOL_FUNCS[action["tool"]]
        result = func(sub, ctx)
        if result.get("isError"):
            failure = "action %d of %d (%s) failed: %s" % (
                i, len(actions), action["tool"], _text_of(result))
            break
        if wait and not last:
            settle(ctx)  # a launcher or menu opens before the next key
            if action["tool"] == "open_app":
                note_focus(ctx)
    done = i - 1 if failure else len(actions)
    text = failure or "ran %d actions." % done
    if failure and done:
        text += " The %d before it ran." % done
    if not look_after or ctx.get("stopped"):
        return err_result(text) if failure else \
            {"content": [{"type": "text", "text": text}]}
    if failure:
        settle(ctx)
        picture = tool_look({"small": look_after == "small"}, ctx)
    else:
        picture = finish(ctx, look_after, text)
    if picture.get("content") and picture["content"][0].get("type") == "image":
        picture["content"].insert(0, {"type": "text", "text": text})
    if failure:
        picture["isError"] = True
    return picture


RUN_CODE_NAMES = ("grab", "click", "move", "drag", "scroll", "type_text",
                  "press", "windows", "focus", "elements", "settle", "wait")
RUN_CODE_DIR = os.path.join(os.environ["XDG_RUNTIME_DIR"], "qwen-hands-work") \
    if os.path.isdir(os.environ.get("XDG_RUNTIME_DIR") or "/nonexistent") \
    else os.path.join(os.path.expanduser("~"), ".local", "share",
                      "qwen-hands", "work")  # RAM when there is a runtime dir


if sys.platform == "darwin":  # this user's temporary folder, not the home
    RUN_CODE_DIR = os.path.join(tempfile.gettempdir(), "qwen-hands-work")


def write_new(path, data):
    """Write a new file. The program in the sandbox can put a link or a pipe
    at `path`: never follow it, or its target would be overwritten."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


SKILLS_DIR = os.path.join(os.path.expanduser("~"), ".local", "share",
                          "qwen-hands", "skills")
SKILL_NAME_RE = r"[a-z0-9_]{1,40}"


def list_skills():
    """[(name, first comment line)] of the saved run_code skills."""
    import re
    out = []
    try:
        names = sorted(os.listdir(SKILLS_DIR))
    except OSError:
        return out
    for fname in names:
        name = fname[:-3]
        if not fname.endswith(".py") or not re.fullmatch(SKILL_NAME_RE, name):
            continue
        about = ""
        try:
            with open(os.path.join(SKILLS_DIR, fname), encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        if line.lstrip().startswith("#"):
                            about = line.strip().lstrip("#").strip()[:120]
                        break
        except (OSError, UnicodeDecodeError):
            continue
        out.append((name, about))
    return out


def skills_text():
    skills = list_skills()
    if not skills:
        return "No skills are saved yet."
    return "Saved skills: " + "; ".join(
        "%s (%s)" % (n, a) if a else n for n, a in skills) + "."


def tools_for_list():
    """TOOLS, with the saved skills named in run_code's description."""
    tools = []
    for tool in TOOLS:
        if tool["name"] == "run_code":
            tool = dict(tool)
            tool["description"] += "\n" + skills_text()
        tools.append(tool)
    return tools


def tool_run_code(args, ctx):
    """run_code(code | skill, args, save_as, window, timeout_s, look_after):
    a sandboxed program with an `api`."""
    import re
    try:
        import qh_sandbox
    except ImportError:
        return err_result("run_code needs qh_sandbox.py next to qwen_hands.py.")
    code = args.get("code")
    skill = args.get("skill")
    save_as = args.get("save_as")
    inputs = args.get("args", {})
    if skill is not None:
        if code is not None:
            return err_result("give code or skill, not both.")
        if not isinstance(skill, str) or not re.fullmatch(SKILL_NAME_RE, skill):
            return err_result("skill must be a saved skill's name. "
                              + skills_text())
        try:
            with open(os.path.join(SKILLS_DIR, skill + ".py"),
                      encoding="utf-8") as f:
                code = f.read()
        except OSError:
            return err_result("no skill named %r. %s" % (skill, skills_text()))
    if not isinstance(code, str) or not code.strip():
        return err_result("code must be a non-empty string of Python.")
    if len(code) > 20000:
        return err_result("code is too long (at most 20000 characters).")
    if save_as is not None and (not isinstance(save_as, str) or
                                not re.fullmatch(SKILL_NAME_RE, save_as)):
        return err_result("save_as must be 1-40 characters of a-z, 0-9 or _.")
    if not isinstance(inputs, dict):
        return err_result("args must be an object.")
    try:
        args_line = "args = __import__('json').loads(%r)\n" % json.dumps(inputs)
    except (TypeError, ValueError):
        return err_result("args must be plain JSON values.")
    timeout_s = args.get("timeout_s", 60)
    if not isinstance(timeout_s, (int, float)) or not 1 <= timeout_s <= 600:
        return err_result("timeout_s must be a number from 1 to 600.")
    look_after = look_after_arg(args)
    if look_after is None:
        return err_result(LOOK_AFTER_ERROR)
    window = args.get("window")
    if window is not None:
        if not isinstance(window, int) or isinstance(window, bool):
            return err_result("window must be a window id from windows().")
        r = tool_focus({"id": window, "look_after": False}, ctx)
        if r.get("isError"):
            return r
    fake = ctx["fake"]
    screen = ctx["screen"]
    map_ = ctx["map"]
    screen.ensure()
    saved = (map_.rect, map_.img_w, map_.img_h)
    start_win = focused_window(ctx, fresh=True) or {}
    guard = {"moved": None}
    os.makedirs(RUN_CODE_DIR, exist_ok=True)

    def check_focus():
        """Stop the program if focus left the window it started in."""
        if guard["moved"]:
            raise RuntimeError(guard["moved"])
        now = focused_window(ctx) or {}
        if now.get("id") != start_win.get("id"):
            now = focused_window(ctx, fresh=True) or {}  # not a stale event
        same_app = now.get("id") is not None and (
            (now.get("pid") and now.get("pid") == start_win.get("pid")) or
            (now.get("app_id") and now.get("app_id") == start_win.get("app_id")))
        if same_app:  # a dialog of the program's own app: follow it
            start_win.clear()
            start_win.update(now)
        elif now.get("id") != start_win.get("id"):
            guard["moved"] = ("focus moved from %r to %r; program stopped so "
                              "its input does not land in the wrong window. "
                              "Focus the right window and run it again."
                              % (start_win.get("title"), now.get("title")))
            raise RuntimeError(guard["moved"])

    def screen_map():  # picture coordinates == screen pixels inside run_code
        map_.rect = (0, 0, screen.width, screen.height)
        map_.img_w, map_.img_h = screen.width, screen.height

    def handler(name, a):
        screen_map()
        if name == "wait":
            time.sleep(min(max(float(a.get("ms", 100)), 0), 10000) / 1000.0)
            return None
        if name == "settle":
            settle(ctx)
            return None
        if name == "grab":
            region = a.get("region") or [0, 0, screen.width, screen.height]
            if not (isinstance(region, list) and len(region) == 4 and
                    all(isinstance(v, (int, float)) for v in region)):
                raise ValueError("region must be [x, y, w, h] in screen pixels")
            x, y, w, h = [int(round(v)) for v in region]
            x, y = max(0, x), max(0, y)
            w, h = min(w, screen.width - x), min(h, screen.height - y)
            if w < 1 or h < 1:
                raise ValueError("region is outside the screen")
            raw = capture(ctx, x, y, w, h)
            # lossless: the raw capture goes through the shared work folder
            ext = ".ppm" if raw[:2] == b"P6" else ".png"
            write_new(os.path.join(RUN_CODE_DIR, ".grab" + ext), raw)
            return {"image_path": "/work/.grab" + ext,
                    "x": x, "y": y, "w": w, "h": h}
        if name in ("click", "drag", "scroll", "type_text", "press"):
            check_focus()
        sub = dict(a)
        if name in LOOK_AFTER_TOOLS:
            sub["look_after"] = False
        cue_key(ctx, name, sub)
        ctx.pop("_nav", None)
        result = TOOL_FUNCS[name](sub, ctx)
        if name == "focus" and not result.get("isError"):
            start_win.clear()
            start_win.update(focused_window(ctx, fresh=True) or {})
        if result.get("isError"):
            raise RuntimeError(_text_of(result))
        return _text_of(result)

    ctx["_in_code"] = True
    try:
        res = qh_sandbox.run(args_line + code, handler, RUN_CODE_NAMES,
                             RUN_CODE_DIR, timeout_s=float(timeout_s),
                             stopped=lambda: bool(ctx.get("stopped") or
                                                  guard["moved"]),
                             skills=SKILLS_DIR)
    finally:
        ctx.pop("_in_code", None)
        map_.rect, map_.img_w, map_.img_h = saved
        if sys.platform == "darwin":  # on disk there, not in RAM: no traces
            for ext in (".ppm", ".png"):
                try:
                    os.unlink(os.path.join(RUN_CODE_DIR, ".grab" + ext))
                except OSError:
                    pass
    note_focus(ctx)
    text = "run_code: %s in %.1f s, %d api calls.\n%s" % (
        res["reason"], res["seconds"], res["calls"], res["output"])
    if guard["moved"]:
        text = guard["moved"] + "\n" + text
    if save_as and res["ok"]:
        try:
            os.makedirs(SKILLS_DIR, exist_ok=True)
            path = os.path.join(SKILLS_DIR, save_as + ".py")
            replaced = os.path.exists(path)
            with open(path, "w", encoding="utf-8") as f:
                f.write(code.rstrip() + "\n")
            text += "\n%s skill %r: run it with skill=%r." % (
                "Replaced the old" if replaced else "Saved as", save_as,
                save_as)
        except OSError as e:
            text += "\nCould not save the skill (%s)." % e
    elif save_as:
        text += "\nNot saved as a skill: the program did not finish cleanly."
    text = text.rstrip()
    if not look_after or ctx.get("stopped"):
        return {"content": [{"type": "text", "text": text}],
                "isError": not res["ok"]}
    settle(ctx)
    picture = tool_look({"small": look_after == "small"}, ctx)
    if picture.get("isError"):
        return {"content": [{"type": "text", "text": text}],
                "isError": not res["ok"]}
    picture["content"].insert(0, {"type": "text", "text": text})
    picture["isError"] = not res["ok"]
    return picture


def focused_window_rect(ctx):
    """(screen rect of the focused window, None) or (None, error text)."""
    win = focused_window(ctx, fresh=True)
    if not win:
        return None, "no window has the focus."
    size = (win.get("layout") or {}).get("window_size")
    if not (isinstance(size, (list, tuple)) and len(size) == 2):
        return None, "the focused window's size is unknown; use region."
    ox, oy, error = window_origin(ctx, win)
    if error:
        return None, error
    screen = ctx["screen"]
    x0, y0 = max(0, int(ox)), max(0, int(oy))
    x1 = min(screen.width, int(ox + size[0]))
    y1 = min(screen.height, int(oy + size[1]))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None, "the focused window is not on the screen."
    return (x0, y0, x1 - x0, y1 - y0), None


def tool_look_screen(args, ctx):
    """The look tool: with no region it shows the whole screen again (a
    zoomed region is never sticky). The picture after an action uses
    tool_look directly and keeps the current region."""
    map_ = ctx["map"]
    before = (map_.rect, map_.img_w, map_.img_h)
    window = args.get("window", False)
    if not isinstance(window, bool):
        return err_result("window must be true or false.")
    wait_ms = args.get("wait_change_ms")
    if wait_ms is not None and (isinstance(wait_ms, bool) or
                                not isinstance(wait_ms, (int, float)) or
                                not 0 < wait_ms <= 30000):
        return err_result("wait_change_ms must be a number from 1 to 30000.")
    note = None
    if wait_ms is not None and not ctx.get("stopped"):
        settle_begin(ctx)
        start = time.monotonic()
        changed = settle(ctx, wait_s=wait_ms / 1000.0)
        note = ("The screen changed after %.1f s." % (time.monotonic() - start)
                if changed else "Nothing changed in %d ms." % wait_ms)
    ctx.pop("_auto_crop", None)
    if window and not ctx.get("stopped"):
        rect, error = focused_window_rect(ctx)
        if error:
            return err_result(error)
        ctx["_look_rect"] = rect
    elif args.get("region") is None and not ctx.get("stopped"):
        map_.refresh_default()
    result = tool_look(args, ctx)
    if note and not result.get("isError"):
        result["content"][-1]["text"] = note + " " + result["content"][-1]["text"]
    if result.get("isError"):  # nothing was seen: keep the old map
        map_.rect, map_.img_w, map_.img_h = before
    return result


TOOL_FUNCS = {
    "look": tool_look_screen,
    "windows": tool_windows,
    "focus": tool_focus,
    "open_app": tool_open_app,
    "move": tool_move,
    "click": tool_click,
    "elements": tool_elements,
    "drag": tool_drag,
    "scroll": tool_scroll,
    "set_speed": tool_set_speed,
    "type_text": tool_type_text,
    "press": tool_press,
    "run_actions": tool_run_actions,
    "run_code": tool_run_code,
}


# --------------------------------------------------------------------------
# stop: evdev watcher (real mode only)
# --------------------------------------------------------------------------

STOP_WINDOW_S = 0.5       # double-Escape / mouse-move window (SPEC)
STOP_MOVE_COUNTS = 80     # total mouse movement within the window (SPEC)
WATCHER_RESCAN_S = 2.0    # how often to look for newly plugged devices
STOP_REARM_QUIET_S = 3.0  # Enter re-arms only once the AI has been refused nothing this long
STOP_ON_KEYS = os.environ.get("QWEN_HANDS_STOP_ON_KEYS", "1") != "0"


class StopLatch:
    """The user-takeover rules, fed with input events by the watcher
    thread (and by tests, with their own clock and `active`).

    While the bubble is up (a task is under way), mouse movement over
    STOP_MOVE_COUNTS within STOP_WINDOW_S or Escape twice stops it. While a
    tool is running, so does a key, a mouse button, the wheel or a touch
    (QWEN_HANDS_STOP_ON_KEYS=0 leaves keys out). Typing a message to the
    model between its actions does not stop it, and while it is idle
    nothing latches, so your own clicks never block the next task. Enter clears a
    stop, but only once no tool has been refused for STOP_REARM_QUIET_S:
    a model still retrying after the stop cannot be re-armed by an Enter
    you press in another window."""

    def __init__(self, ctx, active=None, clock=time.monotonic, on_stop=None,
                 busy=None):
        self.ctx = ctx
        self.active = active or ai_active      # the bubble is up
        self.busy = busy or active or tool_running  # a tool is running
        self.clock = clock
        self.on_stop = on_stop or (lambda: cue_stopped(ctx))
        self.moves = []
        self.last_esc = None

    def stop(self):
        if not self.ctx.get("stopped"):
            self.ctx["stopped"] = True
            self.ctx["stopped_at"] = self.clock()
            self.on_stop()

    def on_input(self):
        """A key, button, wheel or touch from the user."""
        if self.busy():
            self.stop()

    def on_key(self, name):
        now = self.clock()
        if name == "enter":
            if self.ctx.get("stopped"):
                quiet_since = max(self.ctx.get("stopped_at", 0),
                                  self.ctx.get("refused_at", 0))
                if now - quiet_since >= STOP_REARM_QUIET_S:
                    self.ctx["stopped"] = False
                return
        if name == "esc":
            if self.last_esc is not None and now - self.last_esc <= STOP_WINDOW_S:
                self.last_esc = None
                if self.active():
                    self.stop()
                return
            self.last_esc = now
        if STOP_ON_KEYS:
            self.on_input()

    def on_move(self, amount):
        now = self.clock()
        self.moves = [(t, c) for (t, c) in self.moves if now - t <= STOP_WINDOW_S]
        self.moves.append((now, abs(amount)))
        if sum(c for (_, c) in self.moves) > STOP_MOVE_COUNTS and self.active():
            self.stop()


def tool_running():
    return _cue["running"] > 0


def ai_active():
    """True while a tool runs or the bubble is up (the AI is driving)."""
    return _cue["running"] > 0 or \
        (_cue["last"] and time.monotonic() - _cue["last"] < CUE_IDLE_S)


def watcher_ready(ctx, wait_s=1.5):
    """True once the stop watcher watches at least one real device. Real
    mode refuses to act without it (QWEN_HANDS_ALLOW_NO_STOP=1 allows)."""
    if ctx.get("fake") is not None or os.environ.get("QWEN_HANDS_ALLOW_NO_STOP"):
        return True
    if desktop().name == "macos" and not ctx.get("mac_watcher"):
        # only now: a server that never acts never watches the keyboard
        ctx["mac_watcher"] = threading.Thread(target=_mac_watcher, args=(ctx,),
                                              daemon=True)
        ctx["mac_watcher"].start()
    end = time.monotonic() + wait_s
    while not ctx.get("watching") and time.monotonic() < end:
        time.sleep(0.05)
    return bool(ctx.get("watching"))


def start_evdev_watcher(ctx):
    """Start the daemon thread that watches real mice/keyboards.

    Only ever called when QWEN_HANDS_FAKE is not set (fake mode must
    never touch real devices, and tests run fake mode only).
    """
    t = threading.Thread(target=_evdev_watcher, args=(ctx,), daemon=True)
    t.start()
    return t


def _evdev_watcher(ctx):
    """Watch real input devices and feed a StopLatch.

    The thread only reads which kind of event arrived (a key, a button,
    movement, the wheel, a touch); it never stores or logs which keys.
    ctx["watching"] is True while at least one device is watched.
    """
    try:
        import evdev
    except ImportError:
        log("the evdev package is not installed; the stop watcher is not "
            "running, so acting tools refuse to work")
        return
    ec = evdev.ecodes
    latch = StopLatch(ctx)
    devices = {}     # path -> open InputDevice
    failed = set()   # paths we may not open: logged once, never retried
    next_scan = 0.0
    sel = selectors.DefaultSelector()
    wheels = {getattr(ec, n) for n in ("REL_WHEEL", "REL_HWHEEL",
                                       "REL_WHEEL_HI_RES", "REL_HWHEEL_HI_RES")
              if hasattr(ec, n)}

    def drop(dev):
        try:
            sel.unregister(dev)
        except (KeyError, ValueError):
            pass
        devices.pop(dev.path, None)
        try:
            dev.close()
        except OSError:
            pass
        ctx["watching"] = bool(devices)

    while True:
        try:
            now = time.monotonic()
            if now >= next_scan:
                # notice devices plugged in later, every ~2 s
                next_scan = now + WATCHER_RESCAN_S
                for path in evdev.list_devices():
                    if path in devices or path in failed:
                        continue
                    try:
                        dev = evdev.InputDevice(path)
                    except OSError:
                        failed.add(path)
                        log("cannot open %s for watching; skipping it" % path)
                        continue
                    try:
                        if dev.name == "qwen-hands":
                            dev.close()  # our own virtual device: not a user
                            continue
                    except OSError:
                        pass
                    devices[path] = dev
                    try:
                        sel.register(dev, selectors.EVENT_READ, dev)
                    except (KeyError, ValueError):
                        devices.pop(path, None)
                        try:
                            dev.close()
                        except OSError:
                            pass
                ctx["watching"] = bool(devices)
            # block until an event or the next rescan is due
            timeout = max(0.0, next_scan - time.monotonic())
            for key, _mask in sel.select(timeout=timeout):
                dev = key.data
                try:
                    events = dev.read()
                except OSError:
                    # unplugged or error: drop it; the rescan picks it
                    # up again if it comes back
                    drop(dev)
                    continue
                for ev in events:
                    if ev.type == ec.EV_KEY:
                        if ev.value != 1:  # releases and repeats
                            continue
                        if ev.code == ec.KEY_ESC:
                            latch.on_key("esc")
                        elif ev.code in (ec.KEY_ENTER, ec.KEY_KPENTER):
                            latch.on_key("enter")
                        elif ev.code >= 0x100:  # buttons: mouse, touch, pad
                            latch.on_input()
                        else:
                            latch.on_key("other")
                    elif ev.type == ec.EV_REL:
                        if ev.code in (ec.REL_X, ec.REL_Y):
                            latch.on_move(ev.value)
                        elif ev.code in wheels:
                            latch.on_input()
        except Exception as e:  # a device error must never kill the watcher
            log("stop watcher error: %r" % e)
            time.sleep(WATCHER_RESCAN_S)  # pace a persistently failing loop


MAC_SILENCE_S = 3.5  # qh-mac watch gives a sign of life every second


def _mac_watcher(ctx):
    """The same on a Mac: `qh-mac watch` prints one word per input event of
    the user (never which key, and nothing for events qwen-hands made)."""
    latch = StopLatch(ctx)
    while True:
        p = None
        try:
            p = subprocess.Popen([desktop().path(), "watch"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL)
            watch_words(ctx, latch, p.stdout)
        except Exception as e:  # nothing may end the watcher
            log("stop watcher error: %r" % e)
        ctx["watching"] = False  # acting tools refuse until it is back
        if p is not None:
            p.kill()
            p.wait()
            p.stdin.close()
            p.stdout.close()
        time.sleep(WATCHER_RESCAN_S)


def watch_words(ctx, latch, pipe):
    """Feed the latch from `qh-mac watch` until it ends or falls silent."""
    import select
    buf = b""
    while select.select([pipe], [], [], MAC_SILENCE_S)[0]:
        chunk = os.read(pipe.fileno(), 65536)
        if not chunk:
            return
        *lines, buf = (buf + chunk).split(b"\n")
        for line in lines:
            word, _, amount = line.decode().partition(" ")
            if word == "move":
                latch.on_move(int(amount))
            elif word in ("esc", "enter"):
                latch.on_key(word)
            elif word == "key":
                latch.on_key("other")
            elif word == "input":
                latch.on_input()
            elif word in ("watching", "blind"):
                ctx["watching"] = word == "watching"


# --------------------------------------------------------------------------
# on-screen cue: a bubble at the top centre (Noctalia plugin jdan/timeline)
# --------------------------------------------------------------------------

CUE_IDLE_S = float(os.environ.get("QWEN_HANDS_CUE_IDLE", "30"))  # stays up through reasoning; hides this long after the last action
ACTING_TOOLS = {"move", "click", "drag", "scroll", "type_text", "press",
                "open_app", "focus", "run_actions", "run_code"}
_cue = {"state": None, "last": 0.0, "running": 0, "thread": None,
        "lock": threading.Lock()}


def noctalia_popup():
    return desktop().name == "niri" and shutil.which("noctalia") is not None


class Popup:
    """bubble.qml for desktops without the Noctalia bubble: one `qml`
    process while the AI drives. Needs Qt 6 and layer-shell-qt (both part
    of KDE Plasma)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.count = self.serial = 0
        self.label = ""
        self.path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or
                                 (os.environ.get("TMPDIR") if sys.platform ==
                                  "darwin" else None) or "/tmp",
                                 "qwen-hands-popup-%d" % os.getpid())

    @staticmethod
    def command():
        """The qml runner (on a Mac: qh-mac), or None when the popup cannot
        be shown."""
        if desktop().name == "macos":
            path = desktop().path()
            return path if os.access(path, os.X_OK) else None
        if not os.environ.get("WAYLAND_DISPLAY") or not any(
                os.path.isdir(os.path.join(d, "org/kde/layershell")) for d in
                ("/usr/lib/qt6/qml", "/usr/lib64/qt6/qml",
                 "/usr/lib/x86_64-linux-gnu/qt6/qml")):
            return None
        for c in ("qml6", "/usr/lib/qt6/bin/qml", "/usr/lib64/qt6/bin/qml"):
            if shutil.which(c):
                return shutil.which(c)
        return None

    def _write(self):
        self.count += 1
        with open(self.path + ".new", "w", encoding="utf-8") as f:
            f.write("%d\n%s\n%d\n" % (self.count, self.label, self.serial))
        os.replace(self.path + ".new", self.path)

    def show(self, on):
        with self.lock:
            try:
                running = self.proc is not None and self.proc.poll() is None
                if on and not running:
                    qml = self.command()
                    if qml is None:
                        log("no on-screen popup: install layer-shell-qt and "
                            "qt6-declarative")
                        return
                    self._write()
                    self.proc = subprocess.Popen(
                        [qml, "popup", self.path] if desktop().name == "macos"
                        else [qml, os.path.join(os.path.dirname(os.path.abspath(
                            __file__)), "bubble.qml"), "--", self.path],
                        env=dict(os.environ, QML_XHR_ALLOW_FILE_READ="1",
                                 QT_QPA_PLATFORM="wayland"),
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
                elif not on and self.proc is not None:
                    self.proc.terminate()
                    self.proc.wait(2)
                    self.proc = None
                    os.unlink(self.path)
            except (OSError, subprocess.TimeoutExpired) as e:
                log("popup: %s" % e)

    def key(self, label):
        with self.lock:
            self.label, self.serial = label.replace("\n", " "), self.serial + 1
            self._refresh()

    def beat(self):
        with self.lock:
            self._refresh()

    def _refresh(self):
        if self.proc is not None:
            try:
                self._write()
            except OSError:
                pass


_popup = Popup()


def cue(ctx, state):
    """Show "busy", "stopped" or "idle" on screen. Real mode only; it
    never blocks and never fails (no Noctalia = no bubble)."""
    if ctx.get("fake") or os.environ.get("QWEN_HANDS_NO_CUE"):
        return
    with _cue["lock"]:
        if state == _cue["state"]:
            return
        _cue["state"] = state
        if _cue["thread"] is None:  # hides the bubble later
            _cue["thread"] = threading.Thread(target=_cue_idler, args=(ctx,),
                                              daemon=True)
            _cue["thread"].start()
            import atexit
            atexit.register(lambda: cue(ctx, "idle"))  # never leave it up
    commands = []
    if noctalia_popup():
        commands.append(["noctalia", "msg", "plugin", "jdan/timeline:timeline",
                         "all", "hands", state])
    else:
        _popup.show(state == "busy")
    # the green qwen-hands cursor while the AI drives, the user's own after
    if state in ("busy", "idle") and desktop().name == "niri" and \
            shutil.which("qh-cursor"):
        commands.append(["qh-cursor", "on" if state == "busy" else "off"])
    for argv in commands:
        try:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            threading.Thread(target=p.wait, daemon=True).start()  # no zombies
        except OSError:
            pass


KEY_GLYPHS = {"up": "↑", "down": "↓", "left": "←", "right": "→",
              "return": "⏎", "enter": "⏎", "backspace": "⌫", "escape": "Esc",
              "esc": "Esc", "tab": "Tab", "space": "Space", "delete": "Del"}


def action_label(name, args):
    """Short text for the on-screen key caps, or None to show nothing."""
    try:
        if name == "press":
            parts = str(args.get("keys", "")).split("+")
            return "+".join(KEY_GLYPHS.get(p.lower(), p[:1].upper() + p[1:])
                            for p in parts if p)
        if name == "type_text":
            text = str(args.get("text", "")).replace("\n", "⏎")
            return "\u201c%s\u201d" % (text if len(text) <= 18 else text[:17] + "…")
        if name == "click":
            count = args.get("count", 1)
            kind = {2: "double click", 3: "triple click"}.get(count, "click")
            button = args.get("button", "left")
            return kind if button == "left" else "%s %s" % (button, kind)
        if name == "scroll":
            amount = args.get("amount", args.get("notches", 0)) or 0
            return "scroll " + ("↑" if amount > 0 else "↓")
        if name in ("drag", "open_app"):
            return name.replace("_", " ")
    except (AttributeError, TypeError):
        pass
    return None


def cue_key(ctx, name, args):
    """Show the action just sent as a key cap in the bubble (real mode)."""
    ctx["_acts"] = ctx.get("_acts", 0) + 1
    if ctx.get("fake") or os.environ.get("QWEN_HANDS_NO_CUE"):
        return
    label = action_label(name, args if isinstance(args, dict) else {})
    now = time.monotonic()
    if not label or now - _cue.get("key_at", 0) < 0.05:
        return  # a fast program: at most 20 caps a second
    _cue["key_at"] = now
    if not noctalia_popup():
        _popup.key(label)
        return
    try:
        p = subprocess.Popen(
            ["noctalia", "msg", "plugin", "jdan/timeline:timeline", "all",
             "hands-key", label], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError:
        pass


def _cue_idler(ctx):
    while True:
        time.sleep(0.5)
        _popup.beat()
        now = time.monotonic()
        if _cue["state"] == "busy" and _cue["running"] == 0 and \
                now - _cue["last"] > CUE_IDLE_S:
            cue(ctx, "idle")
        elif _cue["state"] == "stopped" and \
                now - _cue.get("stopped_at", now) > 30:
            cue(ctx, "idle")  # hide the red bubble; tools still refuse


def cue_stopped(ctx, force=False):
    """Red bubble, but only if Qwen was acting (or force): moving your
    mouse while Qwen is idle must not pop anything up."""
    if force or _cue["state"] == "busy":
        _cue["stopped_at"] = time.monotonic()
        cue(ctx, "idle")  # the user took over: the bubble goes away
        on_stop_hook(ctx)


def on_stop_hook(ctx):
    """Run QWEN_HANDS_ON_STOP (a shell command) when the user takes over
    while the AI was acting, e.g. to end a demo recording. Real mode only."""
    command = os.environ.get("QWEN_HANDS_ON_STOP")
    if not command or ctx.get("fake"):
        return
    try:
        p = subprocess.Popen(["sh", "-c", command], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError as e:
        log("QWEN_HANDS_ON_STOP failed: %s" % e)


def cue_action(ctx, starting):
    """Called around every acting tool: busy while it runs, idle later."""
    if ctx.get("fake"):
        return
    _cue["running"] += 1 if starting else -1
    _cue["last"] = time.monotonic()
    if starting:
        cue(ctx, "busy")


# --------------------------------------------------------------------------
# protocol
# --------------------------------------------------------------------------

def start_capture_helper():
    """The persistent screen-capture helper (capture/qh-capture), or None
    when it is not built or QWEN_HANDS_CAPTURE=grim."""
    if os.environ.get("QWEN_HANDS_CAPTURE") == "grim":
        return None
    here = os.path.dirname(os.path.abspath(__file__))
    if not os.access(os.path.join(here, "capture", "qh-capture"), os.X_OK):
        return None
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "qh_capture_client", os.path.join(here, "capture", "client.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        env = dict(os.environ)
        name = primary_output_name()
        if name:
            env["QH_CAPTURE_OUTPUT"] = name  # the screen qwen-hands maps to
        return CaptureAdapter(module.Capture(env=env))
    except Exception as e:
        log("capture helper unavailable (%s); using grim" % e)
        return None


def start_kwin_helper():
    """capture/qh-kwin when it is built and KWin lets it take pictures."""
    import qh_desktop
    try:
        cap = qh_desktop.load_client("qh-kwin")
        if cap is None:
            log("capture/qh-kwin is not built (run install.sh): slow pictures")
            return None
        cap.grab(0, 0, 8, 8)
        return CaptureAdapter(cap)
    except Exception as e:
        log("KWin refuses fast pictures (%s); run install.sh. Using "
            "spectacle" % e)
        return None


class MacCamera:
    """qh-mac's pictures. "fine": it can give every pixel of a Retina
    display, scaled to the picture the model gets."""
    fine = True

    def grab_ppm(self, x, y, w, h, side=None):
        return desktop().capture(x, y, w, h, side)

    def wait(self, x, y, w, h, timeout_ms):
        return desktop().camera().wait(x, y, w, h, timeout_ms)


class CaptureAdapter:
    """Gives the helper's raw RGB frames the PPM shape grim returns."""

    def __init__(self, cap):
        self.cap = cap

    def grab_ppm(self, x, y, w, h):
        gw, gh, rgb = self.cap.grab(x, y, w, h)
        return b"P6\n%d %d\n255\n" % (gw, gh) + bytes(rgb)

    def wait(self, x, y, w, h, timeout_ms):
        return self.cap.wait(x, y, w, h, timeout_ms)


def make_context(fake_path):
    fake = Fake(fake_path) if fake_path else None
    screen = Screen(fake)
    ctx = {"fake": fake, "screen": screen, "map": Map(screen, fake),
           "marks": [], "stopped": False}
    ctx["pointer"] = MacPointer(ctx) if fake is None and \
        desktop().name == "macos" else Pointer(ctx)
    ctx["pointer"].warm_up()
    if fake is None:
        name = desktop().name
        if name == "niri":
            ctx["niri_watch"] = NiriWatch().start()
        if name in ("niri", "sway", "hyprland", "generic"):  # wlr-screencopy
            ctx["capture"] = start_capture_helper()
        elif name == "kde":
            ctx["capture"] = start_kwin_helper()
        elif name == "macos":
            ctx["capture"] = MacCamera()
    ctx["speed"] = resolve_speed()  # read the speed once at server start
    ctx["_speed_mtime"] = speed_file_mtime(SPEED_FILE)
    return ctx


SERVER_INSTRUCTIONS = (
    "qwen-hands drives the user's real mouse and keyboard. Each model turn "
    "is slow, so plan several steps per turn: put a known sequence (open "
    "the launcher, type, press Return, click) in one run_actions call, and "
    "use run_code for loops or for anything mechanical that needs no "
    "judgment between steps (pass window= so input cannot land in another "
    "window). Save a program you will reuse with run_code(save_as=NAME) and "
    "call it later with run_code(skill=NAME, args={...}). Look only at the "
    "region you need, and use look_after=\"small\" or false when a full "
    "picture is not needed. The user stops you by moving the mouse or "
    "pressing Esc twice.")
if sys.platform == "darwin":
    SERVER_INSTRUCTIONS += (
        " This is a Mac: super is the Command key and alt is Option, so copy "
        "is super+c and Spotlight is super+space. open_app takes an app's "
        "name, e.g. Safari.")


def handle(msg, ctx):
    """One JSON-RPC request/notification -> response dict, or None."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"}}

    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    is_request = "id" in msg and msg["id"] is not None

    if not isinstance(method, str):
        if is_request:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "error": {"code": -32600, "message": "Invalid Request"}}
        return None

    if method == "initialize":
        pv = params.get("protocolVersion") if isinstance(params, dict) else None
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": pv if isinstance(pv, str) else "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "qwen-hands", "version": "0.1.0"},
            "instructions": SERVER_INSTRUCTIONS,
        }}

    if method == "notifications/initialized":
        return None  # notification, no reply

    if method in ("test/stop", "test/enter"):
        # Test hooks that act like the user's stop / Enter; accepted in
        # every mode. No arguments; unknown params are ignored.
        ctx["stopped"] = method == "test/stop"
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}} \
            if is_request else None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}} \
            if is_request else None

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id,
                "result": {"tools": tools_for_list()}} if is_request else None

    if method == "tools/call":
        if not is_request:
            return None
        name = params.get("name") if isinstance(params, dict) else None
        if not isinstance(name, str) or name not in TOOL_FUNCS:
            known = ", ".join(t["name"] for t in TOOLS)
            return {"jsonrpc": "2.0", "id": msg_id, "result": err_result(
                "unknown tool %r; known tools: %s." % (name, known))}
        if ctx.get("stopped") and name != "windows":
            # The user took over: every tool but `windows` refuses.
            ctx["refused_at"] = time.monotonic()
            cue_stopped(ctx, force=True)
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": err_result(STOP_MESSAGE)}
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return {"jsonrpc": "2.0", "id": msg_id, "result": err_result(
                "arguments must be an object; call the tool again with "
                "correct arguments.")}
        refresh_speed(ctx)  # pick up speed-file changes, once per call
        acting = name in ACTING_TOOLS
        if acting and not watcher_ready(ctx):
            if desktop().name == "macos":
                return {"jsonrpc": "2.0", "id": msg_id, "result": err_result(
                    "the stop watcher is not running, so the user could not "
                    "stop you: refusing to act. Tell the user to allow the "
                    "app this server runs in (their terminal) in System "
                    "Settings > Privacy & Security > Input Monitoring, and "
                    "to run check.py.")}
            return {"jsonrpc": "2.0", "id": msg_id, "result": err_result(
                "the stop watcher is not running (no input device can be "
                "read), so the user could not stop you: refusing to act. "
                "Tell the user to add themselves to the input group, or to "
                "set QWEN_HANDS_ALLOW_NO_STOP=1.")}
        if acting:
            cue_action(ctx, True)
            cue_key(ctx, name, arguments)
            if name not in ("run_actions", "run_code", "move") and \
                    look_after_arg(arguments):
                settle_begin(ctx)  # so settle() knows what "no change" is
        try:
            result = TOOL_FUNCS[name](arguments, ctx)
        except Exception as e:  # never crash on bad input
            log("tool %s crashed: %r" % (name, e))
            result = err_result("tool %s failed unexpectedly (%s); try "
                                "again." % (name, e))
        finally:
            if acting:
                cue_action(ctx, False)
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    # unknown method
    if is_request:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601,
                          "message": "Method not found: %s" % method}}
    return None  # unknown notification: ignore


def _reader(ctx, out_q, stdout_lock):
    """Daemon thread: read stdin lines and deliver them to the main loop.

    test/stop and test/enter are intercepted here and flip the ctx flag
    IMMEDIATELY, so a stop reaches a running tool call mid-call. Every
    other line goes on the queue, in order, for the main loop. A parse
    error is queued as a ready-made -32700 response; EOF (or any crash in
    this thread) puts a sentinel on the queue so the main loop can shut
    down instead of waiting forever.
    """
    try:
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as e:
                out_q.put(("parse_error", {"jsonrpc": "2.0", "id": None,
                                           "error": {"code": -32700,
                                                     "message": "Parse error: %s"
                                                                % e}}))
                continue
            if isinstance(msg, dict) and msg.get("method") in ("test/stop",
                                                               "test/enter"):
                ctx["stopped"] = msg["method"] == "test/stop"
                if "id" in msg and msg["id"] is not None:  # only if it has one
                    with stdout_lock:
                        sys.stdout.write(json.dumps(
                            {"jsonrpc": "2.0", "id": msg["id"],
                             "result": {}}) + "\n")
                        sys.stdout.flush()
                continue
            out_q.put(("msg", msg))
    finally:
        # EOF, or any crash in this thread: shut the server down. Without
        # this the main loop would block on out_q.get() forever.
        out_q.put(None)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    fake_path = os.environ.get("QWEN_HANDS_FAKE")
    if fake_path:
        log("fake mode: logging to %s" % fake_path)
    ctx = make_context(fake_path)
    if not fake_path:
        # Real mode only: watch real mice/keyboards for a user takeover.
        # Fake mode never touches real devices, so never start it there.
        if desktop().name != "macos":  # there: with the first action
            start_evdev_watcher(ctx)

    out_q = queue.Queue()
    stdout_lock = threading.Lock()
    reader = threading.Thread(target=_reader, args=(ctx, out_q, stdout_lock),
                              daemon=True)
    reader.start()

    while True:
        item = out_q.get()
        if item is None:
            break  # stdin EOF: shut the server down
        kind, payload = item
        if kind == "parse_error":
            with stdout_lock:
                sys.stdout.write(json.dumps(payload) + "\n")
                sys.stdout.flush()
            continue
        msg = payload
        try:
            resp = handle(msg, ctx)
        except Exception as e:  # belt and suspenders: never crash
            log("handler crashed: %r" % e)
            resp = {"jsonrpc": "2.0", "id": (msg.get("id")
                                             if isinstance(msg, dict) else None),
                    "error": {"code": -32603, "message": "Internal error"}}
        if resp is not None:
            with stdout_lock:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


if __name__ == "__main__":
    main()