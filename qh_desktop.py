"""Desktop backends for qwen-hands: everything that depends on the
compositor or the display server, behind one small interface.

The pointer and keys go through uinput and the element tree through AT-SPI,
which work on any Linux desktop; on a Mac all of it goes through the MacOS
class and capture/qh-mac. What differs per desktop is here:

    outputs()          {name: {"logical": {x, y, width, height}}}
    windows()          [window dict]   (the niri `windows` shape, below)
    focused_window()   window dict or None
    focus(id)          raise RuntimeError when it cannot
    keyboard_layouts() {"names": [...], "current_idx": n}
    keymap()           xkb keymap text of the current layout
    capture(x, y, w, h)  PPM (or PNG) bytes of a screen rectangle
    type_command(text) argv that types text, or None (uinput only)
    key_command(mods, key)  argv that presses a key, or None

A window dict has id, title, app_id, pid, is_focused, is_floating,
workspace_id and layout {window_size, tile_pos_in_workspace_view,
window_offset_in_tile}. Backends that know where a window is on screen add
"screen_pos": [x, y], so nothing has to find it in a screenshot.

Backends: niri, sway, hyprland, x11, kde, gnome, macos. QWEN_HANDS_DESKTOP picks
one; otherwise detect() reads the session's environment.
"""

import contextlib
import fcntl
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

TIMEOUT_S = 10


def run(argv, text=True, input=None):
    """Run a helper command; its stdout, or RuntimeError with its stderr."""
    try:
        p = subprocess.run(argv, capture_output=True, text=text, input=input,
                           timeout=TIMEOUT_S)
    except FileNotFoundError:
        raise RuntimeError("%s is not installed" % argv[0])
    if p.returncode != 0:
        err = p.stderr if text else p.stderr.decode(errors="replace")
        raise RuntimeError("%s failed: %s" % (argv[0], (err or "").strip()))
    return p.stdout


def window(id_, title, app_id, pid, focused, floating, workspace, x, y, w, h):
    """A niri-shaped window dict with a known screen position."""
    return {"id": id_, "title": title or "", "app_id": app_id or "",
            "pid": pid, "is_focused": bool(focused),
            "is_floating": bool(floating), "workspace_id": workspace,
            "layout": {"window_size": [int(w), int(h)],
                       "tile_pos_in_workspace_view": [int(x), int(y)],
                       "window_offset_in_tile": [0, 0]},
            "screen_pos": [int(x), int(y)]}


