"""The window on the user's desktop that shows a hidden desktop: what its line
says, where it opens, and who has the mouse in there.

  words()     the line above the picture: the banner's words
  View        hidden/qh-window, run by the keeper of the desktop (qh_hidden.py)
  Niri, Sway, Kde  put it where the user wants it, without taking the focus
  join()      for the server inside (qwen_hands.py): that line is its banner,
              and Esc twice in the window takes the mouse from the AI until the
              user gives it back
"""

import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WINDOW = os.path.join(HERE, "hidden", "qh-window")
APP_ID = "qwen-hands"
LINE = 34  # its height, as in qh-window.c
GREEN, AMBER, GREY = "3ddc84", "f0b35a", "c9cdd0"
TAKE = "Esc twice to take over"
GIVE = "Let the AI go on"


# --------------------------------------------------------------------------
# the line
# --------------------------------------------------------------------------

def plain(text, limit=300):
    """On one line, without what separates the fields of a line."""
    text = "".join(c if c.isprintable() else " " for c in str(text or ""))
    return " ".join(text.split())[:limit]


def span(seconds):
    seconds = max(0, seconds or 0)
    return "%.1f s" % seconds if seconds < 60 else \
        "%d min %d s" % divmod(round(seconds), 60)


def total(steps, seconds):
    return "%d step%s in %s" % (steps, "" if steps == 1 else "s",
                                span(seconds))


def back_key():
    """What the key that gives the mouse back is called."""
    name = (os.environ.get("QWEN_HANDS_HIDDEN_BACK") or "Control_R").split()[0]
    return {"control_r": "right Ctrl", "control_l": "left Ctrl",
            "scroll_lock": "Scroll Lock"}.get(name.lower(), name)


def busiest(hands):
    """Of several AIs in one desktop: the one that acts, else the one that
    thinks, else the last one that did something."""
    def rank(guest):
        mode = (guest.get("banner") or {"mode": None})["mode"]
        return {None: 0, "done": 1, "idle": 1, "stopped": 1, "waiting": 2}.get(
            mode, 3), guest.get("news", 0)
    return max(hands, key=rank, default={})


def words(banner=None, theirs=False, ai=True, asks=False):
    """(colour, share done or -1, quiet words, clear words, hint, button).
    `banner` is what the server's popup would show (Popup in qwen_hands.py;
    Banner.qml has the same words). A * lets the arrow breathe."""
    if theirs:
        return GREY, -1, "", "The mouse is yours in here", \
            back_key() + ", or", GIVE if ai else "Give it back"
    if asks:
        return AMBER, -1, "", "It asks something before it closes", \
            "Esc twice to answer", ""
    if not ai:
        return GREY, -1, "", "No AI is at work in here", TAKE, ""
    if not banner:
        return GREEN + "*", -1, "", "Waiting for the AI", TAKE, ""
    mode, view = banner.get("mode"), banner.get("view") or {}
    steps, at = view.get("steps") or [], view.get("at") or 0
    phase = view.get("phase") or "seek"
    if mode == "stopped":
        return GREY, -1, "", "Stopped", TAKE, ""
    if mode == "waiting":
        return GREEN + "*", -1, "", "Thinking", TAKE, ""
    if phase == "fail":
        return AMBER, -1, "Stuck", plain(view.get("note")) or \
            "it is not on the screen", TAKE, ""
    if mode in ("done", "idle"):
        done = mode == "done"
        return GREEN, 1 if done else -1, "Done" if done else "Idle", \
            total(*(view.get("total") or (0, 0))), TAKE, ""
    if phase == "done":
        return GREEN, 1, "Done", total(len(steps), view.get("took")), TAKE, ""
    share = (at + (phase == "lock")) / max(1, len(steps)) \
        if view.get("ahead") else -1
    if at < len(steps):
        verb, what = (list(steps[at]) + ["", ""])[:2]
        return GREEN, share, plain(verb)[:1].upper() + plain(verb)[1:], \
            plain(what), TAKE, ""
    return GREEN, share, "", "The AI is at work", TAKE, ""


