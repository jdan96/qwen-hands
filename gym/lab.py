#!/usr/bin/env python3
"""A user to test with: the hidden desktop (qh_hidden.py) with the banner on
show, real windows that write down every press and key they get, and a second
mouse and keyboard that play the user. Nothing here touches the real ones.

    python3 gym/lab.py COMMAND ...     runs the command on such a desktop

In there: Window opens a window, User moves and types, Hands is the server.
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

import qh_hidden  # noqa: E402

SIZE = (1600, 1000)
KEYS = {"esc": 1, "tab": 15, "enter": 28, "ctrl": 29, "shift": 42, "alt": 56,
        " ": 57, "f4": 62, "rctrl": 97, "down": 108, "volume": 115,
        "super": 125,
        "-": 12, "'": 40, ",": 51, ".": 52, "/": 53, ";": 39}
UPPER = {"?": "/", ":": ";", "!": "1", "(": "9", ")": "0"}
for _row, _first in (("1234567890", 2), ("qwertyuiop", 16), ("asdfghjkl", 30),
                     ("zxcvbnm", 44)):  # an American keyboard, as in there
    KEYS.update({c: _first + i for i, c in enumerate(_row)})


def main(argv):
    os.environ.setdefault("QWEN_HANDS_HIDDEN_SIZE", "%dx%d" % SIZE)
    return qh_hidden.main(["env", "-u", "QWEN_HANDS_NO_CUE"] + argv)


def sway(*command):
    p = subprocess.run(("swaymsg",) + command, capture_output=True, text=True,
                       timeout=5)
    return p.stdout


def windows():
    """[(title, focused, (x, y, w, h))] of all windows."""
    out = []

    def walk(node):
        if node.get("pid") and not node.get("nodes"):
            r = node["rect"]
            out.append((node.get("name"), node.get("focused"),
                        (r["x"], r["y"], r["width"], r["height"])))
        for n in node.get("nodes", []) + node.get("floating_nodes", []):
            walk(n)
    walk(json.loads(sway("-t", "get_tree", "-r")))
    return out


def focused():
    return next((t for t, on, _ in windows() if on), None)


def until(what, seconds=5.0, every=0.01):
    """The first true value of what(), or its last one after `seconds`."""
    end = time.monotonic() + seconds
    while True:
        got = what()
        if got or time.monotonic() > end:
            return got
        time.sleep(every)


def bubbles():
    """The process ids of the banners on this desktop."""
    here = ("XDG_RUNTIME_DIR=" + os.environ["XDG_RUNTIME_DIR"]).encode()
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                words = f.read().split(b"\0")
            with open("/proc/%s/environ" % pid, "rb") as f:
                ours = here in f.read().split(b"\0")
        except OSError:
            continue  # it has ended, or is somebody else's
        if ours and any(w.endswith(b"bubble.qml") for w in words):
            out.append(int(pid))
    return out


def shot(path, box=None):
    """A picture of the hidden screen, as somebody there would see it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["grim"] + (["-g", "%d,%d %dx%d" % tuple(box)] if box
                               else []) + [path], check=True, timeout=10)
    return path


class Window:
    """One of gym/window.py's windows, at a place of our choice."""

    def __init__(self, title, box, folder, kind="form"):
        self.title, self.box = title, box
        self.log = os.path.join(folder, title.replace(" ", "-") + ".jsonl")
        open(self.log, "w").close()
        sway('for_window [title="^%s$"] floating enable' % title)
        self.it = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "window.py"), title, self.log,
             kind], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)

        def placed():
            if not any(t == title for t, _, _ in windows()):
                return False
            sway('[title="^%s$"] resize set width %d px height %d px, move '
                 'absolute position %d %d' % (title, box[2], box[3], box[0],
                                              box[1]))
            return until(lambda: any(t == title and tuple(r) == tuple(box)
                                     for t, _, r in windows()), 0.5)
        if not until(placed, 10):
            raise RuntimeError("%s did not come up: %r" % (title, windows()))
        until(lambda: self.events("paint"), 5)

    def events(self, *kinds):
        with open(self.log) as f:
            rows = [json.loads(line) for line in f if line.endswith("\n")]
        return [r for r in rows if not kinds or r["kind"] in kinds]

    def holds(self):
        """The last state the window wrote down."""
        rows = self.events("state")
        return rows[-1]["state"] if rows else {}

    def close(self):
        self.it.terminate()
        self.it.wait(5)