def ppm_from_image(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PPM")
    return buf.getvalue()


def ours_first(devices):
    return sorted(devices, key=lambda d: d.get("name") != "qwen-hands")


class Backend:
    name = "generic"
    wayland = True
    eyes = None  # a desktop that knows where the pointer is: see KDE.eyes

    def __init__(self, runner=run):
        self.run = runner

    def outputs(self):
        raise RuntimeError("this desktop (%s) cannot list screens" % self.name)

    def windows(self):
        return []

    def window_ids(self):
        """(set of window ids, active id): a cheap check for a new window,
        for open_app. Backends override it when windows() is slow."""
        wins = self.windows()
        return ({w["id"] for w in wins},
                next((w["id"] for w in wins if w.get("is_focused")), None))

    def focused_window(self):
        return next((w for w in self.windows() if w.get("is_focused")), None)

    def focus(self, wid):
        raise RuntimeError("this desktop (%s) cannot focus windows by id; "
                           "click the window instead" % self.name)

    def keyboard_layouts(self):
        return {"names": [], "current_idx": 0}

    def keymap(self):
        return self.run(["xkbcli", "dump-keymap-wayland" if self.wayland
                         else "dump-keymap-x11"], text=False)

    def capture(self, x, y, w, h):
        return self.run(["grim", "-t", "ppm", "-g",
                         "%d,%d %dx%d" % (x, y, w, h), "-"], text=False)

    def type_command(self, text):
        return ["wtype", "--", text] if shutil.which("wtype") else None

    def key_command(self, mods, key):
        if not shutil.which("wtype"):
            return None
        names = {"super": "logo"}
        argv = ["wtype"]
        for m in mods:
            argv += ["-M", names.get(m, m)]
        argv += ["-k", key]
        for m in reversed(mods):
            argv += ["-m", names.get(m, m)]
        return argv


class Niri(Backend):
    name = "niri"

    def msg(self, *args):
        return self.run(["niri", "msg"] + list(args))

    def outputs(self):
        return json.loads(self.msg("-j", "outputs"))

    def windows(self):
        return json.loads(self.msg("-j", "windows"))

    def focused_window(self):
        out = self.msg("-j", "focused-window")
        win = json.loads(out) if out.strip() else None
        return win if isinstance(win, dict) else None

    def focus(self, wid):
        self.msg("action", "focus-window", "--id", str(wid))

    def keyboard_layouts(self):
        return json.loads(self.msg("-j", "keyboard-layouts"))


class Sway(Backend):
    """sway and other i3-IPC wlroots compositors (swaymsg)."""
    name = "sway"

    def msg(self, *args):
        return self.run(["swaymsg"] + list(args))

    def outputs(self):
        out = {}
        for o in json.loads(self.msg("-t", "get_outputs", "-r")):
            if o.get("active", True):
                r = o["rect"]
                out[o["name"]] = {"logical": {"x": r["x"], "y": r["y"],
                                              "width": r["width"],
                                              "height": r["height"]}}
        return out

    def windows(self):
        found = []

        def walk(node, workspace, floating):
            if node.get("type") == "workspace":
                workspace = node.get("num", node.get("id"))
            if node.get("pid") and node.get("type") in ("con", "floating_con"):
                r = node.get("rect", {})
                wr = node.get("window_rect", {})
                app = node.get("app_id") or \
                    (node.get("window_properties") or {}).get("class")
                found.append(window(
                    node["id"], node.get("name"), app, node.get("pid"),
                    node.get("focused"), floating or
                    node.get("type") == "floating_con", workspace,
                    r.get("x", 0) + wr.get("x", 0),
                    r.get("y", 0) + wr.get("y", 0),
                    wr.get("width") or r.get("width", 0),
                    wr.get("height") or r.get("height", 0)))
            for child in node.get("nodes", []):
                walk(child, workspace, floating)
            for child in node.get("floating_nodes", []):
                walk(child, workspace, True)

        walk(json.loads(self.msg("-t", "get_tree", "-r")), None, False)
        return found

    def focus(self, wid):
        self.msg("[con_id=%d]" % int(wid), "focus")

    def keyboard_layouts(self):
        # each keyboard has its own active layout: ours types
        for dev in ours_first(json.loads(self.msg("-t", "get_inputs", "-r"))):
            if dev.get("type") == "keyboard" and dev.get("xkb_layout_names"):
                return {"names": dev["xkb_layout_names"],
                        "current_idx": dev.get("xkb_active_layout_index", 0)}
        return {"names": [], "current_idx": 0}


class Hyprland(Backend):
    name = "hyprland"

    def ctl(self, *args):
        return self.run(["hyprctl"] + list(args))

    def outputs(self):
        out = {}
        for m in json.loads(self.ctl("-j", "monitors")):
            scale = float(m.get("scale") or 1)
            w, h = m["width"], m["height"]
            if m.get("transform", 0) % 2:
                w, h = h, w
            out[m["name"]] = {"logical": {"x": m["x"], "y": m["y"],
                                          "width": int(round(w / scale)),
                                          "height": int(round(h / scale))}}
        return out

    def windows(self):
        found = []
        for c in json.loads(self.ctl("-j", "clients")):
            if not c.get("mapped", True) or c.get("hidden"):
                continue
            x, y = c.get("at", [0, 0])
            w, h = c.get("size", [0, 0])
            found.append(window(
                int(c["address"], 16), c.get("title"), c.get("class"),
                c.get("pid"), c.get("focusHistoryID") == 0,
                c.get("floating"), (c.get("workspace") or {}).get("id"),
                x, y, w, h))
        return found

    def focus(self, wid):
        self.ctl("dispatch", "focuswindow", "address:0x%x" % int(wid))

    def keyboard_layouts(self):
        for kb in ours_first(json.loads(self.ctl("-j", "devices")).get(
                "keyboards", [])):
            if (kb.get("main", True) or kb.get("name") == "qwen-hands") and \
                    kb.get("layout"):
                names = [n.strip() for n in kb["layout"].split(",")]
                return {"names": names,
                        "current_idx": kb.get("active_layout_index", 0)}
        return {"names": [], "current_idx": 0}


class X11(Backend):
    """Any X11 session (xdotool for windows and typing, Pillow for pictures)."""
    name = "x11"
    wayland = False

    def outputs(self):
        try:  # "width height" of the whole X screen
            w, h = map(int, self.run(["xdotool", "getdisplaygeometry"]).split())
        except (RuntimeError, ValueError):
            from PIL import ImageGrab
            w, h = ImageGrab.grab().size
        return {"screen": {"logical": {"x": 0, "y": 0, "width": w,
                                       "height": h}}}

    def windows(self):
        try:
            active = int(self.run(["xdotool", "getactivewindow"]).strip())
        except (RuntimeError, ValueError):
            active = None
        found = []
        out = self.run(["xdotool", "search", "--onlyvisible", "--name", ""])
        for line in out.split():
            try:
                wid = int(line)
                geo = self.run(["xdotool", "getwindowgeometry", "--shell",
                                str(wid)])
            except (ValueError, RuntimeError):
                continue
            g = dict(l.split("=", 1) for l in geo.split() if "=" in l)
            try:
                title = self.run(["xdotool", "getwindowname", str(wid)]).strip()
            except RuntimeError:
                title = ""
            try:
                pid = int(self.run(["xdotool", "getwindowpid", str(wid)]))
            except (RuntimeError, ValueError):
                pid = None
            if int(g.get("WIDTH", 0)) < 2 or int(g.get("HEIGHT", 0)) < 2:
                continue
            found.append(window(wid, title, None, pid, wid == active, False,
                                int(g.get("SCREEN", 0)), int(g.get("X", 0)),
                                int(g.get("Y", 0)), int(g.get("WIDTH", 0)),
                                int(g.get("HEIGHT", 0))))
        return found

    def window_ids(self):
        out = self.run(["xdotool", "search", "--onlyvisible", "--name", ""])
        try:
            active = int(self.run(["xdotool", "getactivewindow"]).strip())
        except (RuntimeError, ValueError):
            active = None
        return {int(w) for w in out.split() if w.isdigit()}, active

    def focus(self, wid):
        self.run(["xdotool", "windowactivate", "--sync", str(int(wid))])

    def keyboard_layouts(self):
        try:
            out = self.run(["setxkbmap", "-query"])
        except RuntimeError:
            return {"names": [], "current_idx": 0}
        layout = dict(l.split(":", 1) for l in out.splitlines() if ":" in l)
        names = [n.strip() for n in layout.get("layout", "").split(",") if n.strip()]
        return {"names": names, "current_idx": 0}

    def capture(self, x, y, w, h):
        from PIL import ImageGrab
        return ppm_from_image(ImageGrab.grab(bbox=(x, y, x + w, y + h)))

    def type_command(self, text):
        return ["xdotool", "type", "--", text] if shutil.which("xdotool") else None

    def key_command(self, mods, key):
        if not shutil.which("xdotool"):
            return None
        return ["xdotool", "key", "+".join(list(mods) + [key])]


class _FullScreenshot(Backend):
    """Desktops without a region capture tool: take the whole screen with
    the desktop's own tool, then cut the rectangle out."""
    scaled = False  # True when outputs() does not come from the picture

    def shot_argv(self, path):
        raise NotImplementedError

    def capture(self, x, y, w, h):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shot.png")
            self.run(self.shot_argv(path))
            img = Image.open(path)
            img.load()
        # the picture has the screen's real pixels: more than x, y at a scale
        screens = [o["logical"] for o in self.outputs().values()] \
            if self.scaled else []
        left = min((o["x"] for o in screens), default=0)
        top = min((o["y"] for o in screens), default=0)
        s = img.width / float(max(o["x"] + o["width"] for o in screens) - left) \
            if screens else 1
        x, y = x - left, y - top
        return ppm_from_image(img.crop(tuple(
            int(round(v * s)) for v in (x, y, x + w, y + h))))

    def outputs(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shot.png")
            self.run(self.shot_argv(path))
            w, h = Image.open(path).size
        return {"screen": {"logical": {"x": 0, "y": 0, "width": w,
                                       "height": h}}}

    def type_command(self, text):
        return None  # no virtual keyboard protocol: uinput only

    def key_command(self, mods, key):
        return None


KWIN_WINDOWS_JS = """
const out = {active: null, windows: [], screens: [],
             cursor: [workspace.cursorPos.x, workspace.cursorPos.y]};
const list = workspace.stackingOrder || workspace.windowList();
// newer ones: each screen can have its own virtual desktop
const at = o => o && workspace.currentDesktopForScreen ?
    workspace.currentDesktopForScreen(o) : workspace.currentDesktop;
for (const w of list) {
    if (!w.caption && String(w.resourceClass) === "qml") {  // our popup
        // Plasma 6.7 and later: keep it out of the AI's pictures
        try { w.excludeFromCapture = true; } catch (e) {}
        continue;
    }
    if (!w.normalWindow && !w.dialog) continue;
    const g = w.clientGeometry || w.frameGeometry, f = w.frameGeometry;
    const on = Array.from(w.desktops || []);  // none: on all of them
    const id = String(w.internalId);
    if (w.active) out.active = id;
    out.windows.push({id: id, title: w.caption, pid: w.pid,
        app: String(w.desktopFileName || w.resourceClass),
        desktop: w.desktops && w.desktops.length ? w.desktops[0].x11DesktopNumber : null,
        x: g.x, y: g.y, w: g.width, h: g.height,
        shown: !w.minimized && (!on.length || on.some(d =>
            d.x11DesktopNumber === at(w.output).x11DesktopNumber)),
        frame: [f.x, f.y, f.width, f.height]});
}
for (const s of workspace.screens || [])
    out.screens.push({name: s.name, x: s.geometry.x, y: s.geometry.y,
                      w: s.geometry.width, h: s.geometry.height});
const has = workspace.activeWindow;
out.desk = !!(has && has.desktopWindow);
out.menu = !!(has && !has.desktopWindow && !has.normalWindow && !has.dialog);
callDBus(QH_DEST, "/qh", "qh.Reply", "Reply", JSON.stringify(out));
"""

KWIN_FOCUS_JS = """
let found = false;
const screen = (workspace.screens || []).find(s => s.name === %s);
for (const w of workspace.windowList()) {
    if (String(w.internalId) === %s) {
        w.minimized = false;
        // on another screen the AI could not see it
        if (screen && w.output && w.output.name !== screen.name)
            workspace.sendClientToScreen(w, screen);
        workspace.activeWindow = w;
        found = true;
    }
}
callDBus(QH_DEST, "/qh", "qh.Reply", "Reply", found ? "ok" : "missing");
"""


def load_client(helper):
    """capture/client.py's Capture for one of the helpers, or None when it
    is not built."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capture")
    path = os.path.join(here, helper)
    if not os.access(path, os.X_OK):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "qh_capture_client", os.path.join(here, "client.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Capture(helper=path)


@contextlib.contextmanager
def one_kwin_script(folder=None):
    """KWin numbers a script by how many there are: two that are loaded at once
    would get the same number, and one of them no answer."""
    with open(os.path.join(folder or os.environ.get("XDG_RUNTIME_DIR") or
                           tempfile.gettempdir(),
                           "qwen-hands-kwin.lock"), "w") as alone:
        fcntl.flock(alone, fcntl.LOCK_EX)
        yield


class KDE(_FullScreenshot):
    """KDE Plasma 6 on Wayland, through capture/qh-kwin: pictures from KWin's
    own screenshot service and windows from small KWin scripts. Without the
    helper: spectacle for pictures (slow) and no windows.

    The AI uses one screen. KWin counts from the corner of all screens
    together; everything this class takes and gives counts from the corner of
    the AI's screen, as niri does, so that screen is always the one at 0,0."""
    name = "kde"
    _screen = None  # (name, x, y) of the AI's screen; read with each query
    desk = False    # the focus is on the desktop itself, on a widget say
    menu = False    # ...or on the start menu, a panel: also no window
    _laid = None    # all screens and their places, as of the last query...
    changed = False  # ...and other ones now: for qwen_hands.Screen, which
    #                  takes it back when it has read them again

    def __init__(self, runner=run, helper=None):
        super().__init__(runner)
        self._helper = helper
        self._tried = helper is not None

    def helper(self):
        if not self._tried:
            self._tried = True
            self._helper = load_client("qh-kwin")
        return self._helper

    def shot_argv(self, path):
        return ["spectacle", "--background", "--nonotify", "--fullscreen",
                "--output", path]

    def capture(self, x, y, w, h):
        if self.helper() is not None:
            try:
                ox, oy = self.origin()
                gw, gh, rgb = self._helper.grab(x + ox, y + oy, w, h)
                return b"P6\n%d %d\n255\n" % (gw, gh) + bytes(rgb)
            except Exception:
                self.scaled = True  # not allowed, or busy: spectacle
        return super().capture(x, y, w, h)

    def _script(self, text):
        if self.helper() is None:
            raise RuntimeError("capture/qh-kwin is not built: run install.sh")
        with tempfile.NamedTemporaryFile("w", suffix=".js", prefix="qh-",
                                         encoding="utf-8") as f:
            f.write(text)
            f.flush()
            try:
                with one_kwin_script():
                    for again in (True, True, False):
                        try:
                            return self._helper.script(f.name)
                        except Exception as e:
                            # the one before is not quite gone yet
                            if not again or "No such object" not in str(e):
                                raise
                            time.sleep(0.01)
            except Exception as e:
                raise RuntimeError("KWin script failed: %s" % e)

    @staticmethod
    def _pick(screens):
        """The AI's screen: QWEN_HANDS_SCREEN by name (as in `kscreen-doctor
        -o`), else the one at 0,0, else the leftmost: with screens of
        different heights side by side there may be none at 0,0."""
        want = os.environ.get("QWEN_HANDS_SCREEN")
        s = min(screens, default={"name": None, "x": 0, "y": 0}, key=lambda s: (
            s["name"] != want, (s["x"], s["y"]) != (0, 0), s["x"], s["y"]))
        return s["name"], int(s["x"]), int(s["y"])

    def _query(self):
        """What KWin says, with every place counted from the AI's screen."""
        data = json.loads(self._script(KWIN_WINDOWS_JS))
        laid = sorted((s["name"] or "", s["x"], s["y"], s["w"], s["h"])
                      for s in data["screens"])
        self.changed = self.changed or self._laid not in (None, laid)
        self._laid = laid
        self._screen = _, ox, oy = self._pick(data["screens"])
        self.desk, self.menu = bool(data.get("desk")), bool(data.get("menu"))
        for box in data["windows"] + data["screens"]:
            box["x"], box["y"] = box["x"] - ox, box["y"] - oy
        if data.get("cursor"):
            data["cursor"] = [data["cursor"][0] - ox, data["cursor"][1] - oy]
        return data

    def origin(self):
        """Where KWin has the corner of the AI's screen."""
        if self._screen is None:
            self._query()
        return self._screen[1:]

    @staticmethod
    def _num(uuid):
        # KWin ids are UUIDs: derive a number that stays the same for the
        # window's life, so focus(id) hits the right one
        import zlib
        return zlib.crc32(uuid.encode()) & 0x7FFFFFFF

    def cursor(self):
        """Where the pointer is, in screen pixels (for check.py)."""
        return self._query()["cursor"]

    def eyes(self):
        """For qh_where, which looks where the user points: with a helper of
        its own, as this one may be waiting for a change on the screen."""
        return KDE(self.run)

    def where(self, w, h):
        """As qh-capture's: (x, y) of the pointer on the AI's screen, which is
        w x h; None when it is on another one."""
        x, y = self.cursor()
        return (x, y) if 0 <= x < w and 0 <= y < h else None

    def close(self):
        if self._helper:
            self._helper.close()

    def outputs(self):
        if self.helper() is None:
            return super().outputs()
        return {s["name"]: {"name": s["name"], "logical": {
            "x": int(s["x"]), "y": int(s["y"]), "width": int(s["w"]),
            "height": int(s["h"])}} for s in self._query()["screens"]}

    def windows(self):
        if self.helper() is None:
            return []
        data = self._query()
        found = []
        for w in data["windows"]:
            win = window(self._num(w["id"]), w["title"], w["app"], w["pid"],
                         w["id"] == data["active"], True, w["desktop"],
                         w["x"], w["y"], w["w"], w["h"])
            win["kde_id"] = w["id"]
            if w.get("shown"):  # with its title bar: what it covers
                x, y, *size = w["frame"]
                win["covers"] = [x - self._screen[1], y - self._screen[2],
                                 *size]
            found.append(win)
        return found

    def focus(self, wid):
        for w in self.windows():
            if w["id"] == wid:
                if self._script(KWIN_FOCUS_JS % (
                        json.dumps(self._screen[0]),
                        json.dumps(w["kde_id"]))) == "ok":
                    return
        raise RuntimeError("no window %s" % wid)

    def keyboard_layouts(self):
        """KWin's layout list and the one in use."""
        def ask(method):
            return json.loads(self.run(
                ["busctl", "--user", "--json=short", "call",
                 "org.kde.keyboard", "/Layouts", "org.kde.KeyboardLayouts",
                 method]))["data"][0]
        try:
            return {"names": [row[2] or row[0] for row in ask("getLayoutsList")],
                    "current_idx": int(ask("getLayout"))}
        except (RuntimeError, ValueError, KeyError, IndexError, TypeError):
            return {"names": [], "current_idx": 0}


class Gnome(_FullScreenshot):
    """GNOME on Wayland: gnome-screenshot for pictures. GNOME offers no way
    to list or focus windows from outside, so windows() is empty."""
    name = "gnome"

    def shot_argv(self, path):
        return ["gnome-screenshot", "--file", path]


# macOS virtual key codes, by the evdev names qwen_hands.py uses
MAC_KEYS = {
    "LEFTCTRL": 59, "RIGHTCTRL": 62, "LEFTSHIFT": 56, "RIGHTSHIFT": 60,
    "LEFTALT": 58, "RIGHTALT": 61, "LEFTMETA": 55, "RIGHTMETA": 54,
    "ENTER": 36, "KPENTER": 76, "ESC": 53, "TAB": 48, "SPACE": 49,
    "BACKSPACE": 51, "DELETE": 117, "INSERT": 114, "HOME": 115, "END": 119,
    "PAGEUP": 116, "PAGEDOWN": 121, "UP": 126, "DOWN": 125, "LEFT": 123,
    "RIGHT": 124,
    # letters and digits by their place on a US keyboard, for layouts
    # without them (Command shortcuts work by place there)
    "A": 0, "S": 1, "D": 2, "F": 3, "H": 4, "G": 5, "Z": 6, "X": 7, "C": 8,
    "V": 9, "B": 11, "Q": 12, "W": 13, "E": 14, "R": 15, "Y": 16, "T": 17,
    "O": 31, "U": 32, "I": 34, "P": 35, "L": 37, "J": 38, "K": 40, "N": 45,
    "M": 46, "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26,
    "8": 28, "9": 25, "0": 29}
MAC_KEYS.update(zip(("F%d" % n for n in range(1, 13)),
                    (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111)))
MAC_MODIFIERS = {"ctrl": 59, "shift": 56, "alt": 58, "super": 55}
# X11 names of characters, as in press("ctrl+comma")
KEYSYMS = {"comma": ",", "period": ".", "slash": "/", "backslash": "\\",
           "minus": "-", "underscore": "_", "equal": "=", "plus": "+",
           "semicolon": ";", "colon": ":", "apostrophe": "'", "quotedbl": '"',
           "grave": "`", "bracketleft": "[", "bracketright": "]",
           "asterisk": "*", "numbersign": "#", "at": "@", "question": "?",
           "exclam": "!", "less": "<", "greater": ">", "ntilde": "\u00f1",
           "ccedilla": "\u00e7"}


class MacOS(Backend):
    """macOS, through capture/qh-mac (Swift). Screen coordinates are points;
    pictures come from ScreenCaptureKit. Two helper processes: one takes
    pictures, one does the rest, so a slow app cannot hold up a picture.
    Both start when first needed."""
    name = "macos"
    wayland = False

    def __init__(self, runner=run, helper=None, camera=None):
        super().__init__(runner)
        self._helper, self._camera = helper, camera

    @staticmethod
    def path():
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "capture", "qh-mac")

    def _load(self):
        client = load_client("qh-mac")
        if client is None:
            raise RuntimeError("capture/qh-mac is not built: run ./install.sh")
        return client

    def helper(self):
        if self._helper is None:
            self._helper = self._load()
        return self._helper

    def camera(self):
        if self._camera is None:
            self._camera = self._load()
        return self._camera

    def ask(self, line):
        return json.loads(self.helper().data(line))

    def do(self, line, retry=False):
        self.helper().do(line, retry)

    def hold(self, what, down):
        """Press or let go of "key N" or "button N". After a failed press it
        lets go too: the event may have got out before the helper died."""
        try:
            self.do("%s %d" % (what, bool(down)), retry=not down)
        except RuntimeError:
            if down:
                try:
                    self.do(what + " 0", retry=True)
                except RuntimeError:
                    pass
            raise

    def key(self, code, down):
        self.hold("key %d" % code, down)

    def status(self):
        """Which permissions we have, and the app macOS gives them to."""
        return self.ask("status")

    def cursor(self):
        return self.ask("cursor")

    def outputs(self):
        return self.ask("outputs")

    @staticmethod
    def _window(w):
        return window(w["id"], w["title"], w["app"], w["pid"], w["focused"],
                      True, w.get("space"), w["x"], w["y"], w["w"], w["h"])

    def windows(self):
        return [self._window(w) for w in self.ask("windows")]

    def window_ids(self):
        ids, focused = self.ask("ids")
        return set(ids), focused

    def focused_window(self):
        w = self.ask("focused")
        return self._window(w) if w else None

    def focus(self, wid):
        self.do("focus %d" % int(wid))

    @staticmethod
    def key_number(name):
        """The key code for an evdev name such as KEY_ENTER."""
        code = MAC_KEYS.get(name[len("KEY_"):])
        if code is None:
            raise RuntimeError("a Mac has no key for %s" % name)
        return code

    def elements(self, limit):
        return self.ask("elements %d" % limit)

    def keyboard_layouts(self):
        return {"names": [self.ask("layout")], "current_idx": 0}

    def char_map(self):
        """{character: (key code, [modifier key codes])} of this layout."""
        return {c: (code, mods)
                for c, (code, mods) in self.ask("charmap").items()}

    def capture(self, x, y, w, h, side=None):
        gw, gh, rgb = self.camera().grab(x, y, w, h, side)
        return b"P6\n%d %d\n255\n" % (gw, gh) + rgb

    def spawn(self, argv):
        """An app by its name ("Safari", "Google Chrome", with files or
        links after it), else a program on the PATH."""
        tries = [["open", "-a", " ".join(argv)]]
        if len(argv) > 1:
            options = argv[1].startswith("-")
            tries.append(["open", "-a", argv[0]] +
                         (["--args"] if options else []) + argv[1:])
        error = None
        for cmd in tries if "/" not in argv[0] or argv[0].endswith(".app") \
                else []:
            try:
                self.run(cmd)
                return
            except RuntimeError as e:
                error = error or e
        if shutil.which(argv[0]) is None:
            raise error or RuntimeError("%s is not installed" % argv[0])
        subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    def wtype(self, argv):
        """What qwen_hands.py sends to wtype on Linux: text the layout has no
        keys for, or a key by its X11 name."""
        if "--" in argv:
            self.do("text " + json.dumps(argv[argv.index("--") + 1]))
            return
        name = argv[argv.index("-k") + 1]
        mods = [MAC_MODIFIERS["super" if argv[i + 1] == "logo" else argv[i + 1]]
                for i, a in enumerate(argv) if a == "-M"]
        char = KEYSYMS.get(name.lower(), name)
        if char == "Return":
            code, more = MAC_KEYS["ENTER"], []
        else:
            code, more = self.char_map().get(char, (None, []))
        if code is None:
            raise RuntimeError("a Mac keyboard with this layout has no key "
                               "%r" % name)
        held = []
        try:
            for m in mods + [m for m in more if m not in mods] + [code]:
                held.append(m)
                self.key(m, True)
        finally:
            for m in reversed(held):
                self.key(m, False)


BACKENDS = {"niri": Niri, "sway": Sway, "hyprland": Hyprland, "x11": X11,
            "kde": KDE, "gnome": Gnome, "macos": MacOS, "generic": Backend}


SESSION_VARS = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "NIRI_SOCKET",
                "SWAYSOCK", "HYPRLAND_INSTANCE_SIGNATURE",
                "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE",
                "DBUS_SESSION_BUS_ADDRESS")