# --------------------------------------------------------------------------
# where it opens
# --------------------------------------------------------------------------

class Place:
    """Any desktop: the window opens where the desktop puts it."""

    def before(self):
        """Just before it opens."""

    def opened(self, pid):
        """Waits until the window of that process is there and in its place."""

    def shown(self):
        """Its first picture is on the screen."""

    def after(self):
        """It has closed."""


class Ipc:
    """The messages of swaymsg, without a process for each."""
    COMMAND, SUBSCRIBE, OUTPUTS, TREE = 0, 2, 3, 4

    def __init__(self, path, timeout=3):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        self.sock.connect(path)

    def send(self, kind, text=""):
        data = text.encode()
        self.sock.sendall(b"i3-ipc" + struct.pack("=II", len(data), kind) +
                          data)

    def _all(self, n):
        data = b""
        while len(data) < n:
            more = self.sock.recv(n - len(data))
            if not more:
                raise OSError("the desktop has ended")
            data += more
        return data

    def read(self):
        """(kind, what it says); an event has the highest bit of kind."""
        size, kind = struct.unpack("=II", self._all(14)[6:])
        return kind, json.loads(self._all(size) or b"null")

    def ask(self, kind, text=""):
        self.send(kind, text)
        return self.read()[1]

    def do(self, command):
        for answer in self.ask(self.COMMAND, command):
            if not answer.get("success"):
                raise OSError(answer.get("error") or command)

    def close(self):
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Sway(Place):
    def __init__(self, path, name):
        self.path, self.name = path, name

    def before(self):
        with Ipc(self.path) as ipc:  # sway keeps a rule only once
            ipc.do('no_focus [app_id="^%s$"]' % APP_ID)
            ipc.do('for_window [app_id="^%s$"] move container to workspace '
                   '"%s"' % (APP_ID, self.name.replace('"', "")))


class Niri(Place):
    """All of them on one named workspace, a row of its own at the top: it
    comes with the first window and goes with the last one."""

    def __init__(self, path, name, folder, size=(16, 10)):
        self.path, self.name, self.size = path, name, size
        self.mark = os.path.join(folder, "qwen-hands-workspace")
        self.space = self.events = self.had_focus = None

    def _open(self, what, timeout):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(timeout)
        s.connect(self.path)
        s.sendall(json.dumps(what).encode() + b"\n")
        return s

    def ask(self, what):
        with self._open(what, 3) as s, s.makefile() as f:
            answer = json.loads(f.readline())
        if "Ok" not in answer:
            raise OSError("niri: %s" % answer.get("Err"))
        return answer["Ok"]

    def do(self, action, **args):
        self.ask({"Action": {action: args}})

    def spaces(self):
        return self.ask("Workspaces")["Workspaces"]

    def _ours(self):
        return next((w for w in self.spaces()
                     if (w["name"] or "").lower() == self.name.lower()), None)

    def before(self):
        ours = self._ours()
        if ours is None:
            spaces = self.spaces()
            now = next((w for w in spaces if w["is_focused"]), spaces[0])
            row = [w for w in spaces if w["output"] == now["output"]]
            ours = max(row, key=lambda w: w["idx"])  # the last one is empty
            self.do("SetWorkspaceName", name=self.name,
                    workspace={"Id": ours["id"]})
            if ours["is_active"]:  # the user stays on an empty one
                last = max((w for w in self.spaces()
                            if w["output"] == now["output"]),
                           key=lambda w: w["idx"])
                self.do("FocusWorkspace", reference={"Id": last["id"]})
            self.do("MoveWorkspaceToIndex", index=1,
                    reference={"Id": ours["id"]})
            with open(self.mark, "w", encoding="utf-8") as f:
                f.write("%d" % ours["id"])  # it is ours to take away again
        self.space = ours["id"]
        self.had_focus = self.ask("FocusedWindow")["FocusedWindow"]
        self.events = self._open("EventStream", 15)

    def opened(self, pid):
        """A new window has the focus until it is moved away, which is at
        once: niri hands the focus back to the window that had it; when the
        user is on that row already, we do. Then it gets as wide as its
        picture is at the height of the row."""
        if self.events is None:
            return
        with self.events, self.events.makefile() as f:
            win = next(w for w in (
                json.loads(line).get("WindowOpenedOrChanged", {}).get("window")
                for line in f) if w and w.get("pid") == pid)
        if win["workspace_id"] != self.space:
            self.do("MoveWindowToWorkspace", window_id=win["id"],
                    reference={"Id": self.space}, focus=False)
        elif win["is_focused"] and self.had_focus:
            self.do("FocusWindow", id=self.had_focus["id"])
        if not self.size:
            return
        output = next(w["output"] for w in self.spaces()
                      if w["id"] == self.space)
        room = self.ask("Outputs")["Outputs"][output]["logical"]["width"]
        wide = (win["layout"]["window_size"][1] - LINE) * \
            self.size[0] / self.size[1]
        self.do("SetWindowWidth", id=win["id"], change={
            "SetProportion": min(100, 1 + 100 * wide / room)})

    def after(self):
        try:
            with open(self.mark, encoding="utf-8") as f:
                space = int(f.read())
        except (OSError, ValueError):
            return  # it was there before: the user's own
        ours = self._ours()
        if ours and ours["id"] == space:  # not one of a niri before this one
            if any(w["workspace_id"] == space
                   for w in self.ask("Windows")["Windows"]):
                return
            self.do("UnsetWorkspaceName", reference={"Id": space})
        os.unlink(self.mark)


