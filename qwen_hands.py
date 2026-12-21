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
import selectors
import shlex
import shutil
import subprocess
import sys
import threading
import time

from PIL import Image, ImageDraw

MAX_SIDE = 1280  # longest side of a picture, in pixels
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


def ms(ctx, key):
    """Delay for `key` at the context's speed, in seconds."""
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


def find_elements(ctx):
    """The focused window's elements; (elements, error), one is None."""
    if ctx.get("fake") is not None:
        return load_fake_elements()
    return real_elements(ctx)


def find_element(ctx, name):
    """The element named `name` (the first match); (element, error)."""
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

def real_niri(*args):
    """Run `niri msg ...` (or the whole argv when not starting with msg)."""
    cmd = ["niri"] + list(args)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if p.returncode != 0:
        raise RuntimeError("niri failed: %s" % (p.stderr or p.stdout).strip())
    return p.stdout


def real_grim(x, y, w, h):
    """grim -t ppm -g 'x,y WxH' -  -> PPM bytes."""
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
    """Detached spawn through niri: niri msg action spawn -- argv..."""
    subprocess.run(["niri", "msg", "action", "spawn", "--"] + argv,
                   capture_output=True, timeout=10)


def real_wtype(argv):
    """Run a fully built `wtype ...` argv; non-zero exit is an error."""
    p = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    if p.returncode != 0:
        raise RuntimeError("wtype failed: %s" % (p.stderr or p.stdout).strip())


def real_run_detached(argv):
    subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


# --------------------------------------------------------------------------
# coordinate mapping
# --------------------------------------------------------------------------

class Screen:
    """Logical screen size from `niri msg -j outputs`."""

    def __init__(self, fake):
        self.fake = fake
        self.width = 0
        self.height = 0

    def ensure(self):
        if self.width and self.height:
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

    def __init__(self, ctx):
        self.ctx = ctx
        self.fake = ctx["fake"]
        self.evdev = None  # evdev module, imported only for real use
        self.ui = None     # evdev.UInput, created lazily by ensure()
        self.x = None      # last known pointer position, screen pixels
        self.y = None
        self._ensure_lock = threading.Lock()

    def ensure(self):
        """Create the UInput device on first real use (never in fake mode)."""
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

        self.ui = evdev.UInput({
            evdev.ecodes.EV_ABS: [abs_code(evdev.ecodes.ABS_X, screen.width - 1),
                           abs_code(evdev.ecodes.ABS_Y, screen.height - 1)],
            evdev.ecodes.EV_KEY: [evdev.ecodes.BTN_LEFT, evdev.ecodes.BTN_RIGHT,
                           evdev.ecodes.BTN_MIDDLE],
            evdev.ecodes.EV_REL: [evdev.ecodes.REL_WHEEL],
        }, name="qwen-hands")
        time.sleep(0.5)  # let the compositor pick up the new device, or the first moves are lost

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
    if region is None:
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
        label_thread = threading.Thread(
            target=lambda: label.setdefault("v", focused_label(ctx)), daemon=True)
        label_thread.start()
    try:
        png = fake.grim(gx, gy, gw, gh) if fake else real_grim(gx, gy, gw, gh)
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

    map_.set_picture((gx, gy, gw, gh), src_w, src_h)
    ctx["marks"] = []  # the picture changed: old marks must not resolve

    marks = []
    if marks_wanted:
        elements, error = find_elements(ctx)
        if error:
            return err_result(error)
        png, marks = draw_marks(png, elements, map_)
        ctx["marks"] = marks  # click(mark=N) resolves these

    if label_thread is not None:
        label_thread.join(2)
    text = "%dx%d px, focused window: %s" % (
        src_w, src_h, label["v"] if "v" in label else focused_label(ctx))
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


def focused_window(ctx):
    fake = ctx["fake"]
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
    cache = ctx.setdefault("win_origins", {})
    if key in cache:
        return cache[key]
    origin = _find_window_origin(ctx, fake, win, layout)
    cache[key] = origin
    return origin


def _find_window_origin(ctx, fake, win, layout):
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
            else:
                real_niri(*cmd)
            shot = clip_get("image/png")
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
                              dtype=np.int16) if factor > 1 else None
    small_window = None
    if factor > 1:
        small_window = np.asarray(window.resize((cw, ch)), dtype=np.int16)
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
        arr = np.asarray(screen, dtype=np.int16)
        warr = np.asarray(window, dtype=np.int16)
        best = None
        for y in range(ry0, ry1 + 1):
            for x in range(rx0, rx1 + 1):
                diff = int(((arr[y:y + wh, x:x + ww] - warr) ** 2).sum())
                if best is None or diff < best:
                    best, best_xy = diff, (x, y)
    else:
        arr = np.asarray(screen, dtype=np.int16)
        warr = np.asarray(window, dtype=np.int16)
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
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")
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
    # the new window sits somewhere else on screen: old origin guesses
    # are stale, so the next elements()/click(mark=N) recomputes them
    ctx.pop("win_origins", None)
    if look_after:
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
    return {"content": [{"type": "text", "text": "focused window %d" % wid}]}


