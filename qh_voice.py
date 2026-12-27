"""Hold a key, speak, and the hands start.

Listening happens only while the talk key is down, or between two short
presses. The sound goes to a process of its own (qh_ears.py) that starts with
the key and ends with the sentence; it stays on this PC. What is certain and
harmless may start before the sentence is over (qh_early.py), "this" and
"there" get the places where the pointer was (qh_this.py), and the rest goes
to the AI as text.

Two ways to run it:

1. Inside the qwen-hands server of a running chat: set QWEN_HANDS_TALK_KEY
   (e.g. KEY_RIGHTCTRL) in the settings of that server. The sentence arrives
   in the chat as a "channel" message; Claude Code only accepts those when it
   was started with --dangerously-load-development-channels server:qwen-hands
2. By itself, from a key binding of the desktop:
       python3 qh_voice.py --key KEY_F13
   It listens at once, starts its own `claude` meanwhile, and stays for
   QWEN_HANDS_VOICE_STAY seconds (300) after the last sentence.

python3 qh_voice.py --setup gets the speech model (0.5 GB) and its Python.
"""

import argparse
import json
import os
import queue
import re
import shlex
import socket
import subprocess
import sys
import threading
import time

import qh_early
import qh_this
import qh_where

HERE = os.path.dirname(os.path.abspath(__file__))
HOLD_S = 0.35    # a shorter press starts listening, the next one ends it
SILENT_S = 10.0  # ...or so long without a word: it was an accident
STAY_S = float(os.environ.get("QWEN_HANDS_VOICE_STAY", "300"))
THREADS = int(os.environ.get("QWEN_HANDS_EARS_THREADS", "3"))
SPOKEN = ("The user says things aloud; you get what speech recognition "
          "heard. A word that makes no sense is a hearing mistake: take the "
          "thing on the screen that sounds like it. Do it at once.")


def ears_place():
    """(python, model file) of the listener. QWEN_HANDS_EARS: its folder."""
    folder = os.environ.get("QWEN_HANDS_EARS") or os.path.join(
        os.path.expanduser("~"), ".local", "share", "qwen-hands", "ears")
    python = os.environ.get("QWEN_HANDS_EARS_PYTHON") or os.path.join(
        folder, "venv", "bin", "python")
    model = os.environ.get("QWEN_HANDS_EARS_MODEL") or os.path.join(
        folder, MODEL[0])
    return python, model