KWIN_PLACE_JS = """
let now = workspace.activeWindow, had = now;
workspace.windowActivated.connect(w => {
    if (w !== now) { had = now; now = w; }
});
workspace.windowAdded.connect(w => {
    if (String(w.resourceClass) !== %s) return;
    const there = workspace.desktops.find(d => d.name.toLowerCase() === %s);
    if (there) w.desktops = [there];
    if (w === now) workspace.activeWindow = had;
});
"""


class Kde(Place):
    """KWin gives a new window the focus. A script of ours in KWin gives it
    back in the same moment, before a key can go to the wrong window: then the
    new one stands behind the one the user works in, and in the task bar. If
    one of their virtual desktops has the name, it opens on that one."""

    def __init__(self, env, name):
        self.env, self.name, self.file = env, name, None
        self.script = "qwen-hands-window-%d-%d" % (os.getpid(), id(self))

    def kwin(self, method, *args):
        import qh_desktop
        with qh_desktop.one_kwin_script(self.env.get("XDG_RUNTIME_DIR")):
            try:
                p = subprocess.run(
                    ["busctl", "--user", "call", "org.kde.KWin", "/Scripting",
                     "org.kde.kwin.Scripting", method, "s" * len(args), *args],
                    env=self.env, capture_output=True, text=True, timeout=5)
            except subprocess.TimeoutExpired:
                raise OSError("KWin does not answer")
        if p.returncode:
            raise OSError("KWin: " + p.stderr.strip())

    def before(self):
        self.file = tempfile.NamedTemporaryFile(
            "w", suffix=".js", prefix="qh-", encoding="utf-8")
        self.file.write(KWIN_PLACE_JS % (json.dumps(APP_ID),
                                         json.dumps(self.name.lower())))
        self.file.flush()
        self.kwin("loadScript", self.file.name, self.script)
        self.kwin("start")  # all that do not run yet

    def shown(self):
        file, self.file = self.file, None
        if file:
            file.close()
            self.kwin("unloadScript", self.script)

    after = shown  # when it closes before that


def place(outside, name, size):
    """How the window gets to its place on the desktop of `outside`."""
    if name and outside.get("NIRI_SOCKET"):
        return Niri(outside["NIRI_SOCKET"], name,
                    outside.get("XDG_RUNTIME_DIR") or "/tmp", size)
    if name and outside.get("SWAYSOCK"):
        return Sway(outside["SWAYSOCK"], name)
    if name and "KDE" in outside.get("XDG_CURRENT_DESKTOP", "").split(":"):
        return Kde(dict(os.environ, **outside), name)
    return Place()