def tool_open_app(args, ctx):
    fake = ctx["fake"]
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")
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
    try:
        if fake:
            fake.spawn(argv)
        else:
            real_spawn(argv)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        return err_result("could not start the program (%s); check the "
                          "command and try again." % e)
    if look_after:
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
    return {"content": [{"type": "text", "text": "started: %s" % command}]}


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
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")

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
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
    where = ("element \"%s\"" % element) if element is not None \
        else ("mark %d" % mark) if mark is not None \
        else "%d point(s)" % len(targets)
    return {"content": [{"type": "text",
                         "text": "clicked %d time(s) at %s with the %s "
                                 "button." % (count, where, button)}]}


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
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")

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
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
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
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")
    try:
        sx, sy = map_.check(x, y)
    except ValueError as e:
        return err_result(str(e))

    pointer.move(sx, sy)
    pointer.wheel(-amount)  # SPEC: positive amount = down; wheel: + is up
    if look_after:
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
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


def tool_type_text(args, ctx):
    """type_text(text, look_after=True): type text through wtype.

    Each character goes out with a per-speed gap (`wtype -d <ms>`).
    wtype does not handle "\\n" reliably, so the text is split into
    lines and Return is pressed between the chunks instead.
    """
    text = args.get("text")
    if not isinstance(text, str) or not text:
        return err_result("text must be a non-empty string.")
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")
    delay = str(int(round(ms(ctx, "type_delay_ms") * 1000)))
    argv_list = []
    for i, chunk in enumerate(text.split("\n")):
        if i:  # wtype gets "\n" wrong; press Return between lines instead
            argv_list.append(["wtype", "-k", "Return"])
        if chunk:
            argv_list.append(["wtype", "-d", delay, "--", chunk])
    failure = run_wtype(argv_list, ctx)
    if failure:
        return failure
    if look_after:
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
    return {"content": [{"type": "text",
                         "text": "typed %d character(s)." % len(text)}]}


KNOWN_MODIFIERS = ("ctrl", "shift", "alt", "super")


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
    look_after = args.get("look_after", True)
    if not isinstance(look_after, bool):
        return err_result("look_after must be true or false.")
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
        record_delay(ctx, "settle_ms")
        time.sleep(ms(ctx, "settle_ms"))
        return tool_look({}, ctx)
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

TOOLS = [
    {
        "name": "look",
        "description": "Screenshot of the screen (or of a region of the "
                       "last picture, given in that picture's pixels). "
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
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
            },
            "required": ["id"],
        },
    },
    {
        "name": "open_app",
        "description": "Start a program detached, e.g. \"firefox\".",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string",
                            "description": "program to run"},
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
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
        "description": "Click one or more points in order, gliding between "
                       "them, or one element by name or by mark number "
                       "from the last look(marks=True). With look_after "
                       "(the default), waits for the screen to settle and "
                       "returns the same kind of picture as look(), with "
                       "the same region as the last picture.",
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
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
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
        "description": "Press a button at one pixel of the last picture, "
                       "glide to another pixel and release it. The glide "
                       "follows the current speed. With look_after (the "
                       "default), waits for the screen to settle and "
                       "returns the same kind of picture as look(), with "
                       "the same region as the last picture.",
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
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "scroll",
        "description": "Move the pointer to a pixel of the last picture "
                       "and scroll there: a positive amount scrolls down, "
                       "a negative amount up, in wheel notches. With "
                       "look_after (the default), waits for the screen to "
                       "settle and returns the same kind of picture as "
                       "look(), with the same region as the last picture.",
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
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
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
        "description": "Type text with the keyboard. Newlines in the text "
                       "press Return between the lines. With look_after "
                       "(the default), waits for the screen to settle and "
                       "returns the same kind of picture as look().",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "the text to type.",
                },
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "press",
        "description": "Press a key or a modifier combo, e.g. \"Return\", "
                       "\"ctrl+l\" or \"ctrl+shift+s\". Known modifiers: "
                       "ctrl, shift, alt, super. With look_after (the "
                       "default), waits for the screen to settle and "
                       "returns the same kind of picture as look().",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "string",
                    "description": "a key or modifier combo, joined with "
                                   "\"+\", e.g. \"ctrl+shift+s\".",
                },
                "look_after": {
                    "type": "boolean",
                    "description": "when true (the default), waits for the "
                                   "screen to settle, then returns a "
                                   "picture of the same region.",
                },
            },
            "required": ["keys"],
        },
    },
]

TOOL_FUNCS = {
    "look": tool_look,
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
}


# --------------------------------------------------------------------------
# stop: evdev watcher (real mode only)
# --------------------------------------------------------------------------

STOP_WINDOW_S = 0.5       # double-Escape / mouse-move window (SPEC)
STOP_MOVE_COUNTS = 80     # total mouse movement within the window (SPEC)
WATCHER_RESCAN_S = 2.0    # how often to look for newly plugged devices