class Ears:
    """One listening. on(event) gets the lines of qh_ears.py as dicts, in a
    thread of its own; the last one is "final", "error" or "ended"."""

    def __init__(self, on, file=None):
        python, model = ears_place()
        for path in (python, model):
            if not os.path.exists(path):
                raise OSError("%s is missing: run python3 %s --setup" % (
                    path, os.path.join(HERE, "qh_voice.py")))
        self.p = subprocess.Popen(
            [python, os.path.join(HERE, "qh_ears.py"), model, "--threads",
             str(THREADS)] + (["--file", file] if file else []),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._run, args=(on,), daemon=True).start()

    def _run(self, on):
        for line in self.p.stdout:
            try:
                on(json.loads(line))
            except ValueError:
                continue
        self.p.wait()
        on({"is": "ended"})

    def _tell(self, line):
        try:
            self.p.stdin.write(line + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass  # it has ended; the "ended" event says so

    def names(self, names):
        """Words that are likely to be said, the likeliest first."""
        self._tell(json.dumps({"names": list(names)}))

    def stop(self):
        self._tell("stop")

    def cancel(self):
        self._tell("cancel")


# ---- showing words: the bubble is somebody else's work ---------------------

def show_nothing(state, text="", sure=0):
    """What Voice calls whenever there is something to show. Replace it with
    ctx["show_words"] = function. It must return at once.
    state "listening": the microphone is open; text is what was heard so far,
                       of which the first `sure` letters will stay
          "heard":     the key is up, the microphone closed; the final text
          "doing":     what is being done for it, or the AI's last word
          "off":       nothing (more) to show; text says why, or is empty"""


def show_in_terminal(state, text="", sure=0, out=sys.stderr):
    """A plain stand-in for the bubble: one line that is written over."""
    if state == "listening":
        line = "\r\033[K( ) %s\033[2m%s\033[0m" % (text[:sure], text[sure:])
    else:
        line = "\r\033[K%s %s\n" % ({"heard": " > ", "doing": " = "}.get(
            state, " . "), text)
    out.write(line)
    out.flush()


# ---- the talk key and one sentence ------------------------------------------

class Sentence:
    """What is said during one press of the key, and what was done for it."""

    def __init__(self):
        self.ears = self.follow = None
        self.steps = qh_early.Listener({})
        self.trail = []     # (when, x, y) of the pointer meanwhile
        self.notes = []     # the steps done without the AI
        self.over = False   # its text is final, or it was called off


class Note:
    """One step: ok is None while it runs, then what the hands said."""

    def __init__(self, step):
        self.step, self.ok, self.text, self.failed = step, None, "", None


class Voice:
    """From the talk key to the hands and the AI.

    hands: names() -> {"program": Names, "window": ..., "control": ...},
           eyes() -> a function that finds the user's pointer, or None
           start(step, then) does a step; then(ok, text) reports it
           stop() ends what the hands are doing, at once
           look() -> what the window in front shows, as text for the AI
           under(x, y), in_picture(x, y): see qh_this.told
           again() -> a stop is over: there is a new request
    send(text): gives the sentence to the AI
    show(state, text, sure): see show_nothing

    Whoever watches the keyboard also watches for the user's stop, so key()
    and moved() return at once; two threads do the rest, in order."""

    def __init__(self, hands, send, show=show_nothing, ears=Ears,
                 clock=time.monotonic):
        self.hands, self.send, self.show = hands, send, show
        self.ears_for, self.clock = ears, clock
        self.state = "idle"        # "held", "open": the microphone is on
        self.now = None            # the Sentence that is being said
        self.used = clock()        # when it was needed last
        self.down, self.pressed = False, 0.0
        self._jobs, self._asks = queue.Queue(), queue.Queue()
        for jobs in (self._jobs, self._asks):
            threading.Thread(target=self._work, args=(jobs,),
                             daemon=True).start()

    def _work(self, jobs):
        while True:
            job, args = jobs.get()
            try:
                job(*args)
            except Exception as e:  # the next sentence must still work
                self.show("off", "%s: %s" % (type(e).__name__, e))
            finally:
                jobs.task_done()

    def _soon(self, job, *args):
        self._jobs.put((job, args))

    # -- the key --

    def key(self, down):
        """The talk key went down or up."""
        self.down = down
        self._soon(self._key, down, self.clock())

    def _key(self, down, at):
        self.used = at
        if down and self.state == "idle":
            self.pressed = at
            self._begin()
        elif down:
            self._end()
        elif self.state == "held":
            if at - self.pressed >= HOLD_S:
                self._end()
            else:  # until the next press; by accident, it ends by itself
                self.state = "open"
                timer = threading.Timer(SILENT_S, self._soon, (
                    self._silent, self.now))
                timer.daemon = True
                timer.start()

    def tapped(self):
        """It had gone up again before anybody could see it."""
        self._soon(lambda: self._key(False, self.pressed))

    def other_key(self, escape=False):
        """Another key while the talk key is down: that was a shortcut, not
        speech. Between two presses only Escape calls it off."""
        if self.down or self.state != "idle":
            self._soon(self._other_key, escape)

    def _other_key(self, escape):
        if self.state == "held" or self.state == "open" and escape:
            self._call_off()

    def moved(self):
        """The user moved the mouse."""
        now = self.now
        if now and now.follow:
            now.follow.moved()

    # -- listening --

    def begin(self, file=None):
        """Listen, as if the key went down now; to a file in tests."""
        self.down, self.pressed = True, self.clock()
        self._soon(self._begin, file)

    def _begin(self, file=None):
        s = Sentence()
        try:
            s.ears = self.ears_for(lambda event: self._soon(
                self._heard, s, event), **({"file": file} if file else {}))
        except OSError as e:
            self.show("off", str(e))
            return
        self.now, self.state = s, "held"
        self.show("listening")
        eyes = self.hands.eyes()
        if eyes:
            s.follow = qh_where.Follow(
                eyes, lambda *at: s.trail.append(at), self.clock)
        threading.Thread(target=self._names, args=(s,), daemon=True).start()

    def _names(self, s):
        """Meanwhile: what can be opened and clicked here."""
        s.steps.names = self.hands.names()

    def _close(self):
        """The microphone goes off, and nobody looks where the pointer is."""
        s, self.now, self.state = self.now, None, "idle"
        if s.follow:
            s.follow.close()
        return s

    def _end(self):
        self._close().ears.stop()

    def _call_off(self):
        s = self._close()
        s.over = True
        s.ears.cancel()
        self.show("off")

    def _silent(self, s):
        if s is self.now and self.state == "open" and not s.steps.heard:
            self._call_off()

    def _heard(self, s, event):
        kind = event.get("is")
        if s.over:
            return
        if kind == "text" and s is self.now:
            self.show("listening", event["text"], event["sure"])
            step = s.steps.feed(event["text"])
            if step:
                self._start(s, step)
        elif kind in ("final", "error", "ended"):
            s.over = True
            if s is self.now:  # a file is over, or the listener broke
                self._close()
            if kind == "final":
                self._said(s, event)
            else:
                self.show("off", event.get("text", "the listener ended"))

    # -- doing it --

    def _start(self, s, step, failed=None):
        note = Note(step)
        note.failed = failed
        s.notes.append(note)
        self.show("doing", "%s %s" % (step.kind, step.name))
        self.hands.start(step, lambda ok, text: self._soon(
            self._done, note, ok, text))

    def _done(self, note, ok, text):
        note.ok, note.text = ok, text
        if not ok and note.failed:
            note.failed()

    def _said(self, s, event):
        text = event["text"].strip()
        self.used = self.clock()
        if not text:
            self.show("off")
            return
        self.show("heard", text, len(text))

        def ask():
            self._asks.put((self._ask, (s, text, event)))
        step = s.steps.feed(text, over=True)
        if step:  # it needs no AI, unless the hands cannot do it
            self._start(s, step, ask)
        elif s.steps.complete:  # done before the sentence was over
            s.notes[-1].failed = ask
            if s.notes[-1].ok is False:
                ask()
        else:
            if qh_early.corrects(text):
                self.hands.stop()
            ask()

    def _ask(self, s, text, event):
        """Give the sentence to the AI, with all that belongs to it."""
        began = event.get("began") or 0.0
        points = qh_this.pointed([(w, a + began, b + began) for w, a, b in
                                  event.get("words") or ()], s.trail)
        lines = [text]
        if points:
            lines.append(qh_this.told(points, self.hands.under,
                                      self.hands.in_picture))
        for note in s.notes:
            if note.ok:
                lines.append("Done already, while they spoke: %s %s. %s" % (
                    note.step.kind, note.step.name, note.text))
            elif note.ok is None:
                lines.append("Under way already: %s %s." % note.step[:2])
        lines.append(self.hands.look())
        self.hands.again()
        self.send("\n".join(line for line in lines if line))


# ---- the hands of the server --------------------------------------------------

LANGUAGES = "en", "es", "pt"  # those of the verbs in qh_early


def menu_names():
    """[(name, command)] of the installed programs: their names in these
    languages, what they are ("Web Browser"), and the end of the id."""
    import qh_apps
    known, out, done = qh_apps.entries(), [], set()
    for folder in qh_apps.folders():
        try:
            files = sorted(f for f in os.listdir(folder)
                           if f.endswith(".desktop"))
        except OSError:
            continue
        for f in files:
            ident = f[:-8]
            if ident in done or ident not in known:
                continue
            done.add(ident)
            command = shlex.join(known[ident][1])
            names = [known[ident][0], ident.split(".")[-1]]
            try:
                with open(os.path.join(folder, f), encoding="utf-8",
                          errors="replace") as lines:
                    for line in lines:
                        if line.startswith("[") and names[2:]:
                            break  # the rest is about its actions
                        key, _, value = line.partition("=")
                        kind, _, lang = key.strip().partition("[")
                        if kind in ("Name", "GenericName") and (
                                not lang or lang[:2] in LANGUAGES):
                            names.append(value.strip())
            except OSError:
                pass
            out += [(name, command) for name in dict.fromkeys(names)]
    return out


class Hands:
    """Steps go through the same door as the AI's own calls: one after the
    other in the server's main thread, with the popup and the stop.
    jobs: put(("job", function)) runs it there."""

    def __init__(self, server, ctx, jobs):
        self.q, self.ctx, self.jobs = server, ctx, jobs
        self.programs = None, None

    def _call(self, tool, **args):
        r = self.q.handle({"jsonrpc": "2.0", "id": "voice", "method":
                           "tools/call", "params": {
                               "name": tool, "arguments": args}}, self.ctx)
        r = r["result"]
        return not r.get("isError"), " ".join(
            c.get("text", "") for c in r.get("content", ()))

    def _wait(self, job, seconds):
        """What a job in the main thread returns; None when it takes longer
        or cannot be done."""
        got = queue.Queue()

        def run():
            try:
                got.put(job())
            except Exception as e:
                self.q.log("voice: %r" % e)
                got.put(None)
        self.jobs.put(("job", run))
        try:
            return got.get(timeout=seconds)
        except queue.Empty:
            return None

    # -- what can be named --

    def names(self):
        return {"program": self.all_programs(), "window": self.windows(),
                "control": self._wait(self.controls, 3)}

    def all_programs(self):
        """The installed programs, read again when one came or went."""
        import qh_apps
        stamp = []
        for folder in qh_apps.folders():
            try:
                stamp.append(os.stat(folder).st_mtime_ns)
            except OSError:
                stamp.append(0)
        if self.programs[0] != stamp:
            self.programs = stamp, qh_early.Names(menu_names())
        return self.programs[1]

    def _windows(self):
        watch = self.ctx.get("niri_watch")
        if watch is None or not watch.snapshot()[0]:
            return []
        with watch.lock:
            return [dict(w) for w in watch.windows.values()]

    def windows(self):
        found = []
        for w in self._windows():
            title = w.get("title") or ""
            for name in {title, *re.split(r"\s+[-\u2013\u2014|]\s+", title),
                         (w.get("app_id") or "").split(".")[-1]}:
                found.append((name, w["id"]))
        return qh_early.Names(found)

    def controls(self):
        """{words in the window in front: where they are}. The same words
        twice are nobody's name."""
        self.q.front_rect(self.ctx)  # raises when it is the chat itself
        f = self.q.finder(self.ctx)
        pieces, found = f.see(), []
        scale = f.whole[1]
        for p in pieces:
            name = p.text.strip()
            if p.conf >= 55 and 2 <= len(name) <= 48:
                found.append((name, (name, (p.x + p.w / 2) / scale,
                                     (p.y + p.h / 2) / scale)))
        return qh_early.Names(found)

    def eyes(self):
        if not isinstance(self.ctx.get("capture"), self.q.CaptureAdapter):
            return None

        def start():
            adapter = self.q.start_capture_helper()
            return adapter and adapter.cap
        screen = self.ctx["screen"]
        return qh_where.Eyes(start, (screen.width, screen.height))

    # -- what the AI gets with a sentence --

    def look(self):
        if self.ctx.get("current") is not None and \
                not self.ctx.get("stopped"):
            return ""  # a call is running: its answer shows what is there
        return self._wait(lambda: self.q.front_words(self.ctx), 3) or ""

    def under(self, x, y):
        """The words at this place of the screen, or right next to it."""
        f, best = self.q.finder(self.ctx), (40, None)
        scale = f.whole[1]
        for p in f.pieces:
            dx = max(p.x / scale - x, x - (p.x + p.w) / scale, 0)
            dy = max(p.y / scale - y, y - (p.y + p.h) / scale, 0)
            best = min(best, (dx + 2 * dy, p.text.strip()),
                       key=lambda b: b[0])
        return best[1]

    def in_picture(self, x, y):
        """In the pixels the AI counts in: those of its last picture."""
        m = self.ctx["map"]
        for _ in range(2):
            if m.rect is not None:
                rx, ry, rw, rh = m.rect
                if rx <= x < rx + rw and ry <= y < ry + rh:
                    return ((x - rx) * m.img_w / rw, (y - ry) * m.img_h / rh)
            m.refresh_default()
        return x, y

    # -- doing --

    def start(self, step, then):
        if step.kind == "stop":  # now, not when the running tool has ended
            self.stop()
            then(True, "stopped")
            return
        self.again()
        self.jobs.put(("job", lambda: then(*self._do(step))))

    def stop(self):
        """As the user's own stop: a running call ends and says why."""
        with self.ctx["cancel_lock"]:
            if not self.ctx.get("stopped"):
                self.ctx.update(stopped=True, stopped_at=time.monotonic(),
                                stopped_why="you said stop")
        self.q.cue_stopped(self.ctx)

    def again(self):
        """A new spoken request ends a stop, as Enter in the chat does."""
        with self.ctx["cancel_lock"]:
            if not self.ctx.get("cancelled"):
                self.ctx["stopped"] = False

    def _do(self, step):
        if step.kind == "open":
            before = self._windows()
            ok, text = self._call("open_app", command=step.value,
                                  look_after=False)
            if ok and "its window is" not in text:
                # it was open already, and did not come to the front
                mine = [w["id"] for w in before if self.q._app_has_window(
                    shlex.split(step.value), [w])]
                if len(mine) != 1:
                    return False, text
                return self._call("focus", id=mine[0], look_after=False)
            return ok, text
        if step.kind == "switch":
            return self._call("focus", id=step.value, look_after=False)
        name, x, y = step.value
        if step.kind == "point":
            x, y = self.in_picture(x, y)
            return self._call("move", x=x, y=y)
        return self._call("click", text=name, wait_ms=300, look_after=False)


# ---- inside the server of a running chat --------------------------------------

def attach(server, ctx, jobs, stdout_lock):
    """The server calls this when it starts. Nothing listens unless a talk
    key is set or this process was started by one."""
    if Session.current:
        Session.current.attach(server, ctx, jobs)
        return
    name = os.environ.get("QWEN_HANDS_TALK_KEY")
    if not name:
        return

    def send(text):
        server.send({"jsonrpc": "2.0",
                     "method": "notifications/claude/channel",
                     "params": {"content": text}}, stdout_lock)
    voice = Voice(Hands(server, ctx, jobs), send, lambda *a: ctx.get(
        "show_words", show_nothing)(*a))
    ctx["voice"], ctx["talk"] = voice, talk(voice, name)
    ctx["capabilities"] = {"experimental": {"claude/channel": {}}}
    ctx["instructions"] = (" A <channel source=\"qwen-hands\"> message is "
                           "what the user just said to you. " + SPOKEN)


def talk(voice, name):
    """What the watcher of the real keyboard calls for each key event:
    f(code, value) -> True when it was the talk key, which stops nothing."""
    from evdev import ecodes
    code = getattr(ecodes, name)

    def on_key(pressed, value):
        if pressed == code:
            if value != 2:  # 2: it is still down
                voice.key(value == 1)
            return True
        if value == 1 and pressed < 0x100:  # not a mouse button
            voice.other_key(pressed == ecodes.KEY_ESC)
        return False
    return on_key


# ---- by itself: started by the key, with a chat of its own --------------------

class Line:
    """stdin and stdout of a server whose client comes later: Claude Code
    starts qh_bridge.py, which connects to this socket."""

    def __init__(self):
        self.path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp",
                                 "qwen-hands-voice.%d" % os.getpid())
        self.socket, self.out = socket.socket(socket.AF_UNIX), None
        self.socket.bind(self.path)
        os.chmod(self.path, 0o600)
        self.socket.listen(1)

    def __iter__(self):
        client, _ = self.socket.accept()
        os.unlink(self.path)
        self.out = client.makefile("w", encoding="utf-8")
        with client, client.makefile(encoding="utf-8") as lines:
            yield from lines

    def write(self, text):
        if self.out:
            self.out.write(text)

    def flush(self):
        if self.out:
            self.out.flush()