# --------------------------------------------------------------------------
# the window, for the keeper of the desktop
# --------------------------------------------------------------------------

class View:
    """hidden/qh-window with its place. `env` is what a program of the user's
    own desktop gets; `log` a file."""

    def __init__(self, source, title, env, where, log, preexec=None):
        self.where, self.log, self.said = where, log, None
        self.buffer, self.seen = b"", False  # it has shown a picture
        self._try(where.before)
        self.it = subprocess.Popen(
            [WINDOW, source, plain(title)], env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=log, preexec_fn=preexec,
            bufsize=0)  # so that nothing is left to write when it is gone
        self.title = title
        threading.Thread(target=self._try, args=(where.opened, self.it.pid),
                         daemon=True).start()

    def _try(self, what, *args):
        """The window counts, not its place."""
        try:
            what(*args)
        except (OSError, ValueError, LookupError, StopIteration) as e:
            self.log.write(("window: %r\n" % e).encode())
            self.log.flush()

    def tell(self, *fields):
        try:
            self.it.stdin.write(("\t".join(
                "%g" % f if isinstance(f, (int, float)) else plain(f)
                for f in fields) + "\n").encode())
        except (OSError, ValueError):
            pass  # it is closing

    def name(self, title):
        if title != self.title:
            self.title = title
            self.tell("title", title)

    def line(self, *fields):
        if fields != self.said:
            self.said = fields
            self.tell("line", *fields)

    def hands(self, theirs):
        self.tell("hands", int(theirs))

    def read(self):
        """What it says: [[word, ...], ...]; None when it has ended."""
        data = os.read(self.it.stdout.fileno(), 4096)
        if not data:
            return None
        *lines, self.buffer = (self.buffer + data).split(b"\n")
        if not self.seen and any(x.startswith(b"shown") for x in lines):
            self.seen = True
            threading.Thread(target=self._try, args=(self.where.shown,),
                             daemon=True).start()
        return [line.decode().split("\t") for line in lines]

    def close(self):
        self.tell("quit")
        try:
            self.it.wait(1)
        except subprocess.TimeoutExpired:
            self.it.kill()
            self.it.wait()
        self.it.stdin.close()
        self.it.stdout.close()
        self._try(self.where.after)


def in_front(hands, ctx):
    """For a server on the user's own desktop: do they type into the window of
    a hidden one? Esc twice in there is for the AI inside, not for this one."""
    return (hands.focused_window(ctx) or {}).get("app_id") == APP_ID


# --------------------------------------------------------------------------
# the server inside
# --------------------------------------------------------------------------

# How long a call may wait before the AI's app gives up on it: Codex ends one
# after 60 s, Qwen Code and Gemini after ten minutes; Claude Code lets it go on
# in the background, and its result wakes the AI.
PATIENCE_S = (("claude", 1500.0), ("qwen", 500.0), ("gemini", 500.0),
              ("", 50.0))
ROUNDS = 3          # so many looks in vain, and the AI ends its turn
NEW_TURN_S = 60.0   # so long without a call: the user has written since

TAKEN = ("The user took over. They use the mouse and keyboard in this hidden "
         "desktop now, so do nothing more in it. Call look: it waits until "
         "they give them back, and shows what has changed. If they still have "
         "them then, end your turn and say where you stopped; %s or the "
         "button in the line of that window lets you go on.")
STILL = ("The user still has the mouse in this hidden desktop. %s")
AGAIN = "Call look once more to go on waiting, or end your turn."
ENOUGH = ("End your turn now: say where you stopped, and that %s or the button "
          "in the line of its window lets you go on.")
ENDED = ("This hidden desktop has ended, and its programs with it: somebody has "
         "closed it, or it broke down. Nothing works in here any more. Tell "
         "the user; the next session with qwen-hands gets a new one.")
RETURNED = ("The user had the mouse and keyboard in here for %s and has given "
            "them back. The screen may have changed")


def client_name(params):
    info = params.get("clientInfo") if isinstance(params, dict) else None
    return str(info.get("name") or "").lower() if isinstance(info, dict) else ""