def start_evdev_watcher(ctx):
    """Start the daemon thread that watches real mice/keyboards.

    Only ever called when QWEN_HANDS_FAKE is not set (fake mode must
    never touch real devices, and tests run fake mode only).
    """
    t = threading.Thread(target=_evdev_watcher, args=(ctx,), daemon=True)
    t.start()
    return t


def _evdev_watcher(ctx):
    """Watch real input devices; flip ctx["stopped"] on user takeover.

    Stop: Escape pressed twice within 0.5 s, or a real mouse moving more
    than 80 counts in total within 0.5 s. Clear: Enter pressed. The
    thread only looks at Escape, Enter and mouse movement; it never
    stores or logs other keys (REL_WHEEL and friends are ignored).
    """
    try:
        import evdev
    except ImportError:
        sys.stderr.write("qwen-hands: the evdev package is not installed; "
                         "the stop watcher is not running\n")
        sys.stderr.flush()
        return
    devices = {}     # path -> open InputDevice
    failed = set()   # paths we may not open: logged once, never retried
    last_esc = None  # time of the last Escape press
    moves = []       # (monotonic time, |dx| + |dy|) in the rolling window
    next_scan = 0.0

    def note(msg):
        sys.stderr.write("qwen-hands: %s\n" % msg)
        sys.stderr.flush()

    sel = selectors.DefaultSelector()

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
                        note("cannot open %s for watching; skipping it"
                             % path)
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
            # block until an event or the next rescan is due
            timeout = max(0.0, next_scan - time.monotonic())
            for key, _mask in sel.select(timeout=timeout):
                dev = key.data
                now = time.monotonic()
                moves = [(t, c) for (t, c) in moves
                         if now - t <= STOP_WINDOW_S]
                try:
                    events = dev.read()
                except OSError:
                    # unplugged or error: drop it; the rescan picks it
                    # up again if it comes back
                    drop(dev)
                    continue
                for ev in events:
                    if ev.type == evdev.ecodes.EV_KEY and \
                            ev.code == evdev.ecodes.KEY_ESC:
                        if ev.value == 1:  # press (repeat: value 2)
                            if last_esc is not None and \
                                    now - last_esc <= STOP_WINDOW_S:
                                ctx["stopped"] = True
                                cue_stopped(ctx)
                                last_esc = None  # a third press starts over
                            else:
                                last_esc = now
                    elif ev.type == evdev.ecodes.EV_KEY and \
                            ev.code == evdev.ecodes.KEY_ENTER:
                        if ev.value == 1 and ctx["stopped"]:
                            ctx["stopped"] = False
                            cue(ctx, "idle")
                    elif ev.type == evdev.ecodes.EV_REL and \
                            ev.code in (evdev.ecodes.REL_X,
                                        evdev.ecodes.REL_Y):
                        # Only mouse movement counts; wheels etc. are
                        # ignored on purpose (SPEC: the thread only
                        # looks at Escape, Enter and movement).
                        moves.append((now, abs(ev.value)))
                        total = sum(c for (_, c) in moves)
                        if total > STOP_MOVE_COUNTS and not ctx["stopped"]:
                            ctx["stopped"] = True
                            cue_stopped(ctx)
        except Exception as e:  # a device error must never kill the watcher
            log("stop watcher error: %r" % e)
            time.sleep(WATCHER_RESCAN_S)  # pace a persistently failing loop


# --------------------------------------------------------------------------
# on-screen cue: a bubble at the top centre (Noctalia plugin jdan/timeline)
# --------------------------------------------------------------------------

CUE_IDLE_S = float(os.environ.get("QWEN_HANDS_CUE_IDLE", "30"))  # stays up through reasoning; hides this long after the last action
ACTING_TOOLS = {"move", "click", "drag", "scroll", "type_text", "press",
                "open_app", "focus"}
_cue = {"state": None, "last": 0.0, "running": 0, "thread": None,
        "lock": threading.Lock()}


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
    try:
        p = subprocess.Popen(
            ["noctalia", "msg", "plugin", "jdan/timeline:timeline", "all",
             "hands", state], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=p.wait, daemon=True).start()  # no zombies
    except OSError:
        pass


def _cue_idler(ctx):
    while True:
        time.sleep(0.5)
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

def make_context(fake_path):
    fake = Fake(fake_path) if fake_path else None
    screen = Screen(fake)
    ctx = {"fake": fake, "screen": screen, "map": Map(screen, fake),
           "marks": [], "stopped": False}
    ctx["pointer"] = Pointer(ctx)
    ctx["pointer"].warm_up()
    ctx["speed"] = resolve_speed()  # read the speed once at server start
    ctx["_speed_mtime"] = speed_file_mtime(SPEED_FILE)
    return ctx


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
                "result": {"tools": TOOLS}} if is_request else None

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
        if acting:
            cue_action(ctx, True)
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