#!/usr/bin/env python3
"""The hidden desktop: programs run, are looked at and clicked in a place of
their own, while the user goes on with their mouse and keyboard.

    qh_hidden.py                        an MCP server like qwen_hands.py that
                                        works in there
    qh_hidden.py COMMAND ...            runs a command in there
    qh_hidden.py open [--name NAME] [--size WxH] [--sound] [--no-window]
                      COMMAND ...       starts a program in there and returns;
                                        it stays until it ends or is closed
    qh_hidden.py list
    qh_hidden.py show [NAME]            its window, if it is not there
    qh_hidden.py close [--now] [NAME]   asks its programs to close, so that
                                        they can save, and ends it

Every desktop has a keeper: a process that starts a sway without a screen, a
message bus of its own and a mouse and keyboard that exist only in there
(hidden/qh-seat), and shows it all in a window (hidden/qh-window, qh_window.py).
It ends when nobody needs it: no server or command works in there, and nothing
that `open` started runs any more. Programs are asked to close before that.

Settings (environment):
  QWEN_HANDS_HIDDEN_NAME=NAME   work in the desktop of that name if there is
                                one, so that a new session finds its programs
  QWEN_HANDS_HIDDEN_VIEW=1      show it in a window (with `open`: always)
  QWEN_HANDS_HIDDEN_WORKSPACE   where the window opens on niri and sway, and on
                                KDE if there is a virtual desktop of that name:
                                "hands"; empty: where the desktop puts it
  QWEN_HANDS_HIDDEN_SIZE        of its screen: 1600x1000, or 1920x1080@120Hz
  QWEN_HANDS_HIDDEN_RESIZE=1    its screen gets the size of the window
  QWEN_HANDS_HIDDEN_X=1         for games: the graphics card draws, also when
                                there is no window to show it in
  QWEN_HANDS_HIDDEN_SOUND=1     its programs may be heard
  QWEN_HANDS_HIDDEN_BACK        the keys that give the mouse back to the AI:
                                "Control_R Pause" (right Ctrl, or Pause)
  QWEN_HANDS_HIDDEN_FILM=FOLDER keeps every picture
"""

import contextlib
import fcntl
import glob
import json
import os
import selectors
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

import qh_window

HERE = os.path.dirname(os.path.abspath(__file__))
SEAT = os.path.join(HERE, "hidden", "qh-seat")
OUTSIDE = ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "SWAYSOCK",
           "NIRI_SOCKET", "HYPRLAND_INSTANCE_SIGNATURE", "I3SOCK",
           "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION",
           "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID", "XAUTHORITY",
           "AT_SPI_BUS_ADDRESS", "XDG_SESSION_ID", "QWEN_HANDS_DESKTOP")
# only sway knows which number its X display got: it writes it down. Xwayland
# itself starts with the first program that needs it
CONFIG = """output HEADLESS-1 mode {size}
xwayland enable
swaybg_command -
default_border none
default_floating_border none
focus_on_window_activation focus
exec echo $DISPLAY > '{folder}/x-new' && mv '{folder}/x-new' '{folder}/x-display'
"""
# sway may have a file capability, and such a program is not told that its
# parent has ended (ends_with_us): this shell is, and takes sway with it
AROUND = """trap 'kill $it' TERM; "$@" & it=$!; wait $it; wait $it 2>/dev/null"""
PREFIX = "qh-hidden-"
CLOSE_S = 10       # what a program gets to close its windows, then to end
ASKS_S = 2         # a window still there after this asks something
EMPTY_S = 5        # the user's window stays so long without a program in it
LOADING_S = 120    # a program without a window any more may be loading
STARTING_S = 600   # ... and one that has not had any may be starting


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


# --------------------------------------------------------------------------
# processes and folders
# --------------------------------------------------------------------------

PR_SET_PDEATHSIG, PR_SET_NAME, PR_SET_CHILD_SUBREAPER = 1, 15, 36
LIBC = None  # for the keeper


def ends_with_us():
    """For a child: it ends when the keeper does, however that happens."""
    LIBC.prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)


def which(name):
    """shutil.which, which takes longer to load than all of the rest."""
    for folder in [""] if "/" in name else os.get_exec_path():
        path = os.path.join(folder, name)
        if os.access(path, os.X_OK) and not os.path.isdir(path):
            return path
    return None


def processes():
    """{pid: (parent, when it started)} of all there are."""
    out = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/%s/stat" % pid) as f:  # the name may hold spaces
                it = f.read().rpartition(")")[2].split()
            out[int(pid)] = int(it[1]), int(it[19])
        except (OSError, ValueError, IndexError):
            pass
    return out