class Link:
    """This server's line to the keeper of the desktop it works in. `hands` is
    the module qwen_hands."""

    def __init__(self, hands, ctx, path):
        self.hands, self.ctx = hands, ctx
        self.lock = threading.Lock()
        self.free = threading.Event()  # the user does not have the mouse
        self.free.set()
        self.ended = False
        self.had = None       # so many seconds, and the AI does not know yet
        self.rounds, self.asked = 0, 0.0
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(path)
        self.say({"as": "hands", "pid": os.getpid()})
        lines = self.sock.makefile(encoding="utf-8")
        self.hear(lines.readline())  # who has the mouse now
        threading.Thread(target=self.listen, args=(lines,),
                         daemon=True).start()

    def say(self, what):
        try:
            with self.lock:
                self.sock.sendall((json.dumps(what) + "\n").encode())
        except OSError:
            pass  # the desktop has ended; the next action finds out

    def listen(self, lines):
        try:
            for line in lines:
                self.hear(line)
        except (OSError, ValueError):
            pass
        self.ended = True
        self.free.set()

    def hear(self, line):
        what = json.loads(line or "{}")
        if what.get("x"):  # sway was not ready when this server started
            os.environ["DISPLAY"] = what["x"]
        if "size" in what:  # of the screen in here: read it anew
            self.ctx["screen"].checked = 0.0
        if what.get("mouse") == "user":
            self.taken()
        elif what.get("after") is not None:  # they had it: now, or before
            self.returned(what["after"])     # this server started

    def taken(self):
        self.free.clear()
        self.had = None  # of the time before
        self.rounds, self.asked = 0, time.monotonic()
        self.hands._cue["over"] = False
        latch = self.hands.StopLatch(self.ctx)
        latch.device = "the window of the hidden desktop"
        latch.stop("you pressed Esc twice in its window")
        end = time.monotonic() + 1
        while self.hands._cue["running"] and time.monotonic() < end:
            time.sleep(0.005)  # a step lets go of what it holds as it ends
        self.say({"free": True})

    def returned(self, seconds):
        self.had = seconds
        while self.hands._cue["running"]:  # a slow step of the plan that they
            time.sleep(0.005)  # interrupted: the rest was for the old screen
        with self.ctx["cancel_lock"]:
            if not self.ctx.get("client_gone"):
                self.ctx["stopped"] = False
                self.ctx.pop("stopped_why", None)
        if self.hands._cue["state"] == "stopped":
            self.hands.cue(self.ctx, "idle")
        self.free.set()

    # -- what a call finds ---------------------------------------------------

    def waited(self, name):
        """A call has come while the user has the mouse. True when it may go
        on: they gave it back, which a look waits for."""
        if self.had is not None and self.free.wait(1):
            return True  # returned() is just about to say so
        now, before = time.monotonic(), self.asked
        self.asked = now
        if self.hands._cue.get("over") or now - before > NEW_TURN_S:
            # the AI's turn was over: they have written to it since, and are
            # not in the window any more (that the keeper knows)
            self.hands._cue["over"] = False
            self.rounds = 0
            self.say({"may": "go on"})
            self.free.wait(1)
        if name == "look" and not self.free.is_set():
            who, ctx = self.ctx.get("client") or "", self.ctx
            end = now + next(s for key, s in PATIENCE_S if key in who)
            mine = ctx.get("current")
            while time.monotonic() < end and not self.free.wait(0.1):
                if ctx.get("client_gone") or \
                        "gave_up" in ctx and ctx["gave_up"] == mine:
                    break
                if self.another():
                    return False  # nobody waits for this one any more
            self.asked = time.monotonic()
            self.rounds += 1
        return self.free.is_set()

    def another(self):
        """Another call stands behind the one that waits: the AI's app has let
        that one go on in the background."""
        queue = self.ctx.get("queue")
        if queue is None:
            return False
        with queue.mutex:
            return any(item and isinstance(item[1], dict) and
                       item[1].get("method") == "tools/call"
                       for item in queue.queue)

    def still(self, name):
        """The answer to a call that may not go on."""
        if name != "look":
            return self.hands.STOP_MESSAGE
        return STILL % (AGAIN if self.rounds < ROUNDS else
                        ENOUGH % back_key())

    def news(self, name, args):
        """The first answer after they gave it back: what they did shows in a
        picture. An action is not done, it was meant for the old screen."""
        seconds, self.had = self.had, None
        self.say({"told": True})
        told = RETURNED % span(seconds)
        acting = name in self.hands.ACTING_TOOLS
        self.ctx["screen"].refresh()
        self.ctx["map"].refresh_default()
        result = self.hands.TOOL_FUNCS["look"]({} if acting else args,
                                               self.ctx)
        told += ", so nothing was done: this is what it looks like now. " \
            "Do it again if it still fits." if acting else "."
        result.setdefault("content", []).insert(
            0, {"type": "text", "text": told})
        return result