class User:
    """Moves and types in there, and tells the server's watcher so, as the
    kernel would (the hidden desktop has no devices to watch)."""

    def __init__(self, pipe):
        self.seat = qh_hidden.Seat(SIZE)
        self.at = [SIZE[0] // 2, SIZE[1] // 2]
        self.pipe = pipe
        self.hands = lambda: []  # what the hands have sent
        self.placed = 0.0
        self.first = None  # when the first count of the last movement went out

    def tell(self, line):
        os.write(self.pipe, (line + "\n").encode())

    def where(self):
        """Where the pointer is now: the hands move the same one."""
        for t, what in reversed(self.hands()):
            if t < self.placed:
                break
            if what.startswith("m "):
                self.at = [int(v) for v in what.split()[1:3]]
                break
        return self.at

    def _place(self):
        self.placed = time.monotonic()
        self.seat.write(3, 0, int(self.at[0]))
        self.seat.write(3, 1, int(self.at[1]))
        self.seat.syn()

    def jump(self, x, y):
        """Only the pointer: nobody is told. To set a scene."""
        self.at = [x, y]
        self._place()

    def move(self, x, y, seconds=0.4):
        """As a hand does: slow, quick, slow; a mouse of 1000 reports/s."""
        x0, y0 = self.where()
        start, told, self.first = time.monotonic(), (0, 0), None
        placed = 0.0
        while True:
            t = min(1.0, (time.monotonic() - start) / seconds)
            s = 10 * t ** 3 - 15 * t ** 4 + 6 * t ** 5
            now = int((x - x0) * s), int((y - y0) * s)
            for axis in (0, 1):
                if now[axis] != told[axis]:
                    self.first = self.first or time.monotonic()
                    self.tell("move %d" % (now[axis] - told[axis]))
            told = now
            if time.monotonic() - placed > 0.008 or t >= 1:
                placed = time.monotonic()
                self.at = [x0 + now[0], y0 + now[1]]
                self._place()
            if t >= 1:
                return
            time.sleep(0.001)

    def nudge(self, counts):
        self.tell("move %d" % counts)

    def button(self, down, code=0x110):
        self.tell("key %d %d" % (code, down))
        self.seat.write(1, code, int(down))
        self.seat.syn()

    def click(self, x=None, y=None, seconds=0.3):
        if x is not None:
            self.move(x, y, seconds)
        self.button(True)
        time.sleep(0.06)
        self.button(False)

    def wheel(self, notches):
        self.tell("wheel")
        self.seat.write(2, 8, notches)
        self.seat.syn()

    def key(self, name, down=None):
        code = KEYS[name]
        for value in (1, 0) if down is None else (int(down),):
            self.tell("key %d %d" % (code, value))
            self.seat.write(1, code, value)
            self.seat.syn()
            time.sleep(0.02)

    def type(self, text, gap=0.03):
        for c in text:
            upper = c.isupper() or c in UPPER
            if upper:
                self.key("shift", True)
            self.key(UPPER.get(c, c.lower()))
            if upper:
                self.key("shift", False)
            time.sleep(gap)

    def talk(self, *texts, final=None, gap=0.3):
        """Holds the talk key and says it: LAB_VOICE. The listener finds the
        words little by little."""
        self.tell("talk 1")
        for text in texts:
            time.sleep(gap)
            self.tell("ears " + json.dumps({
                "is": "text", "text": text, "sure": len(text) * 2 // 3}))
        time.sleep(max(gap, 0.4))
        self.tell("talk 0")
        if final is not False:
            self.tell("ears " + json.dumps({
                "is": "final", "words": [], "began": 0.0,
                "text": final or texts[-1]}))

    def twice(self, name):
        self.key(name)
        time.sleep(0.05)
        self.key(name)


class Hands:
    """The server of a repo, with the user above in its watcher."""

    def __init__(self, folder, repo=REPO, client="claude-code", env=None):
        self.sent_log = os.path.join(folder, "sent.jsonl")
        self.log = os.path.join(folder, "server.log")
        open(self.sent_log, "w").close()
        heard, self.pipe = os.pipe()
        self._start([os.path.abspath(__file__), "--serve", repo, str(heard),
                     self.sent_log], client, dict(os.environ, **(env or {})),
                    pass_fds=(heard,))
        os.close(heard)
        self.user = User(self.pipe)
        self.user.hands = self.sent

    def _start(self, command, client, env, **more):
        with open(self.log, "wb") as log:
            self.it = subprocess.Popen(
                [sys.executable] + command, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=log, text=True, env=env, **more)
        self.answers, self.notes, self.count = {}, [], 0
        self.thinks = 0.0
        self.come = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        self.ask("initialize", {"protocolVersion": "2025-11-25",
                                "capabilities": {},
                                "clientInfo": {"name": client,
                                               "version": "2"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self):
        for line in self.it.stdout:
            m = json.loads(line)
            with self.come:
                if m.get("id") is not None and "method" not in m:
                    self.answers[m["id"]] = time.monotonic(), m
                else:
                    self.notes.append(m)
                self.come.notify_all()

    def send(self, message):
        self.it.stdin.write(json.dumps(message) + "\n")
        self.it.stdin.flush()

    def begin(self, method, params, **more):
        self.count += 1
        self.send({"jsonrpc": "2.0", "id": self.count, "method": method,
                   "params": params})
        return self.count

    def wait(self, number, seconds=30.0):
        """(when, the answer); TimeoutError."""
        with self.come:
            if not self.come.wait_for(lambda: number in self.answers, seconds):
                raise TimeoutError("no answer in %g s" % seconds)
            return self.answers[number]

    def ask(self, method, params, seconds=30.0):
        return self.wait(self.begin(method, params), seconds)[1]["result"]

    def start(self, tool, **args):
        """Begin a call; wait(number) has its answer. After an error it takes
        a moment: a model has to read that, and the server takes a call that
        comes at once for one that was sent together with the failed one."""
        time.sleep(max(0.0, self.thinks - time.monotonic()))
        return self.begin("tools/call", {"name": tool, "arguments": args})

    def call(self, tool, seconds=30.0, **args):
        """(text, is it an error, number of pictures)."""
        return self.told(self.start(tool, **args), seconds)

    def told(self, number, seconds=30.0):
        result = self.wait(number, seconds)[1]["result"]
        parts = result.get("content", [])
        if result.get("isError"):
            self.thinks = time.monotonic() + 0.6
        return "\n".join(p.get("text", "") for p in parts), \
            bool(result.get("isError")), \
            sum(p.get("type") == "image" for p in parts)

    def sent(self, since=0.0):
        """What the hands sent: [(when, "m 5 7 1600 1000"), ...]."""
        with open(self.sent_log) as f:
            rows = [json.loads(line) for line in f if line.endswith("\n")]
        return [(t, what) for t, what in rows if t >= since]

    def _end(self):
        self.it.stdin.close()
        try:
            self.it.wait(5)
        except subprocess.TimeoutExpired:
            self.it.kill()
            self.it.wait()

    def close(self):
        self._end()
        self.user.seat.close()
        os.close(self.pipe)


class Hidden(Hands):
    """Another AI, in a hidden desktop of its own: its window is on this one,
    with one of gym/window.py's in it."""

    def __init__(self, folder, box, repo=REPO, client="claude-code"):
        self.log = os.path.join(folder, "hidden.log")
        self.heard = os.path.join(folder, "inside.jsonl")
        kept = os.path.join(folder, "kept-inside")
        self._start(
            [os.path.join(repo, "qh_hidden.py")], client,
            dict({k: v for k, v in os.environ.items() if k not in (
                "QWEN_HANDS_DESK", "QWEN_HANDS_SEAT", "QWEN_HANDS_NO_CUE")},
                QWEN_HANDS_HIDDEN_VIEW="1", QWEN_HANDS_BOOKS=kept,
                QWEN_HANDS_LOOKS=kept + "-looks",
                QWEN_HANDS_PREPARED=kept + ".json"))
        open(self.heard, "w").close()
        self.call("open_app", command="%s %s Inside %s" % (
            sys.executable, os.path.join(HERE, "window.py"), self.heard))
        self.box = box

        def placed():
            sway('[app_id="^qwen-hands$"] floating enable, resize set width '
                 '%d px height %d px, move absolute position %d %d' % (
                     box[2:] + box[:2]))
            return self.window()[2:] == (box,)
        if not until(placed, 10, 0.1):
            raise RuntimeError("no window of it: %r" % windows())

    def window(self):
        """(title, focused, box) of its window on this desktop."""
        return next((w for w in windows() if (w[0] or "").endswith(
            " - qwen-hands")), (None, False, None))

    def keys(self):
        """The keys that its program has got."""
        with open(self.heard) as f:
            return [r["key"] for r in map(json.loads, f) if r["kind"] == "key"]

    def close(self):
        self._end()


# -- the server's side ------------------------------------------------------

def hear(q, latch, line):
    """What the evdev watcher does with an event."""
    word, *numbers = line.split()
    numbers = [int(n) for n in numbers]
    latch.code = numbers[0] if word == "key" else None
    if word == "move":
        latch.on_move(numbers[0])
    elif word == "wheel":
        latch.on_input()
    elif word == "key":
        code, value = numbers
        if value != 1:
            if hasattr(latch, "on_release"):
                latch.on_release(value)
        elif code == 1:
            latch.on_key("esc")
        elif code in (28, 96):
            latch.on_key("enter")
        elif code >= 0x100:
            latch.on_input()
        else:
            latch.on_key("other")


def voice_in(ctx, line):
    """`talk 1`: the talk key goes down; `ears {...}`: what is heard then;
    `chat {...}`: the chat has ended a turn with this result."""
    word, _, rest = line.partition(" ")
    voice, session = ctx["voice"], ctx["session"]
    if word == "talk":
        voice.key(rest.strip() == "1")
    elif word == "ears":
        session.ears[-1](json.loads(rest))
    elif word == "chat":
        session._on_chat("result", json.loads(rest), time.monotonic())


def with_voice(server, ctx, jobs):
    """The voice as qh_speak.py starts it, without microphone and Claude: what
    it would send is in the log."""
    import qh_speak
    import qh_voice

    class Ears:
        def __init__(self, on, file=None):
            session.ears.append(on)

        def stop(self):
            pass

        cancel = stop
    session = ctx["session"] = qh_speak.Session("KEY_F20",
                                                qh_voice.show_nothing)
    os.unlink(session.line.path)
    session.ears, session.voice.ears_for = [], Ears
    session.voice.send = lambda text: server.log("to the chat: " + text)
    session.attach(server, ctx, jobs)


def serve(repo, pipe, sent_log):
    sys.path.insert(0, repo)
    for name in [n for n in sys.modules if n.startswith("qh_")]:
        del sys.modules[name]
    import qh_hidden as hidden
    import qwen_hands as q
    assert os.path.dirname(os.path.abspath(q.__file__)) == \
        os.path.abspath(repo), q.__file__
    out, syn = open(sent_log, "a", buffering=1), hidden.Seat.syn

    def noted(self):
        for line in self.lines:
            out.write(json.dumps([time.monotonic(), line]) + "\n")
        syn(self)
    hidden.Seat.syn = noted
    make = q.make_context

    def with_user(fake):
        ctx = make(fake)
        latch = q.new_latch(ctx) if hasattr(q, "new_latch") else \
            q.StopLatch(ctx, may_allow=lambda: q.enter_is_for_ai(ctx))

        def read():
            # a number: a pipe we have; else the path of one (mkfifo)
            with open(int(pipe) if pipe.isdigit() else pipe) as f:
                for line in f:
                    if line.startswith(("talk ", "ears ", "chat ")):
                        voice_in(ctx, line)
                    else:
                        hear(q, latch, line)
        threading.Thread(target=read, daemon=True).start()
        return ctx
    q.make_context = with_user
    # nothing of what is learned or kept here goes to the user's own files
    folder = os.path.join(os.path.dirname(os.path.abspath(sent_log)), "kept")
    os.makedirs(folder, exist_ok=True)
    for name in ("BOOKS", "LOOKS", "PREPARED_FILE", "SKILLS_DIR",
                 "REPLAYS_DIR", "SPEED_FILE"):
        setattr(q, name, os.path.join(folder, name.lower()))
    if hasattr(q, "qh_talk"):  # what the bubble says, for the test to see
        heard = q.qh_talk.Talk.heard

        def noted_too(self, what):
            q.sys.stderr.write("bubble says %s\n" % json.dumps(what))
            q.sys.stderr.flush()
            heard(self, what)
        q.qh_talk.Talk.heard = noted_too
    if os.environ.get("LAB_CHAT"):  # this window is the AI app's own
        q.parent_pids = lambda pid=None: {
            w.get("pid") for w in json.loads(q.real_niri(
                "msg", "-j", "windows")) if w["title"] == os.environ["LAB_CHAT"]}
    if os.environ.get("LAB_PATIENCE") and hasattr(q, "qh_pause"):
        q.qh_pause.PATIENCE_S = ("", float(os.environ["LAB_PATIENCE"])),
        q.qh_pause.LEAST_WAIT_S = 1.0
    if os.environ.get("LAB_VOICE"):
        q.main([], with_voice)
    else:
        q.main([])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        serve(*sys.argv[2:5])
    else:
        sys.exit(main(sys.argv[1:]))