def alive(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rpartition(")")[2].split()[0] not in "ZX"
    except (OSError, IndexError):
        return False


def inhabitants(folder, guests=(), helpers=()):
    """The processes that belong to a hidden desktop: what the keeper started,
    and all that has its folder in the environment (a container, like Steam's,
    changes XDG_RUNTIME_DIR). Not those who came to it, with what they run in
    their own session, and not sway with its Xwayland, which programs need
    until they have ended."""
    them, me, out, sessions = processes(), os.getpid(), [], set()
    marks = {b"XDG_RUNTIME_DIR=" + folder.encode(),
             b"QWEN_HANDS_DESK=" + os.path.join(folder, "desk").encode()}
    for pid in guests:
        try:
            sessions.add(os.getsid(pid))
        except OSError:
            pass

    def ours(pid):
        while pid in them:
            if pid == me:
                return True
            pid = them[pid][0]
        return False
    for pid, (parent, started) in them.items():
        if started < them[me][1] or pid == me or pid in helpers or \
                pid in guests or parent in helpers:
            continue
        try:
            with open("/proc/%d/comm" % pid) as f:
                if f.read().strip() == "Xwayland":
                    continue
            with open("/proc/%d/environ" % pid, "rb") as f:
                there = not marks.isdisjoint(f.read().split(b"\0"))
            if (there or ours(pid)) and os.getsid(pid) not in sessions:
                out.append(pid)
        except OSError:
            pass  # it has just ended, or it is somebody else's
    return out


def signal_all(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def remove(folder):
    """The folder and what is in it, but nothing that is mounted there: a
    portal may show the user's own files in it."""
    try:
        with open("/proc/self/mountinfo") as f:
            mounts = [line.split()[4] for line in f]
    except OSError:
        mounts = []
    for path in mounts:
        if path.startswith(folder + "/"):
            for tool in ("fusermount3", "fusermount"):
                if which(tool):
                    subprocess.call([tool, "-uz", path],
                                    stderr=subprocess.DEVNULL)
                    break

    def clear(path, disk):
        try:
            for entry in list(os.scandir(path)):
                if entry.is_dir(follow_symlinks=False):
                    if os.lstat(entry.path).st_dev == disk:
                        clear(entry.path, disk)
                else:
                    os.unlink(entry.path)
            os.rmdir(path)
        except OSError:
            pass
    try:
        clear(folder, os.lstat(folder).st_dev)
    except OSError:
        pass


def size_of(text):
    """(1920, 1080) of "1920x1080@120Hz"."""
    w, h = text.lower().partition("@")[0].split("x")
    return int(w), int(h)


def card_with_screen():
    """The graphics card the user's screen is on: pictures drawn there can be
    shown without leaving it. None when that is not known."""
    for path in sorted(glob.glob("/sys/class/drm/card*-*/status")):
        try:
            with open(path) as f:
                if f.read().strip() != "connected":
                    continue
        except OSError:
            continue
        card = os.path.basename(os.path.dirname(path)).split("-")[0]
        for node in glob.glob("/sys/class/drm/%s/device/drm/renderD*" % card):
            return "/dev/dri/" + os.path.basename(node)
    return None


# --------------------------------------------------------------------------
# the keeper
# --------------------------------------------------------------------------

class Keeper:
    """A process of its own, one for each hidden desktop. Everybody else talks
    to it through the socket "desk" in its folder, in lines of JSON:

      {"as": "server"|"command"}   somebody who works in there, as long as the
                                   connection lasts -> {"env": what makes a
                                   program run in there}
      {"as": "hands"}              a qwen_hands.py -> {"mouse": "ai"|"user",
                                   "x": the X display}, and the mouse again
                                   whenever that changes; "after": the user
                                   had it for so many seconds, and no AI has
                                   been told
      {"banner": ...}              what it does now, for the line
      {"free": true}               it has let go of the mouse
      {"told": true}               the AI knows that the user had it
      {"may": "go on"}             the user has written to the AI
      {"do": "open"|"show"|"close"|"list", ...}
    """

    def __init__(self, folder, about, door):
        self.folder, self.about, self.door = folder, about, door
        self.log = open(os.path.join(folder, "log"), "ab", buffering=0)
        self.select = selectors.DefaultSelector()
        self.env = {}           # what makes a program run in here
        self.guests = {}        # connection -> what is known of it
        self.left = []          # those who are gone, but wait for the end
        self.helpers = []       # sway and what else runs for everybody
        self.programs = []      # what `open` has started
        self.windows, self.owners = [], set()
        self.stale, self.seen_at = True, 0.0
        self.empty = time.monotonic()      # since when there is no window
        self.had_window = self.opened = False
        self.view, self.wanted = None, self.about["view"]
        self.last = self.about["name"] or "Hidden desktop"
        self.dismissed = self.focused = False
        self.theirs, self.since, self.take_by = False, 0.0, None
        self.worked, self.had = False, None     # has an AI; "after", above
        self.closing = None     # since when its windows are asked to close
        self.over, self.errors = False, 0

    # -- its start -----------------------------------------------------------

    def helper(self, *command, env=None):
        p = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                             stdout=self.log, stderr=self.log, env=env,
                             preexec_fn=ends_with_us)
        self.helpers.append(p)
        return p

    def wait_for(self, process, *starts):
        """Files whose names start so, once they are all there; None when the
        process ends before."""
        end = time.monotonic() + 10
        while time.monotonic() < end and process.poll() is None:
            there = [n for n in sorted(os.listdir(self.folder))
                     if not n.endswith(".lock")]
            found = [next((n for n in there if n.startswith(s)), None)
                     for s in starts]
            if all(found):
                return found
            time.sleep(0.002)
        return None

    def start_sway(self):
        """The graphics card draws when somebody looks, or a game needs it;
        without one the processor does."""
        about, folder = self.about, self.folder
        config = os.path.join(folder, "sway.conf")
        with open(config, "w", encoding="utf-8") as f:
            f.write(CONFIG.format(size=about["size"], folder=folder))
        env = dict(os.environ, WLR_BACKENDS="headless",
                   WLR_LIBINPUT_NO_DEVICES="1")
        card = card_with_screen()
        if card:
            env.setdefault("WLR_RENDER_DRM_DEVICE", card)
        best = about["renderer"] or (
            "gles2" if about["x11"] or about["view"] else "pixman")
        for renderer in dict.fromkeys((best, "pixman")):
            sway = self.helper("sh", "-c", AROUND, "sh", "sway", "-c", config,
                               env=dict(env, WLR_RENDERER=renderer))
            made = ("sway-ipc", "wayland-")
            found = self.wait_for(sway, *made)
            if found:
                return [sway] + found
            self.stop([sway])
            for name in os.listdir(folder):
                if name.startswith(made):
                    os.unlink(os.path.join(folder, name))
        raise RuntimeError("sway did not start")

    def stop(self, helpers):
        for p in helpers:
            p.terminate()
        for p in helpers:
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                signal_all([pid for pid, (parent, _) in processes().items()
                            if p.pid in (pid, parent)], signal.SIGKILL)
                p.wait()
        self.helpers = [p for p in self.helpers if p not in helpers]

    def ask_sway(self, kind, text=""):
        """None when it does not answer: it may be busy, or has ended."""
        try:
            with qh_window.Ipc(self.env["SWAYSOCK"]) as sway:
                return sway.ask(kind, text)
        except (OSError, ValueError) as e:
            self.log.write(("keeper, sway: %r\n" % e).encode())
            return None

    def tell_sway(self, command):
        self.ask_sway(0, command)

    def start(self, guest):
        env, about, folder = os.environ, self.about, self.folder
        self.watch(self.door, self.come_in)
        sway, ipc, screen = self.start_sway()
        bus = "unix:path=%s/bus" % folder
        self.env = {
            "XDG_RUNTIME_DIR": folder, "XDG_SESSION_TYPE": "wayland",
            "SWAYSOCK": os.path.join(folder, ipc), "WAYLAND_DISPLAY": screen,
            "DBUS_SESSION_BUS_ADDRESS": bus,
            # programs tell what is in their windows over the same bus
            "AT_SPI_BUS_ADDRESS": bus,
            "QT_QPA_PLATFORM": "wayland;xcb", "GDK_BACKEND": "wayland,x11",
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "GTK_A11Y": "atspi",
            "QWEN_HANDS_SEAT": "1", "QWEN_HANDS_NO_CUE": "1",
            "QWEN_HANDS_DESK": os.path.join(folder, "desk")}
        if about["sound"] and about["outside"].get("XDG_RUNTIME_DIR"):
            home = about["outside"]["XDG_RUNTIME_DIR"]
            self.env["PULSE_SERVER"] = env.get("PULSE_SERVER") or \
                "unix:%s/pulse/native" % home
            self.env["PIPEWIRE_RUNTIME_DIR"] = \
                env.get("PIPEWIRE_RUNTIME_DIR") or home
        if b'"server"' in guest.recv(4096, socket.MSG_PEEK):
            # it needs longer to load than the rest of this takes, and gets
            # the X display when it comes back as "hands"
            self.guest_says(guest)
        x_display = self.wait_for(sway, "x-display")
        if not x_display:
            raise RuntimeError("sway has ended")
        with open(os.path.join(folder, x_display[0]), encoding="utf-8") as f:
            shown = f.read().strip()
        if shown:
            self.env["DISPLAY"] = shown
        env.update(self.env)
        # after sway: the bus starts programs too, and they need its display
        if not self.wait_for(self.helper(
                "dbus-daemon", "--session", "--nofork", "--nopidfile",
                "--address=" + bus), "bus"):
            raise RuntimeError("the message bus did not start")
        for registry in ("/usr/lib/at-spi2-registryd",
                         "/usr/libexec/at-spi2-registryd"):
            if os.access(registry, os.X_OK):
                self.helper(registry)
                break
        if about["film"]:
            self.helper(sys.executable, os.path.join(HERE, "qh_film.py"),
                        about["film"])
        self.events = qh_window.Ipc(self.env["SWAYSOCK"], 30)
        self.events.ask(qh_window.Ipc.SUBSCRIBE, '["window", "shutdown"]')
        self.watch(self.events.sock, self.sway_says)
        self.watch_process(sway)

    def watch(self, what, then):
        self.select.register(what, selectors.EVENT_READ, then)

    def watch_process(self, process):
        """Wakes the keeper when it ends."""
        fd = os.pidfd_open(process.pid)

        def ended():
            self.select.unregister(fd)
            os.close(fd)
            process.poll()
            if process in self.helpers:
                self.over = True  # sway is gone, and all windows with it
        self.watch(fd, ended)

    # -- its life ------------------------------------------------------------

    def run(self, guest):
        """`guest` is the connection to whoever has started us."""
        global LIBC
        import ctypes
        LIBC = ctypes.CDLL(None)
        LIBC.prctl(PR_SET_NAME, b"qh-keeper", 0, 0, 0)
        # orphans in here come to us
        LIBC.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
        wake, tell = os.pipe()
        os.set_blocking(tell, False)
        signal.set_wakeup_fd(tell, warn_on_full_buffer=False)

        def stop(*_):
            self.over = True
        for name in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(name, stop)
        signal.signal(signal.SIGCHLD, lambda *_: None)
        self.watch(wake, lambda: (os.read(wake, 4096), self.reap()))
        self.meet_guest(guest, "first")
        try:
            try:
                self.start(guest)
            except Exception as e:
                with open(self.log.name, errors="replace") as f:
                    self.answer(guest, {"error": "%s\n%s" % (
                        e, f.read()[-2000:])})
                raise
            now = 0.0
            while not self.over:
                for key, _ in self.select.select(self.next_turn(now)):
                    self.safely(key.data)
                now = time.monotonic()
                for what in (self.look, self.mind_the_mouse,
                             self.mind_the_end, self.mind_the_window):
                    self.safely(what, now)
        finally:
            self.end()

    def safely(self, what, *args):
        """One mistake here does not take the programs with it."""
        try:
            what(*args)
        except Exception:
            import traceback
            self.log.write(traceback.format_exc().encode())
            self.errors += 1
            if self.errors > 100:
                raise

    def reap(self):
        """Orphans end here; what we started ourselves is asked by its name."""
        known = {p.pid: p for p in self.helpers + self.programs}
        if self.view:
            known[self.view.it.pid] = self.view.it
        while True:
            try:
                it = os.waitid(os.P_ALL, 0,
                               os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if it is None:
                    return
                if it.si_pid in known:
                    known[it.si_pid].poll()
                else:
                    os.waitpid(it.si_pid, 0)
            except ChildProcessError:
                return

    def next_turn(self, last):
        """How long nothing can happen by itself since the `last` look at the
        clock; None: until something does."""
        times = [self.seen_at + 0.25] if self.stale else []
        if self.take_by:
            times.append(self.take_by)
        if not self.windows:
            times += [self.empty + s for s in
                      (EMPTY_S, CLOSE_S, LOADING_S, STARTING_S)]
        if self.closing:
            times += [self.closing + s for s in (ASKS_S, ASKS_S + 1, CLOSE_S)]
            if not self.windows:
                times.append(last + 0.05)  # its programs are ending
        times = [t for t in times if t >= last]
        return max(0.0, min(times) - time.monotonic()) + 0.001 \
            if times else None

    def come_in(self):
        self.meet_guest(self.door.accept()[0])

    def meet_guest(self, guest, kind=None):
        guest.settimeout(1)
        self.guests[guest] = {"as": kind, "data": b""}
        self.watch(guest, lambda: self.guest_says(guest))

    def guest_says(self, guest):
        about = self.guests[guest]
        try:
            data = guest.recv(65536)
        except OSError:
            data = b""
        if not data:
            self.select.unregister(guest)
            del self.guests[guest]
            self.left.append(guest)  # it may wait until all of it is gone
            return
        *lines, about["data"] = (about["data"] + data).split(b"\n")
        for line in lines:
            try:
                self.hear(guest, about, json.loads(line))
            except Exception as e:
                self.log.write(("keeper, a message: %r\n" % e).encode())
                self.answer(guest, {"error": str(e)})

    def answer(self, guest, what):
        try:
            guest.sendall((json.dumps(what) + "\n").encode())
        except OSError:
            pass  # its end is noticed when it is read

    def hear(self, guest, about, what):
        if about["as"] == "first":  # it says now what it is
            about["as"] = None
        if "as" in what:
            about.update({k: what.get(k) for k in ("as", "pid")})
            if what["as"] == "hands":
                self.worked = True
                self.answer(guest, {
                    "mouse": "user" if self.theirs else "ai",
                    "after": self.had, "x": self.env.get("DISPLAY")})
            else:
                self.meet(what)
                self.answer(guest, {"env": self.env})
            self.closing = None  # somebody works in here again
        elif "banner" in what:  # twice a second, also when nothing is new
            if what["banner"] != about.get("banner"):
                about["news"] = time.monotonic()
            about["banner"] = what["banner"]
        elif "free" in what:
            about["free"] = True
        elif "told" in what:
            self.had = None
        elif "may" in what:
            if self.theirs and not self.focused:
                self.give_back()
        elif "do" in what:
            self.answer(guest, getattr(self, "do_" + what["do"])(what, about))

    def meet(self, what):
        """Whoever comes knows the user's desktop as it is now."""
        if what.get("outside", {}).get("WAYLAND_DISPLAY"):
            self.about["outside"] = what["outside"]
        if what.get("view"):
            self.wanted, self.dismissed = True, False

    # -- what one can ask for ------------------------------------------------

    def do_open(self, what, _):
        self.meet(what)
        p = subprocess.Popen(
            what["argv"], cwd=what["cwd"], env=dict(what["env"], **self.env),
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            start_new_session=True, preexec_fn=ends_with_us)
        self.programs.append(p)
        self.watch_process(p)
        self.opened, self.closing = True, None
        self.had_window, self.empty = bool(self.windows), time.monotonic()
        return dict(self.do_list(what, _), pid=p.pid)

    def do_show(self, what, _):
        self.meet(dict(what, view=True))
        if not what["outside"].get("WAYLAND_DISPLAY"):
            return {"error": "there is no desktop here to show it on"}
        return self.do_list(what, _)

    def do_close(self, what, about):
        if what.get("now"):
            self.over = True
        else:
            self.close_all()
            about["waits"] = True  # it hears when something keeps it open
        return {}

    def do_list(self, what, _):
        return {"name": self.about["name"], "size": self.about["size"],
                "windows": [w["title"] for w in self.windows],
                "at work": sum(g["as"] == "hands"
                               for g in self.guests.values()),
                "shown": self.view is not None,
                "mouse": "user" if self.theirs else "ai"}

    # -- the programs' windows -----------------------------------------------

    def sway_says(self):
        try:
            self.events.read()
        except (OSError, ValueError):
            self.over = True
        self.stale = True

    def look(self, now):
        """Which windows there are; a program that changes its title all the
        time does not keep us busy."""
        if not self.stale or now - self.seen_at < 0.25 and self.windows:
            return
        tree, self.seen_at, found = \
            self.ask_sway(qh_window.Ipc.TREE), now, []
        if tree is None:
            return
        self.stale = False

        def walk(node):
            inner = node.get("nodes", []) + node.get("floating_nodes", [])
            if node.get("pid") and not inner:
                x = node.get("window_properties") or {}
                found.append({
                    "id": node["id"], "pid": node["pid"],
                    "title": node.get("name") or "",
                    "app": node.get("app_id") or x.get("class") or "",
                    "focused": node.get("focused")})
            for n in inner:
                walk(n)
        walk(tree)
        if self.windows and not found:
            self.empty = now
        self.had_window |= bool(found)
        self.owners |= {w["pid"] for w in found}
        self.windows = found

    def called(self):
        """The name of the program in here, for the window's title."""
        if not self.windows:
            return self.last
        win = next((w for w in self.windows if w["focused"]), self.windows[0])
        app = win["app"].lower()
        if not hasattr(self, "menu"):
            import qh_apps
            self.menu = {}
            for ident, (name, _) in qh_apps.entries().items():
                self.menu.setdefault(ident.lower(), name)
                self.menu.setdefault(ident.lower().split(".")[-1], name)
        self.last = self.menu.get(app) or win["title"] or win["app"] or \
            self.last
        return self.last

    # -- the window on the user's desktop ------------------------------------

    def asks(self, now):
        return bool(self.closing and self.windows) and \
            now - self.closing > ASKS_S

    def mind_the_window(self, now):
        outside = self.about["outside"]
        want = self.wanted and outside.get("WAYLAND_DISPLAY") and (
            now - self.empty < EMPTY_S if self.view and not self.windows else
            self.windows and (self.view or not self.closing or self.asks(now)))
        if want and not self.view:
            env = {k: v for k, v in os.environ.items() if k not in self.env}
            env.update(outside)
            self.view = qh_window.View(
                os.path.join(self.folder, self.env["WAYLAND_DISPLAY"]),
                self.called() + " - qwen-hands", env,
                qh_window.place(
                    outside, self.about["workspace"],
                    None if self.about["resize"] else
                    size_of(self.about["size"])), self.log,
                ends_with_us)
            self.watch(self.view.it.stdout, self.view_says)
        elif self.view and not want:
            self.shut_window()
        if self.view:
            hands = [g for g in self.guests.values() if g["as"] == "hands"]
            self.view.name(self.called() + " - qwen-hands")
            self.view.line(*qh_window.words(
                qh_window.busiest(hands).get("banner"), self.theirs,
                bool(hands), self.asks(now)))

    def shut_window(self):
        view, self.view, self.focused = self.view, None, False
        self.select.unregister(view.it.stdout)
        view.close()
        self.give_back()

    def view_says(self):
        lines = self.view.read()
        if lines is None:  # it, or the user's desktop, has ended
            seen, self.wanted = self.view.seen, False
            self.shut_window()
            if seen and not self.at_work():
                self.close_all()
            return
        for what, *more in lines:
            if what == "take":
                self.take()
            elif what == "give":
                self.give_back()
            elif what in ("in", "out"):
                self.focused = what == "in"
            elif what == "close":
                self.user_closes()
                if not self.view:
                    return
            elif what == "area" and self.about["resize"]:
                self.about["size"] = "%dx%d" % (
                    max(320, int(more[0])), max(200, int(more[1]))) + \
                    "".join(self.about["size"].partition("@")[1:])
                self.tell_sway("output HEADLESS-1 mode " +
                               self.about["size"])
                self.tell_hands({"size": self.about["size"]})

    def at_work(self):
        return any(g["as"] for g in self.guests.values())

    def user_closes(self):
        """Closing the window ends the programs in it, as with any window; but
        while an AI works in there only the view is closed: it goes on."""
        if self.at_work():
            self.wanted, self.dismissed = False, True
            self.shut_window()
        elif not self.closing:
            self.close_all()
        elif self.asks(time.monotonic()):
            self.over = True  # the second time: whatever it asks

    # -- who has the mouse ---------------------------------------------------

    def tell_hands(self, what):
        for guest, about in list(self.guests.items()):
            if about["as"] == "hands":
                if "mouse" in what:
                    about["free"] = what["mouse"] != "user"
                    about["banner"] = None  # what it did before is over
                self.answer(guest, what)

    def take(self):
        """The user wants it: they get it when the AI's hands have let go."""
        if not self.theirs:
            self.theirs, self.since = True, time.monotonic()
            self.take_by = self.since + 1.2
            self.closing = None  # they answer what it asks
            self.tell_hands({"mouse": "user"})

    def mind_the_mouse(self, now):
        if self.take_by and (now >= self.take_by or all(
                g.get("free") for g in self.guests.values()
                if g["as"] == "hands")):
            self.take_by = None
            self.view.hands(True)

    def give_back(self):
        if self.theirs:
            self.theirs, self.take_by = False, None
            if self.view:
                self.view.hands(False)
            seconds = round(time.monotonic() - self.since, 1)
            if self.worked:  # also for one that starts later: the same AI may
                self.had = seconds          # come back with a new server
            self.tell_hands({"mouse": "ai", "after": seconds})

    # -- its end -------------------------------------------------------------

    def needed(self, now):
        if self.at_work() or self.theirs and self.windows:
            return True
        if self.dismissed or not self.opened:
            return False  # nobody would see it, or it was the AI's
        if self.windows:
            return True
        if any(p.poll() is None for p in self.programs):
            return now - self.empty < (
                LOADING_S if self.had_window else STARTING_S)
        # a launcher has started something else, or only services are left
        return now - self.empty < CLOSE_S and bool(inhabitants(
            self.folder, (), {p.pid for p in self.helpers}))

    def close_all(self):
        """Asks the windows there are to close. One that comes after this
        asks the user something: that one is not to be closed."""
        self.closing = time.monotonic()
        for win in self.windows:
            self.tell_sway("[con_id=%d] kill" % win["id"])

    def mind_the_end(self, now):
        needed = self.needed(now)
        if needed or self.closing is None:
            while needed and self.left:
                self.left.pop().close()  # others go on in here
            if needed and self.closing is None:
                return
        if self.closing is None:
            self.close_all()
            if self.dismissed:  # should something ask, they have to see it
                self.wanted, self.dismissed = self.about["view"], False
        late = now - self.closing
        if not self.windows:
            busy = any(p.poll() is None for p in self.programs) or \
                any(alive(pid) for pid in self.owners)
            self.over = not busy or now - max(
                self.empty, self.closing) > CLOSE_S
        elif late > ASKS_S + 1 and (self.view or needed):
            for guest, about in self.guests.items():
                if about.pop("waits", False):
                    self.answer(guest, {"asks": [w["title"]
                                                 for w in self.windows]})
            if not self.view:  # nobody can answer it: it stays open
                self.closing = None
        elif late > CLOSE_S and not self.view:
            self.over = True

    def end(self):
        """Nothing stays: programs first, sway and the folder last."""
        if self.view:
            try:
                self.shut_window()
            except (OSError, ValueError):
                pass
        guests = {g["pid"] for g in self.guests.values() if g.get("pid")}
        helpers = {p.pid for p in self.helpers}
        for sig, patience in ((signal.SIGTERM, 3), (signal.SIGKILL, 1)):
            left = inhabitants(self.folder, guests, helpers)
            if not left:
                break
            signal_all(left, sig)
            end = time.monotonic() + patience
            while time.monotonic() < end and any(map(alive, left)):
                time.sleep(0.02)
                self.reap()
        self.stop(self.helpers)
        # one that was just becoming another program looked like nobody's
        signal_all(inhabitants(self.folder, guests, helpers), signal.SIGKILL)
        remove(self.folder)


# --------------------------------------------------------------------------
# those who come to it
# --------------------------------------------------------------------------

def settings(env=os.environ):
    def on(name):
        return env.get("QWEN_HANDS_HIDDEN_" + name) == "1"
    film = env.get("QWEN_HANDS_HIDDEN_FILM")
    return {"name": env.get("QWEN_HANDS_HIDDEN_NAME") or "",
            "size": env.get("QWEN_HANDS_HIDDEN_SIZE") or "1600x1000",
            "workspace": env.get("QWEN_HANDS_HIDDEN_WORKSPACE", "hands"),
            "film": os.path.abspath(film) if film else "",
            "renderer": env.get("WLR_RENDERER") or "",
            "x11": on("X"), "sound": on("SOUND"), "view": on("VIEW"),
            "resize": on("RESIZE")}


def outside(env=os.environ):
    """The user's desktop, for the window."""
    out = {k: env[k] for k in OUTSIDE + ("XDG_RUNTIME_DIR",) if env.get(k)}
    if not out.get("WAYLAND_DISPLAY"):
        import qh_desktop
        qh_desktop.fill_env(out)
    return out


def runtime():
    """The user's own folder, also when the AI app does not tell its servers
    which one that is: in /tmp nobody would find what `open` has started."""
    # sockets have short names, so not in a deep temporary folder
    for folder in (os.environ.get("XDG_RUNTIME_DIR"),
                   "/run/user/%d" % os.getuid()):
        if folder and os.path.isdir(folder):
            return folder
    return "/tmp"


def is_ours(desk):
    """In /tmp other users can make a folder of that name, or a link. Who
    comes to a desktop goes on with the environment its keeper tells, so that
    would run their programs; and to clear it away could delete our files."""
    try:
        folder = os.lstat(os.path.dirname(desk))
    except OSError:
        return False
    return stat.S_ISDIR(folder.st_mode) and folder.st_uid == os.getuid()


def send(sock, what):
    sock.sendall((json.dumps(what) + "\n").encode())


def ask(sock, what):
    """(answer, the lines after it); None when the keeper has ended."""
    send(sock, what)
    lines = sock.makefile(encoding="utf-8")
    line = lines.readline()
    return (json.loads(line) if line else None), lines


def connect(folder):
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.connect(os.path.join(folder, "desk"))
        return sock
    except OSError:
        sock.close()
        return None


def desks():
    """[(connection, what it says about itself)] of all that run."""
    out = []
    for desk in sorted(filter(is_ours, glob.glob(os.path.join(
            runtime(), PREFIX + "*", "desk"))), key=os.path.getmtime):
        sock = connect(os.path.dirname(desk))
        if sock is None:
            remove(os.path.dirname(desk))  # its keeper was killed
            continue
        sock.settimeout(5)
        try:
            about, _ = ask(sock, {"do": "list"})
        except (OSError, ValueError):
            about = None
        sock.settimeout(None)
        if about:
            out.append((sock, about))
        else:
            sock.close()
    return out


def find(name, found=None):
    """The connection to the desktop of that name; without one, to the only
    one there is; else None."""
    found = desks() if found is None else found
    right = [d for d in found if not name or
             d[1]["name"].lower() == name.lower()]
    for sock, _ in found:
        if len(right) != 1 or sock is not right[0][0]:
            sock.close()
    return right[0][0] if len(right) == 1 else None


@contextlib.contextmanager
def one_by_one():
    """Who looks for a desktop, and starts it when there is none, does both in
    here: of several at once the first starts it, and the others find it."""
    place = os.open(runtime(), os.O_RDONLY)
    try:
        fcntl.flock(place, fcntl.LOCK_EX)
        yield
    finally:
        os.close(place)


def start(about):
    """A new desktop: the connection to its keeper."""
    for name in ("sway", "dbus-daemon"):
        if not which(name):
            sys.exit("qwen-hands hidden desktop: %s is not installed" % name)
    if not os.access(SEAT, os.X_OK):
        sys.exit("qwen-hands hidden desktop: run hidden/build.sh first")
    folder = os.path.join(runtime(), PREFIX + os.urandom(6).hex())
    os.mkdir(folder, 0o700)
    desk = os.path.join(folder, "desk")
    door = socket.socket(socket.AF_UNIX)
    door.bind(desk + "~")
    door.listen(16)  # who comes now waits until all of it is there
    os.rename(desk + "~", desk)  # one that refuses is a dead keeper's
    ours, its = socket.socketpair()
    child = os.fork()
    if not child:
        try:
            keep(folder, about, its, door)
        finally:
            os._exit(1)
    its.close()
    door.close()
    os.waitpid(child, 0)
    return ours


def keep(folder, about, guest, door):
    """The keeper, in the new process: nothing of the old one stays, and it is
    nobody's child: whoever ends with all its children does not take it along,
    and Ctrl+C is not for it."""
    os.setsid()
    if os.fork():
        os._exit(0)
    os.chdir("/")
    out = os.open(os.path.join(folder, "log"),
                  os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    for fd, to in ((os.open(os.devnull, os.O_RDONLY), 0), (out, 1), (out, 2)):
        os.dup2(fd, to)
    ours = [2] + sorted((guest.fileno(), door.fileno())) + [1 << 20]
    for before, after in zip(ours, ours[1:]):
        os.closerange(before + 1, after)
    for name in OUTSIDE:
        os.environ.pop(name, None)
    os.environ["XDG_RUNTIME_DIR"] = folder
    try:
        Keeper(folder, about, door).run(guest)
    except Exception:
        sys.excepthook(*sys.exc_info())
        os._exit(1)
    os._exit(0)


def enter(argv):
    """The server, or a command, in the desktop of that name or a new one."""
    about = dict(settings(), outside={})
    if about["view"] or about["sound"]:
        about["outside"] = outside()
    if about["name"]:
        with one_by_one():
            desk = find(about["name"]) or start(about)
    else:
        desk = start(about)
    try:
        answer, lines = ask(desk, {
            "as": "command" if argv else "server", "pid": os.getpid(),
            "outside": about["outside"], "view": about["view"]})
    except OSError:
        answer = None
    if not answer or answer.get("error"):
        sys.exit("the hidden desktop did not start: %s" %
                 (answer or {}).get("error", "it has ended"))
    env = {k: v for k, v in os.environ.items() if k not in OUTSIDE}
    env.setdefault("QWEN_HANDS_SPEED", "instant")
    env.update(answer["env"])
    if not argv:
        # the connection stays open as long as the server lives
        desk.set_inheritable(True)
        server = os.path.join(HERE, "qwen_hands.py")
        os.execve(sys.executable, [sys.executable, server], env)
    code = 127
    try:
        code = subprocess.call(argv, env=env)
    except OSError as e:
        print("%s: %s" % (argv[0], e.strerror or e), file=sys.stderr)
    finally:
        desk.shutdown(socket.SHUT_WR)
        lines.read()  # until it is all gone, or others go on in there
    return code


def cli_open(argv):
    """open [options] COMMAND ..."""
    about = dict(settings(), view=True, outside=outside())
    while argv and argv[0].startswith("--"):
        option = argv.pop(0)
        if option in ("--name", "--size") and argv:
            about[option[2:]] = argv.pop(0)
        elif option == "--sound":
            about["sound"] = True
        elif option == "--no-window":
            about["view"] = False
        elif option == "--":
            break
        else:
            sys.exit("open: unknown option %s" % option)
    if not argv:
        sys.exit("open: which program?")
    if not which(argv[0]):
        sys.exit("open: there is no program %s" % argv[0])
    with one_by_one():
        there = about["name"] and find(about["name"])
        if not about["name"]:
            taken = set()
            for sock, other in desks():
                taken.add(other["name"])
                sock.close()
            name = os.path.splitext(os.path.basename(argv[0]))[0]
            about["name"], n = name, 1
            while about["name"] in taken:
                n += 1
                about["name"] = "%s-%d" % (name, n)
        there = there or start(about)
    answer, _ = ask(there, {
        "do": "open", "argv": argv, "cwd": os.getcwd(),
        "env": {k: v for k, v in os.environ.items() if k not in OUTSIDE},
        "outside": about["outside"], "view": about["view"]})
    if not answer or answer.get("error"):
        sys.exit("open: %s" % (answer or {}).get("error", "it has ended"))
    print("%s runs in the hidden desktop %r. An AI works in it with "
          "QWEN_HANDS_HIDDEN_NAME=%s" % (argv[0], answer["name"],
                                         answer["name"]))
    return 0


def cli_list(_, found=None):
    found = desks() if found is None else found
    for sock, d in found:
        sock.close()
        print("%-16s %-14s %-9s %-10s %s" % (
            d["name"] or "(no name)", d["size"],
            "user" if d["mouse"] == "user" else
            "AI" if d["at work"] else "no AI",
            "in window" if d["shown"] else "no window",
            ", ".join(d["windows"]) or "no program"))
    if not found:
        print("no hidden desktop runs")
    return 0


def which_one(argv):
    name = argv[0] if argv else os.environ.get("QWEN_HANDS_HIDDEN_NAME")
    found = desks()
    desk = find(name, found)
    if desk is None:
        if name or len(found) > 1:
            print("there is no hidden desktop called %r:" % name if name else
                  "which one?", file=sys.stderr)
        cli_list(None, found)
        sys.exit(1)
    return desk


def cli_show(argv):
    answer, _ = ask(which_one(argv), {"do": "show", "outside": outside()})
    if not answer or answer.get("error"):
        sys.exit("show: %s" % (answer or {}).get("error", "it has ended"))
    return 0


def cli_close(argv):
    now = "--now" in argv
    desk = which_one([a for a in argv if a != "--now"])
    _, lines = ask(desk, {"do": "close", "now": now})
    for line in lines:
        print("It is still open: %s. Answer it in its window (show), or end "
              "it all the same (close --now)." % ", ".join(
                  '"%s"' % title for title in json.loads(line)["asks"]))
        return 1
    return 0


COMMANDS = {"open": cli_open, "list": cli_list, "show": cli_show,
            "close": cli_close}


def main(argv):
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if argv and argv[0] in COMMANDS:
        return COMMANDS[argv[0]](argv[1:])
    return enter(argv[1:] if argv[:1] == ["--"] else argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