def answer(ctx, name, args, aloud=False):
    """What a call gets instead of being done, because the user has or had the
    mouse in this hidden desktop, or it is gone; None: go on as usual. aloud:
    the user asked for it, and knows what they have done in there."""
    link = ctx.get("_link")
    if link is None or name == "hook":
        return None
    if link.ended:
        return link.hands.err_result(ENDED)
    if name == "windows":
        return None
    if not link.free.is_set() and not link.waited(name):
        return link.hands.err_result(link.still(name))
    if link.had is not None and not aloud and (
            name == "look" or name in link.hands.ACTING_TOOLS):
        return link.news(name, args if isinstance(args, dict) else {})
    return None


class Shown:
    """Stands for the process of the banner: the line is always there."""
    pid = 0

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        pass

    kill = terminate


def line_popup(hands, link):
    """hands.Popup, with the line of the window as its banner."""

    class Line(hands.Popup):
        over_programs = False  # it is in the user's window, not in there

        @staticmethod
        def command():
            return "qh-window"

        def _write(self):
            link.say({"banner": {"mode": self.mode, "why": self.why,
                                 "view": self.view}})

        def show(self, on, stay=0):
            with self.lock:
                self.missing = False
                if on and (self.proc is None or self.leaving):
                    self.proc, self.leaving = Shown(), False
                    self.label, self.view, self.planned = "", {}, False
                if self.proc is not None:
                    self._write()  # "done" and "idle" stay until the next step
                self.leaving = not on

        def leave(self):
            pass

        def _tidy(self):
            pass
    return Line()


def instructions(ctx, text):
    """What the AI reads first, as it is in a hidden desktop."""
    if ctx.get("_link"):
        for what, instead in (
                (r"drives the user's real mouse and keyboard",
                 "drives a mouse and keyboard of its own in a hidden desktop, "
                 "while the user goes on with theirs elsewhere"),
                (r"The user stops you by [^.]*\.",
                 "The user may watch in a window, and takes over there by "
                 "pressing Esc twice."),
                (r" The dark strip .*?\.(?= |$)", "")):
            text = re.sub(what, instead, text)
    return text


def join(hands, ctx):
    """Called once by the server that runs in a hidden desktop. One that shall
    have the banner of the real desktop (without QWEN_HANDS_NO_CUE) is a test
    of that banner: it stays as it is."""
    path = os.environ.get("QWEN_HANDS_DESK")
    if not path or not os.environ.get("QWEN_HANDS_NO_CUE"):
        return
    try:
        link = Link(hands, ctx, path)
    except (OSError, ValueError) as e:
        hands.log("no line to the hidden desktop's window: %s" % e)
        return
    ctx["_link"] = link
    hands.STOP_MESSAGE = TAKEN % back_key()
    del os.environ["QWEN_HANDS_NO_CUE"]  # the line is the banner
    # a pause by a movement and questions on the screen need the real one
    os.environ["QWEN_HANDS_PAUSE"] = "0"
    hands.noctalia_popup = lambda: False
    hands._popup = line_popup(hands, link)


if __name__ == "__main__":
    sys.exit("qh_window.py is a part of qh_hidden.py")