class Later:
    """Hands that are still on their way: the key has started all of this,
    and the server needs a moment. What Voice must not wait for is kept."""

    def __init__(self):
        self.hands, self.ready = None, threading.Event()
        self.lock, self.kept = threading.Lock(), []

    def arrive(self, hands):
        with self.lock:
            self.hands = hands
            for job in self.kept:
                job(hands)
        self.ready.set()

    def _soon(self, job):
        with self.lock:
            if self.hands is None:
                self.kept.append(job)
                return
        job(self.hands)

    def start(self, step, then):
        self._soon(lambda hands: hands.start(step, then))

    def stop(self):
        self._soon(lambda hands: hands.stop())

    def eyes(self):
        """Its first look waits, in the thread of Follow."""
        later = self

        class Eyes:
            real = None

            def __call__(self):
                if self.real is None:
                    self.real = later.now().eyes() or (lambda: None)
                return self.real()

            def close(self):
                getattr(self.real, "close", int)()
        return Eyes()

    def now(self):
        if not self.ready.wait(15):
            raise RuntimeError("the hands did not start")
        return self.hands

    def __getattr__(self, name):  # the rest is asked in threads that may wait
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: getattr(self.now(), name)(*args)


class Session:
    """The key, the hands and a chat of its own, for as long as it is used."""
    current = None

    def __init__(self, key, show=show_in_terminal, model="opus", effort="low",
                 stay=STAY_S, cwd=None, more=(), program="claude"):
        import qh_chat
        Session.current = self
        self.key, self.show, self.stay = key, show, stay
        self.line, self.hands = Line(), Later()
        config = json.dumps({"mcpServers": {"qwen-hands": {
            "command": sys.executable, "alwaysLoad": True, "args": [
                "-S", os.path.join(HERE, "qh_bridge.py"), self.line.path]}}})
        self.chat = qh_chat.Chat(
            config, self._on_chat, model, effort, program=program,
            cwd=cwd or os.path.expanduser("~"),
            more=["--append-system-prompt", SPOKEN, *more])
        self.voice = Voice(self.hands, self.send, show)

    def attach(self, server, ctx, jobs):
        """The server runs."""
        ctx["voice"], ctx["talk"] = self.voice, talk(self.voice, self.key)
        if ctx.get("show_words"):
            self.voice.show = ctx["show_words"]
        self.hands.arrive(Hands(server, ctx, jobs))
        if not os.environ.get("QWEN_HANDS_SEAT"):
            threading.Thread(target=self._still_down, args=(ctx,),
                             daemon=True).start()

    def _still_down(self, ctx):
        """The key may have gone up before anybody watched it: a tap."""
        while not ctx.get("watching"):
            time.sleep(0.01)
        if not is_down(self.key):
            self.voice.tapped()

    def send(self, text):
        if not self.chat.alive():
            self.chat.start()
        # "no, the other one" ends what it is doing; "and make it louder"
        # reaches it after the running call
        if qh_early.corrects(text):
            self.chat.interrupt()
        self.chat.ask(text)

    def _on_chat(self, kind, data, when):
        self.voice.used = time.monotonic()
        if kind == "result":
            self.show("doing", (data.get("result") or "").strip()[:300])

    def wait(self):
        """Until nobody has said anything for a while; then all of it ends."""
        while time.monotonic() - self.voice.used < self.stay or \
                self.voice.state != "idle" or not self.chat.idle.is_set():
            time.sleep(0.2)
        self.close()

    def close(self):
        """Without its client the server ends too, and this process with it."""
        self.chat.close()
        if self.line.out is None:  # Claude never came
            try:
                os.unlink(self.line.path)
            except OSError:
                pass
            os._exit(1)


