#!/usr/bin/env python3
"""A pretend desktop: test the server's real code without touching the mouse.

It runs one of your Qt (PySide6) apps offscreen, so nothing shows up, and
the server's real-mode code against it. Only the outlets are replaced: a
picture of the screen is what the app draws, and what would go to the virtual
mouse and keyboard reaches the app as Qt events. No input device is made, so
the user can go on using the PC. Windows are placed and slide in like niri's,
and a capture takes as long as a real one.

    python3 gym/simdesk.py --plan plan.json app.py [its arguments]
    python3 gym/simdesk.py --mcp app.py [its arguments]

--plan runs a file with calls, [["run_actions", {...}], ...], and prints one
JSON line per call. --mcp is an MCP server on stdin and stdout, for a model.
Best inside bwrap, where a mistake in here cannot reach the real desktop:
    bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /run --tmpfs /tmp \\
        --unshare-net --die-with-parent python3 gym/simdesk.py ...
"""

import atexit
import json
import os
import queue
import runpy
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("QH_REPO", os.path.dirname(HERE))
WIDTH, HEIGHT = (int(v) for v in
                 os.environ.get("SIM_SIZE", "2560x1440").split("x"))
SCALE = float(os.environ.get("SIM_SCALE", "1"))   # 1.5: more picture pixels
FULL_CAPTURE_S = 0.034   # measured on a 2560x1440 screen
SLIDE_S = 0.2            # a new window slides into place this long
GAP, BAR = 16, 50         # niri's: columns side by side, the view scrolls so
COLUMN = (WIDTH - 3 * GAP) // 2   # that the newest one is in view
NOTE_S = 5.0             # "Screenshot captured" covers a corner this long
VIDEO = os.environ.get("SIM_VIDEO")   # set: the other app plays a video

ROWS = ((2, "1234567890-=", "!@#$%^&*()_+"),
        (16, "qwertyuiop[]", "QWERTYUIOP{}"),
        (30, "asdfghjkl;'`", "ASDFGHJKL:\"~"),
        (43, "\\zxcvbnm,./", "|ZXCVBNM<>?"), (57, " ", " "))
CHARS = {}               # character: (evdev code, shift)
for _start, _low, _high in ROWS:
    for _i, (_a, _b) in enumerate(zip(_low, _high)):
        CHARS[_a] = (_start + _i, [])
        if _b != _a:
            CHARS[_b] = (_start + _i, [42])
MODS = {42: "shift", 54: "shift", 29: "ctrl", 97: "ctrl", 56: "alt",
        100: "alt", 125: "super", 126: "super"}


TMP = tempfile.mkdtemp(prefix="qh-sim-")
atexit.register(shutil.rmtree, TMP, True)


def qt_platform():
    """Offscreen, with a screen of our size."""
    path = os.path.join(TMP, "screen.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"synchronousWindowSystemEvents": False,
                   "windowFrameMargins": False,
                   "screens": [{"name": "SIM-1", "x": 0, "y": 0,
                                "width": WIDTH, "height": HEIGHT,
                                "logicalDpi": 96, "logicalBaseDpi": 96,
                                "dpr": 1}]}, f)
    os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=" + path


qt_platform()
import numpy as np                                       # noqa: E402
import shiboken6                                         # noqa: E402
from PySide6 import QtCore as C, QtGui as G              # noqa: E402
from PySide6 import QtTest as T, QtWidgets as W          # noqa: E402

KEYS = {28: C.Qt.Key_Return, 15: C.Qt.Key_Tab, 1: C.Qt.Key_Escape,
        14: C.Qt.Key_Backspace, 111: C.Qt.Key_Delete, 103: C.Qt.Key_Up,
        108: C.Qt.Key_Down, 105: C.Qt.Key_Left, 106: C.Qt.Key_Right,
        102: C.Qt.Key_Home, 107: C.Qt.Key_End, 104: C.Qt.Key_PageUp,
        109: C.Qt.Key_PageDown}
KEYS.update({59 + i: getattr(C.Qt, "Key_F%d" % (i + 1)) for i in range(10)})