def fill_env(env=None, runner=run):
    """Some AI apps start servers without the desktop's variables. Take them
    from the user's systemd session then (only these names)."""
    env = os.environ if env is None else env
    if sys.platform == "darwin" or env.get("WAYLAND_DISPLAY") or \
            env.get("DISPLAY"):
        return
    run_dir = env.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
    try:
        out = runner(["systemctl", "--user", "show-environment"])
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        out = ""
    for line in out.splitlines():
        name, _, value = line.partition("=")
        if name in SESSION_VARS and value and not value.startswith("$'"):
            env.setdefault(name, value)
    if not env.get("WAYLAND_DISPLAY") and not env.get("DISPLAY"):
        try:
            found = sorted(n for n in os.listdir(run_dir)
                           if n.startswith("wayland-") and "." not in n)
        except OSError:
            found = []
        if found:
            env["WAYLAND_DISPLAY"] = found[0]


def detect(env=None):
    """The backend name for this session (an `env` given is a Linux one)."""
    on_mac = env is None and sys.platform == "darwin"
    env = os.environ if env is None else env
    forced = env.get("QWEN_HANDS_DESKTOP", "").lower()
    if forced in BACKENDS:
        return forced
    if on_mac:  # first: XQuartz sets DISPLAY
        return "macos"
    if env.get("NIRI_SOCKET"):
        return "niri"
    if env.get("SWAYSOCK"):
        return "sway"
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    wayland = bool(env.get("WAYLAND_DISPLAY")) or \
        env.get("XDG_SESSION_TYPE") == "wayland"
    desktop = env.get("XDG_CURRENT_DESKTOP", "").lower()
    if not wayland and env.get("DISPLAY"):
        return "x11"
    if "kde" in desktop:
        return "kde"
    if "gnome" in desktop:
        return "gnome"
    if "niri" in desktop:
        return "niri"
    if "sway" in desktop:
        return "sway"
    if "hyprland" in desktop:
        return "hyprland"
    return "generic"


_current = {}


def current():
    """The backend for this process, picked once."""
    if "backend" not in _current:
        _current["backend"] = BACKENDS[detect()]()
    return _current["backend"]