def is_down(key):
    """Is this key of a real keyboard held down now?"""
    import evdev
    code = getattr(evdev.ecodes, key)
    for path in evdev.list_devices():
        try:
            device = evdev.InputDevice(path)
            try:
                if code in device.active_keys():
                    return True
            finally:
                device.close()
        except OSError:
            continue
    return False


def alone():
    """False when another one is running: it has seen the key itself."""
    import fcntl
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp",
                        "qwen-hands-voice.lock")
    alone.file = open(path, "w")
    try:
        fcntl.flock(alone.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


MODEL = ("nemotron-labs-unified-asr-0.6b-Q4_K_M.gguf", 485229440,
         "60135c7fea8cfcce6df60da3edfc2de7cd372238b6dc32f8308d1e1b78eb3e21",
         "https://huggingface.co/handy-computer/nemotron-labs-unified-asr-0.6b"
         "-gguf/resolve/b4e9896606dea32ab54d35ad8751e54864fb1af2/")
NEEDS = ("numpy==2.5.5", "transcribe-cpp==0.6.0", "transcribe-cpp-native==0.6.0")


def setup():
    """The listener's own Python and its model, checked, into ears_place()."""
    import hashlib
    import urllib.request
    import venv
    python, model = ears_place()
    folder = os.path.dirname(model)
    os.makedirs(folder, exist_ok=True)
    if not os.path.exists(python):
        print("Python for the listener ...", flush=True)
        venv.create(os.path.dirname(os.path.dirname(python)), with_pip=True)
        subprocess.run([python, "-m", "pip", "install", "--quiet",
                        "--only-binary=:all:", *NEEDS], check=True)
    if not os.path.exists(model):
        name, size, digest, url = MODEL
        got, seen = hashlib.sha256(), 0
        with urllib.request.urlopen(url + name, timeout=60) as r, \
                open(model + ".part", "wb") as f:
            while data := r.read(1 << 20):
                f.write(data)
                got.update(data)
                seen += len(data)
                print("\rspeech model: %d of %d MB" % (
                    seen // 10 ** 6, size // 10 ** 6), end="", flush=True)
        print()
        if got.hexdigest() != digest:
            os.unlink(model + ".part")
            raise SystemExit("the model file is not the one expected; it was "
                             "deleted")
        os.replace(model + ".part", model)
    print("Ready:", folder)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--key", help="the key that started this, e.g. KEY_F13")
    p.add_argument("--setup", action="store_true")
    a = p.parse_args(argv)
    if a.setup:
        return setup()
    if not a.key:
        p.error("--key is missing (or --setup)")
    if not alone():
        return None
    session = Session(a.key)
    session.voice.begin()  # the key is down now: listen first
    session.chat.start()
    sys.stdin = sys.stdout = session.line
    import qwen_hands
    threading.Thread(target=session.wait, daemon=True).start()
    return qwen_hands.main([])


if __name__ == "__main__":
    import qh_voice  # the server imports it too: there must be only one
    sys.exit(qh_voice.main())