class Desk(C.QObject):
    """The app's windows as a desktop shows them. Its methods run in Qt's
    thread; other threads use `soon` and `ask`."""
    _soon = C.Signal(object)
    _wait = C.Signal(object)

    def __init__(self):
        super().__init__()
        self._soon.connect(self._in_turn, C.Qt.QueuedConnection)
        self._wait.connect(self._run, C.Qt.BlockingQueuedConnection)
        self.changed = threading.Condition()
        self.damage = 0
        self.busy = False        # drawing for a picture: no damage
        self.placed = {}         # widget: (x, y, since, id)
        self.count = 0
        self.scroll = 0
        self.note_until = 0.0
        self.at = (WIDTH // 2, HEIGHT // 2)
        self.down = C.Qt.NoButton
        self.mods = set()
        self.turn, self.letter = [], False  # see _in_turn()
        self.picture = (None, -1)
        self.events = []         # what reached the app, with times
        y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
        self.wall = np.stack([40 + 50 * y // HEIGHT, 60 + 60 * x // WIDTH,
                              90 + 40 * (x + y) // (WIDTH + HEIGHT)],
                             axis=2).astype(np.uint8)
        W.QApplication.instance().installEventFilter(self)
        if VIDEO:
            self.frames = C.QTimer(self)
            self.frames.timeout.connect(self.touch)
            self.frames.start(40)

    @C.Slot(object)
    def _in_turn(self, job):
        """QTest runs the event loop before a letter is in: what comes then
        waits for it, else the letters change places in a busy program. (Not
        after a click or Enter: these may open a dialog and return late.)"""
        self.turn.append(job)
        while self.turn and not self.letter:
            self._run(self.turn.pop(0))

    def _run(self, job):
        job()

    def soon(self, job):
        self._soon.emit(job)

    def ask(self, job):
        """job() in Qt's thread; its value."""
        if C.QThread.currentThread() is self.thread():
            return job()
        out = []
        self._wait.emit(lambda: out.append(job()))
        return out[0] if out else None

    def eventFilter(self, obj, event):
        if not self.busy and event.type() in (
                C.QEvent.Paint, C.QEvent.Show, C.QEvent.Hide, C.QEvent.Resize):
            self.touch()
        return False

    def touch(self):
        with self.changed:
            self.damage += 1
            self.changed.notify_all()

    # -- windows -----------------------------------------------------------

    def tops(self):
        """The visible windows, the lowest first."""
        wins = [w for w in W.QApplication.topLevelWidgets()
                if w.isVisible() and w.windowHandle() and
                not w.testAttribute(C.Qt.WA_DontShowOnScreen)]
        for w in list(self.placed):
            if not shiboken6.isValid(w):  # a dialog that was closed for good
                del self.placed[w]
                self._arrange()
        for w in wins:
            if w not in self.placed:
                self._place(w)
        for w in list(self.placed):
            if w not in wins:
                column = not self.popup(w)
                del self.placed[w]
                self._arrange() if column else self.touch()
        return sorted(wins, key=lambda w: (self.popup(w), self.placed[w][3]))

    @staticmethod
    def popup(w):
        return bool(w.windowFlags() & C.Qt.Popup == C.Qt.Popup or
                    w.windowFlags() & C.Qt.ToolTip == C.Qt.ToolTip)

    def _place(self, w):
        self.count += 1
        if self.popup(w):
            self.placed[w] = (w.x(), w.y(), 0.0, self.count)
            return
        if not any(not self.popup(k) for k in self.placed):
            w.resize(COLUMN, HEIGHT - BAR - GAP)
        self.placed[w] = (0, BAR, time.monotonic(), self.count)
        self._arrange()
        for i in range(1, 14):  # the sliding is seen by who watches
            C.QTimer.singleShot(int(i * SLIDE_S * 1000 / 12), self.touch)

    def _arrange(self):
        """Columns from the left: another app's window, then ours."""
        x = GAP + COLUMN + GAP
        columns = sorted((k for k in self.placed if not self.popup(k)),
                         key=lambda k: self.placed[k][3])
        ends = []
        for k in columns:
            ends.append((k, x))
            x += k.width() + GAP
        self.scroll = max(0, x - WIDTH)
        for k, left in ends:
            k.move(left - self.scroll, BAR)
        self.touch()

    def front(self):
        """The window with the focus, as niri describes it."""
        return next((w for w in self.windows().values() if w["is_focused"]),
                    None)

    def windows(self):
        """All windows: the other app's too, which has the usual size."""
        out = {0: {"id": 0, "app_id": "other", "title": "Other", "pid": 2,
                   "is_focused": False, "is_floating": False,
                   "workspace_id": 1, "layout": {
                       "window_size": [COLUMN, HEIGHT - BAR - GAP],
                       "pos_in_scrolling_layout": [1, 1]}}}
        wins = [w for w in self.tops() if not self.popup(w)]
        for i, w in enumerate(wins):
            app = w.property("app")  # set: it belongs to another app
            out[self.placed[w][3]] = {
                "id": self.placed[w][3], "app_id": app or
                W.QApplication.desktopFileName() or "sim-app",
                "pid": abs(hash(app)) % 9999 + 10 if app else 1,
                "title": w.windowTitle(), "is_focused": w is wins[-1],
                "is_floating": False, "workspace_id": 1,
                "layout": {"window_size": [w.width(), w.height()],
                           "pos_in_scrolling_layout": [i + 2, 1]}}
        return out

    def true_place(self):
        wins = [w for w in self.tops() if not self.popup(w)]
        return (wins[-1].x(), wins[-1].y()) if wins else None

    # -- pictures ----------------------------------------------------------

    def draw(self):
        wins = self.tops()
        now = time.monotonic()
        sliding = [w for w in wins if now - self.placed[w][2] < SLIDE_S]
        if self.picture[1] == self.damage and not sliding:
            return self.picture[0]
        seen = self.damage
        a = self.wall
        img = G.QImage(a.tobytes(), WIDTH, HEIGHT, WIDTH * 3,
                       G.QImage.Format_RGB888).convertToFormat(
                           G.QImage.Format_RGB32)
        if SCALE != 1:
            img = img.scaled(int(WIDTH * SCALE), int(HEIGHT * SCALE))
        self.busy = True
        try:
            p = G.QPainter(img)
            p.scale(SCALE, SCALE)
            p.fillRect(GAP - self.scroll, BAR, COLUMN, HEIGHT - BAR - GAP,
                       G.QColor(24, 26, 30))
            if VIDEO:
                f = int(now * 25)
                p.fillRect(100 - self.scroll, 300, 640, 360, G.QColor(
                    f * 37 % 256, f * 91 % 256, f * 53 % 256))
            for w in wins:
                part = (now - self.placed[w][2]) / SLIDE_S
                off = int(300 * (1 - part) ** 2) if part < 1 else 0
                if off:
                    p.setOpacity(max(0.1, part))
                p.save()
                p.translate(w.x() + off, w.y())
                w.render(p, C.QPoint(0, 0))
                p.restore()
                p.setOpacity(1)
            if now < self.note_until:
                p.fillRect(WIDTH - 380, 44, 360, 114, G.QColor(28, 28, 28))
                p.setPen(G.QColor(230, 230, 230))
                p.drawText(WIDTH - 316, 74, "Screenshot captured")
                p.drawText(WIDTH - 316, 96, "You can paste the image from "
                                            "the clipboard.")
            p.end()
        finally:
            self.busy = False
        img = img.convertToFormat(G.QImage.Format_RGB888)
        h, line = img.height(), img.bytesPerLine()
        out = np.frombuffer(img.constBits(), np.uint8).reshape(h, line)[
            :, :img.width() * 3].reshape(h, img.width(), 3).copy()
        self.picture = (out, seen)
        return out

    def shoot(self, number):
        """A window's own picture as PNG, and niri's note about it."""
        for w, at in self.placed.items():
            if at[3] == number:
                self.busy = True
                try:
                    data = C.QBuffer()
                    data.open(C.QIODevice.WriteOnly)
                    w.grab().save(data, "PNG")
                finally:
                    self.busy = False
                self.note_until = time.monotonic() + NOTE_S
                self.touch()
                C.QTimer.singleShot(int(NOTE_S * 1000) + 10, self.touch)
                return bytes(data.data())
        return None

    # -- mouse and keys ----------------------------------------------------

    def _target(self):
        """(window under the pointer, place in it)."""
        point = C.QPoint(*self.at)
        for w in reversed(self.tops()):
            if w.geometry().contains(point):
                return w, point - w.pos()
        return None, None

    def _note(self, kind, **more):
        self.events.append(dict(more, t=round(time.monotonic(), 3), kind=kind))

    def move(self, x, y):
        self.at = (x, y)
        w, p = self._target()
        if w:
            T.QTest.mouseMove(w.windowHandle(), p)

    def button(self, which, down):
        w, p = self._target()
        self._note("press" if down else "release", at=self.at,
                   window=w.windowTitle() if w else None)
        if w:
            (T.QTest.mousePress if down else T.QTest.mouseRelease)(
                w.windowHandle(), which, C.Qt.NoModifier, p)

    def wheel(self, notches):
        w, p = self._target()
        if w:  # through the window: Qt hands it on to what scrolls there
            T.QTest.wheelEvent(w.windowHandle(), C.QPointF(p),
                               C.QPoint(0, 120 * notches))

    def key(self, code, down):
        if code in MODS:
            (self.mods.add if down else self.mods.discard)(MODS[code])
            return
        w = W.QApplication.activePopupWidget()
        if not w:
            wins = [k for k in self.tops() if not self.popup(k)]
            w = wins[-1] if wins else None
        if not w:
            return
        mods = C.Qt.NoModifier
        for name, flag in (("shift", C.Qt.ShiftModifier),
                           ("ctrl", C.Qt.ControlModifier),
                           ("alt", C.Qt.AltModifier),
                           ("super", C.Qt.MetaModifier)):
            if name in self.mods:
                mods |= flag
        act = T.QTest.keyPress if down else T.QTest.keyRelease
        if code in KEYS:
            act(w.windowHandle(), KEYS[code], mods)
            return
        for ch, (k, need) in CHARS.items():
            if k == code and bool(need) == ("shift" in self.mods):
                if down:
                    self._note("char", char=ch, window=w.windowTitle())
                self.letter = True
                try:
                    act(w.windowHandle(), ch, mods)
                finally:
                    self.letter = False
                return


class Camera:
    """What the capture helper does, on the pretend desktop."""

    def __init__(self, desk):
        self.desk, self.count, self.spent = desk, 0, 0.0

    def grab_ppm(self, x, y, w, h):
        start = time.monotonic()
        a = self.desk.ask(self.desk.draw)
        x0, y0, x1, y1 = (int(round(v * SCALE)) for v in (x, y, x + w, y + h))
        a = a[max(0, y0):y1, max(0, x0):x1]
        raw = b"P6 %d %d 255\n" % (a.shape[1], a.shape[0]) + a.tobytes()
        share = w * h / float(WIDTH * HEIGHT)
        time.sleep(max(0, 0.004 + (FULL_CAPTURE_S - 0.004) * share -
                       (time.monotonic() - start)))
        self.count += 1
        self.spent += time.monotonic() - start
        return raw

    def wait(self, x, y, w, h, timeout_ms):
        with self.desk.changed:
            seen = self.desk.damage
            self.desk.changed.wait_for(lambda: self.desk.damage != seen,
                                       timeout_ms / 1000.0)


class Device:
    """Stands in for the uinput device: events go to the pretend desktop."""

    def __init__(self, desk, ecodes):
        self.desk, self.e = desk, ecodes
        self.x, self.y = desk.at
        self.moved = False
        self.buttons = {ecodes.BTN_LEFT: C.Qt.LeftButton,
                        ecodes.BTN_RIGHT: C.Qt.RightButton,
                        ecodes.BTN_MIDDLE: C.Qt.MiddleButton}

    def write(self, kind, code, value):
        e, desk = self.e, self.desk
        if kind == e.EV_ABS:
            if code == e.ABS_X:
                self.x = value
            else:
                self.y = value
            self.moved = True
        elif kind == e.EV_REL:
            desk.soon(lambda: desk.wheel(value))
        elif code in self.buttons:
            desk.soon(lambda: desk.button(self.buttons[code], bool(value)))
        else:
            desk.soon(lambda: desk.key(code, bool(value)))

    def syn(self):
        if self.moved:
            self.moved = False
            x, y = self.x, self.y
            self.desk.soon(lambda: self.desk.move(x, y))

    def close(self):
        pass


class Watch:
    """The window list and the counter of layout changes."""

    def __init__(self, desk):
        self.desk, self.lock = desk, threading.Lock()
        self.last, self.ready = None, True

    @property
    def windows(self):
        return self.desk.ask(self.desk.windows)

    @property
    def generation(self):
        w = self.desk.ask(self.desk.front) or {}
        return w.get("id")

    @property
    def focused(self):
        return (self.desk.ask(self.desk.front) or {}).get("id")

    def snapshot(self):
        return True, {w["id"] for w in self._list()}, self.focused

    def _list(self):
        windows = self.windows
        return list(windows.values() if isinstance(windows, dict) else windows)


class Backend:
    name = "niri"

    def __getattr__(self, what):
        return lambda *a, **k: None


def server(desk):
    """(the server module, its context) wired to the pretend desktop."""
    sys.path.insert(0, REPO)
    for name in ("BOOKS", "PREPARED"):  # never what the user's own hands know
        os.environ.setdefault("QWEN_HANDS_" + name, os.path.join(
            TMP, name.lower()))
    import evdev.ecodes as ecodes
    import qwen_hands as q
    ctx = q.make_context(os.path.join(TMP,
                                      "log"))
    screen, pointer, map_ = ctx["screen"], ctx["pointer"], ctx["map"]
    screen.width, screen.height = WIDTH, HEIGHT
    screen.layout = (WIDTH, HEIGHT)
    screen.refresh = screen.ensure = lambda *a: None
    screen.place = lambda *a: (0, 0, WIDTH, HEIGHT)
    for part in (screen, pointer, map_):
        if hasattr(part, "fake"):
            part.fake = None

    class Codes:
        pass
    pointer.evdev = Codes
    pointer.evdev.ecodes = ecodes
    pointer.ui = Device(desk, ecodes)
    pointer.axes = screen.layout
    ctx["fake"] = None
    ctx["capture"] = Camera(desk)
    ctx["niri_watch"] = Watch(desk)
    ctx["_ours"] = set()
    ctx["speed"] = os.environ.get("QWEN_HANDS_SPEED", "fast")
    backend = Backend()
    q.desktop = lambda: backend
    q.focused_window = lambda c, fresh=False: desk.ask(desk.front)
    q.layout_char_map = lambda c=None: CHARS
    q._LAYOUT["dead"] = {}
    q.caps_lock_on = lambda: False
    q.cue = q.cue_key = lambda *a, **k: None    # no popup: nothing real moves
    # nor is there a real mouse to watch: a test stops with ctx["stopped"]
    q.watcher_ready = lambda c, wait_s=0: True
    q.take_turn = lambda c: True  # nor a real mouse to share

    def nothing(*args, **kwargs):
        raise RuntimeError("not in the pretend desktop")

    try:  # what is learned of a program is kept for its version
        import qh_go
        qh_go.version_of = lambda pid, proc="": "sim"
        import qh_tree  # its bus would be the real desktop's
        if os.environ.get("SIM_TREE"):
            import simtree
            qh_tree.Tree = lambda: simtree.Tree(desk)
        else:
            qh_tree.Tree = nothing
    except ImportError:
        pass  # an older copy of the server

    board = {}  # the clipboard, and niri's way to fill it with a window

    def niri(*args):
        if args[-1:] == ("windows",):
            return json.dumps(list(desk.ask(desk.windows).values()))
        if "screenshot-window" not in args:
            nothing()
        number = int(args[args.index("--id") + 1])
        board["image/png"] = desk.ask(lambda: desk.shoot(number))
    q.real_niri = niri
    q.real_clipboard_types = lambda: list(board)
    q.real_clipboard_get = board.get
    q.real_clipboard_set = board.__setitem__
    q.real_clipboard_clear = board.clear
    # the accessibility bus would be the real desktop's
    q.real_elements = lambda c: (None, "this program does not list its "
                                 "elements.")
    for name in ("real_grim", "real_wtype", "real_run_detached"):
        if hasattr(q, name):
            setattr(q, name, nothing)
    return q, ctx


def call(q, ctx, tool, args):
    """(text, picture bytes or None, error?, seconds)."""
    import base64
    start = time.monotonic()
    r = q.handle({"id": 1, "method": "tools/call", "params": {
        "name": tool, "arguments": args}}, ctx)["result"]
    took = time.monotonic() - start
    text = " ".join(c.get("text", "") for c in r["content"])
    pics = [c["data"] for c in r["content"] if c.get("type") == "image"]
    return text, base64.b64decode(pics[0]) if pics else None, \
        bool(r.get("isError")), took


def keep_words(q, path):
    """Write down the words of every view the finder reads: what a book of
    views would know after this run."""
    seen, read = set(), q.qh_target.Finder._read

    def keeping(self, full, scale, places):
        read(self, full, scale, places)
        words = [p.text for p in sorted(self.pieces, key=lambda p: (
            p.y // 12, p.x)) if p.conf > 60 and len(p.text) > 1]
        if words and tuple(words) not in seen:
            seen.add(tuple(words))
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(words, ensure_ascii=False) + "\n")
    q.qh_target.Finder._read = keeping


def serve(q, ctx, inp, out):
    """MCP on stdin and stdout, as main() does it."""
    words = os.environ.get("SIM_WORDS")   # a file: keep what every view says
    if words:
        keep_words(q, words)
    out_q, lock = queue.Queue(), threading.Lock()
    threading.Thread(target=q._reader, args=(ctx, out_q, lock),
                     daemon=True).start()
    while True:
        item = out_q.get()
        if item is None:
            return
        if item[0] != "parse_error":
            resp = q.run_message(item[1], ctx)
            if words and item[1].get("method") == "tools/call":
                try:
                    f = q.finder(ctx)
                    full, scale = f.grab()
                    f._read(full, scale, f._places(full, scale))
                except Exception as e:
                    q.log("words: %r" % e)
            if resp is not None:
                q.send(resp, lock)


def run_app(argv, work):
    """Run the app's file; work(desk) goes in a thread of its own once the
    app is up, and the app ends with it."""
    loop = W.QApplication.exec
    problem = []

    def execute(*_):
        app = W.QApplication.instance()
        desk = Desk()

        def run():
            try:
                end = time.monotonic() + 10
                while not desk.ask(desk.front) and time.monotonic() < end:
                    time.sleep(0.02)
                time.sleep(SLIDE_S + 0.1)
                work(desk)
            except BaseException as e:
                problem.append(e)
            finally:
                desk.soon(lambda: [w.close() for w in
                                   reversed(W.QApplication.topLevelWidgets())])
                desk.soon(app.quit)
        threading.Thread(target=run, daemon=True).start()
        return loop()

    W.QApplication.exec = W.QApplication.exec_ = execute
    was, sys.argv = sys.argv, list(argv)
    try:
        runpy.run_path(argv[0], run_name="__main__")
    except SystemExit:
        pass
    finally:
        sys.argv, W.QApplication.exec = was, loop
    if problem:
        raise problem[0]


def film(desk, ctx, folder):
    """The app's half of the screen, 20 times a second, whenever it changed:
    folder/SECONDS.jpg by the clock of time.monotonic()."""
    from PIL import Image, ImageDraw
    last = None
    while True:
        start = time.monotonic()
        try:
            a = desk.ask(desk.draw)
        except RuntimeError:
            return  # the app has ended
        at = ctx["pointer"].x, ctx["pointer"].y
        if last is None or a is not last[0] or at != last[1]:
            last = a, at
            half = a[::2, WIDTH // 2 - GAP // 2::2]
            pic = Image.fromarray(half.copy())
            if at[0] is not None:
                x, y = (at[0] - WIDTH // 2 + GAP // 2) / 2, at[1] / 2
                ImageDraw.Draw(pic).polygon(
                    [(x, y), (x, y + 20), (x + 5, y + 15), (x + 13, y + 14)],
                    fill="white", outline="black")
            pic.save(os.path.join(folder, "%.3f.jpg" % start), quality=88)
        time.sleep(max(0.005, 0.05 - (time.monotonic() - start)))


def main(argv):
    if argv[:1] == ["--mcp"]:
        def work(desk):
            q, ctx = server(desk)
            if os.environ.get("SIM_FILM"):
                threading.Thread(target=film, daemon=True, args=(
                    desk, ctx, os.environ["SIM_FILM"])).start()
            serve(q, ctx, sys.stdin, sys.stdout)
        run_app(argv[1:], work)
    elif argv[:1] == ["--plan"] and len(argv) > 2:
        with open(argv[1], encoding="utf-8") as f:
            calls = json.load(f)

        def work(desk):
            q, ctx = server(desk)
            for tool, args in calls:
                text, pic, error, took = call(q, ctx, tool, args)
                print(json.dumps({"tool": tool, "s": round(took, 2),
                                  "error": error, "picture": bool(pic),
                                  "text": text}), flush=True)
                if error:  # a model reads it first: handle() counts on that
                    time.sleep(0.6)
            if os.environ.get("SIM_TYPED"):  # a file: every letter typed
                with open(os.environ["SIM_TYPED"], "w",
                          encoding="utf-8") as f:
                    f.write("".join(e["char"] for e in desk.events
                                    if e["kind"] == "char"))
        run_app(argv[2:], work)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
