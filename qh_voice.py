"""Hold a key, speak, and the hands start.

Listening happens only while the talk key is down, or between two short
presses. The sound goes to a process of its own (qh_ears.py) that starts with
the key and ends with the sentence; it stays on this PC. What is certain and
harmless may start before the sentence is over (qh_early.py), "this" and
"there" get the places where the pointer was (qh_this.py), and the rest goes
to the AI as text.

qh_speak.py starts it, with a chat of its own.
"""

import contextlib
import json
import os
import queue
import re
import selectors
import shlex
import subprocess
import sys
import threading
import time

import qh_early
import qh_this
import qh_where

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = dict(os.environ)  # the user's desktop; the hands may work elsewhere
HOLD_S = 0.35    # a shorter press starts listening, the next one ends it
SILENT_S = 10.0  # ...or so long without a new word
NAMES_S = 1.5    # a short sentence waits so long for the names of things
THREADS = int(os.environ.get("QWEN_HANDS_EARS_THREADS", "3"))
SPOKEN = ("The user says things aloud; you get what speech recognition "
          "heard. A word that makes no sense is a hearing mistake: take the "
          "thing on the screen that sounds like it. Do it at once.")


# Cohere Transcribe 2 nano (Apache-2.0), as a file for transcribe.cpp (MIT)
MODEL = "cohere-transcribe-2.0-nano-Q4_K_M.gguf"


def ears_place():
    """(python, model file) of the listener. QWEN_HANDS_EARS: its folder."""
    folder = os.environ.get("QWEN_HANDS_EARS") or os.path.join(
        os.path.expanduser("~"), ".local", "share", "qwen-hands", "ears")
    python = os.environ.get("QWEN_HANDS_EARS_PYTHON") or os.path.join(
        folder, "venv", "bin", "python")
    model = os.environ.get("QWEN_HANDS_EARS_MODEL") or os.path.join(
        folder, MODEL)
    return python, model


class Ears:
    """One listening. on(event) gets the lines of qh_ears.py as dicts, in a
    thread of its own; the last one is "final", "error" or "ended"."""

    def __init__(self, on, file=None, more=()):
        python, model = ears_place()
        for path in (python, model):
            if not os.path.exists(path):
                raise OSError("%s is missing: run python3 %s --setup" % (
                    path, os.path.join(HERE, "qh_speak.py")))
        self.p = subprocess.Popen(
            [python, os.path.join(HERE, "qh_ears.py"), model, "--threads",
             str(THREADS), *(["--file", file] if file else []), *more],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1, env=ENV)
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

    def stop(self):
        self._tell("stop")

    def cancel(self):
        self._tell("cancel")


# ---- showing words ----------------------------------------------------------

def show_nothing(state, text="", sure=0):
    """What Voice calls whenever there is something to show. qh_words puts it
    into the bubble: ctx["show_words"] = function. It must return at once.
    state "listening": the microphone is open; text is what was heard so far,
                       of which the first `sure` letters will stay
          "heard":     the key is up, the microphone closed; the final text
          "doing":     what is being done for it without the AI
          "done":      that is finished (sure is 1 then); or the AI's last
                       word on it
          "off":       nothing to show; text says why, or is empty"""


def show_in_terminal(state, text="", sure=0, out=sys.stderr):
    """A plain stand-in for the bubble: one line that is written over."""
    if state == "listening":
        line = "\r\033[K( ) %s\033[2m%s\033[0m" % (text[:sure], text[sure:])
    else:
        line = "\r\033[K%s %s\n" % ({"heard": " > ", "doing": "...",
                                      "done": " = "}.get(state, " . "), text)
    out.write(line)
    out.flush()


# ---- the talk key and one sentence ------------------------------------------

class Sentence:
    """What is said during one press of the key, and what was done for it."""

    def __init__(self):
        self.ears = self.follow = None
        self.steps = qh_early.Listener({})
        self.named = threading.Event()  # all that has a name here is known
        self.text, self.changed = "", 0.0  # the last new word was heard then
        self.trail = []     # (when, x, y) of the pointer meanwhile
        self.notes = []     # the steps done without the AI
        self.over = False   # its text is final, or it was called off


class Note:
    """One step: ok is None while it runs, then what the hands said."""

    def __init__(self, step):
        self.step, self.ok, self.text, self.failed = step, None, "", None


class Voice:
    """From the talk key to the hands and the AI.

    hands: names() yields ("program", Names), then "window", "control"
           eyes() -> a function that finds the user's pointer, or None
           start(step, then) does a step; then(ok, text) reports it
           stop() ends what the hands are doing, at once
           over(): the AI has ended its turn
           at_work() -> True while a call of the AI runs
           asked() -> True while a question of the AI waits on the screen
           answer(text) -> True when the sentence was the answer to one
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
        self.code = None           # of the key, for the server's own watcher
        self.used = clock()        # when it was needed last
        self.late = None           # what came to an end while they speak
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
                self.tell("off", "%s: %s" % (type(e).__name__, e))
            finally:
                jobs.task_done()

    def _soon(self, job, *args):
        self._jobs.put((job, args))

    def tell(self, state, *more):
        """To the bubble. While the microphone is open it says only that."""
        if state == "listening" or self.state == "idle":
            with contextlib.suppress(Exception):  # it works without one, too
                self.show(state, *more)
        elif state == "done":
            self.late = more

    def _nothing(self):
        """They have said nothing after all: then the AI's last word counts."""
        late, self.late = self.late, None
        self.tell(*(("off",) if late is None else ("done", *late)))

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
            else:
                self.state = "open"
                self._silent(self.now)

    def _silent(self, s):
        """Without the key held down the microphone goes off with the next
        press, or when there was no new word for a while."""
        if s is not self.now or self.state != "open":
            return
        left = s.changed + SILENT_S - self.clock()
        if left > 0:
            timer = threading.Timer(left, self._soon, (self._silent, s))
            timer.daemon = True
            timer.start()
        elif s.text:
            self._end()
        else:  # it was an accident
            self._call_off()

    def tapped(self):
        """It had gone up again before anybody could see it."""
        self.down = False
        self._soon(lambda: self._key(False, self.pressed))

    def call_off(self, held=False):
        """Forget what is being said. held: only while the key is down."""
        if self.down or self.state != "idle":
            self._soon(self._call_off, held)

    def moved(self):
        """The user moved the mouse. True when they only point at something:
        they are speaking, and the AI is not using the mouse right now."""
        now = self.now
        if now and now.follow:
            now.follow.moved()
        return bool(now) and not self.hands.at_work()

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
            self.tell("off", str(e))
            return
        s.changed = self.clock()
        self.now, self.state = s, "held"
        self.tell("listening")
        eyes = self.hands.eyes()
        if eyes:
            s.follow = qh_where.Follow(
                eyes, lambda *at: s.trail.append(at), self.clock)
        threading.Thread(target=self._names, args=(s,), daemon=True).start()

    def _names(self, s):
        """Meanwhile: what can be opened and clicked here."""
        try:
            for kind, names in self.hands.names():
                # a new one: somebody may be reading the old one
                s.steps.names = {**s.steps.names, kind: names}
        finally:
            s.named.set()

    def _close(self):
        """The microphone goes off, and nobody looks where the pointer is."""
        s, self.now, self.state = self.now, None, "idle"
        if s.follow:
            s.follow.close()
        return s

    def _end(self):
        self._close().ears.stop()

    def _call_off(self, held=False):
        if self.state != "held" and (held or self.state != "open"):
            return
        s = self._close()
        s.over = True
        s.ears.cancel()
        self._nothing()

    def _heard(self, s, event):
        kind = event.get("is")
        if s.over:
            return
        if kind == "text" and s is self.now:
            self.tell("listening", event["text"], event["sure"])
            if event["text"] != s.text:
                s.text, s.changed = event["text"], self.clock()
            step = None if self.hands.asked() else s.steps.feed(event["text"])
            if step:
                self._start(s, step)
        elif kind in ("final", "error", "ended"):
            s.over = True
            if s is self.now:  # a file is over, or the listener broke
                self._close()
            if kind == "final" and not s.named.is_set() and \
                    qh_early.asks_for_a_name(event["text"]):
                self._asks.put((self._named, (s, event)))
            elif kind == "final":
                self._said(s, event)
            else:
                self.tell("off", event.get("text", "the listener ended"))

    def _named(self, s, event):
        """It was said faster than the names of things were found."""
        s.named.wait(NAMES_S)
        self._soon(self._said, s, event)

    # -- doing it --

    def _start(self, s, step, failed=None):
        note = Note(step)
        note.failed = failed
        s.notes.append(note)
        self.tell("doing", "%s %s" % (step.kind, step.name))
        self.hands.start(step, lambda ok, text: self._soon(
            self._done, s, note, ok, text))

    def _done(self, s, note, ok, text):
        note.ok, note.text = ok, text
        if not ok and note.failed:
            note.failed()
        elif ok and s.over and s.steps.complete and note is s.notes[-1]:
            self._finished(note)

    def _finished(self, note):
        self.tell("done", "%s %s" % (note.step.kind, note.step.name), 1)

    def _said(self, s, event):
        text = event["text"].strip()
        self.used = self.clock()
        if not text:
            self._nothing()
            return
        self.late = None
        self.tell("heard", text, len(text))
        if self.hands.answer(text):
            return

        def ask():
            self._asks.put((self._ask, (s, text, event)))
        step = s.steps.feed(text, over=True)
        if step:  # it needs no AI, unless the hands cannot do it
            self._start(s, step, ask)
        elif s.steps.complete:  # done before the sentence was over
            s.notes[-1].failed = ask
            if s.notes[-1].ok is False:
                ask()
            elif s.notes[-1].ok:
                self._finished(s.notes[-1])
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
        # this id says that it is not a call of the AI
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
        yield "program", self.all_programs()
        yield "window", self.windows()
        if not self.at_work():  # else the window is changing right now
            yield "control", self._wait(self.controls, 3)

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
        if watch is None:  # only niri tells by itself what is there
            try:
                return self.q.desktop().windows()
            except (OSError, RuntimeError, ValueError, KeyError,
                    subprocess.TimeoutExpired):
                return []
        if not watch.snapshot()[0]:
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
        """The words in the window in front. The same words twice are
        nobody's name."""
        self.q.front_rect(self.ctx)  # raises when it is the chat itself
        return qh_early.Names([
            (p.text.strip(), (p.text.strip(), p.x, p.y))
            for p in self.q.finder(self.ctx).see()
            if p.conf >= 55 and 2 <= len(p.text.strip()) <= 48])

    def eyes(self):
        if os.environ.get("QWEN_HANDS_SEAT"):
            return None  # the user's pointer is not on this desktop
        start = self.q.desktop().eyes
        if not start:
            if not isinstance(self.ctx.get("capture"), self.q.CaptureAdapter):
                return None

            def start():
                adapter = self.q.start_capture_helper()
                return adapter and adapter.cap
        screen = self.ctx["screen"]
        screen.ensure()  # at the first press nobody has asked for its size yet
        return qh_where.Eyes(start, (screen.width, screen.height))

    # -- what the AI gets with a sentence --

    def look(self):
        if self.at_work() and not self.ctx.get("stopped"):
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
        def run():
            try:
                done = self._do(step)
            except Exception as e:
                self.q.log("voice: %r" % e)
                done = False, str(e)
            then(*done)
        self.again()
        self.jobs.put(("job", run))

    def at_work(self):
        return self.ctx.get("current") is not None

    def over(self):
        self.q.turn_over("stop")

    def asked(self):
        return bool(self.ctx.get("talk")) and self.ctx["talk"].asked()

    def answer(self, text):
        return bool(self.ctx.get("talk")) and self.ctx["talk"].said(text)

    def stop(self):
        """As the user's own stop: a running call ends and says why."""
        with self.ctx["cancel_lock"]:
            if not self.ctx.get("stopped"):
                self.ctx.update(stopped=True, stopped_at=time.monotonic(),
                                stopped_why="you said stop")
        self.q.cue_stopped(self.ctx)

    def again(self):
        """A new spoken request ends a pause in which the hands wait for the
        user (qh_pause), and a stop, as Enter in the chat does. But first the
        plan that was stopped has to end: it would go on, too."""
        if self.ctx.get("pauser"):
            self.ctx["pauser"].go()
        self.jobs.put(("job", self._again))

    def _again(self):
        link = self.ctx.get("_link")  # to the window of a hidden desktop
        if link and not link.free.is_set():
            return  # the user has the mouse in there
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
        return self._call("click", text=step.value[0], wait_ms=300,
                          look_after=False)


# ---- the key -----------------------------------------------------------------

SHORTCUTS = ("CTRL", "ALT", "SHIFT", "META")


def watch(voice, name, again_s=2.0):
    """Reads the talk key, from the moment on when it was pressed, and what
    calls a sentence off. The server's own watcher, which looks for the user's
    stop, starts later, and not at all for the hidden desktop. A key may also
    be a button of the mouse (BTN_SIDE)."""
    import evdev
    ec, seen, first = evdev.ecodes, set(), True
    code, keys = getattr(ec, name), selectors.DefaultSelector()

    def on_key(pressed, value):
        if pressed == code:
            if value != 2:  # 2: it is still down
                voice.key(value == 1)
        elif value == 1 and pressed == ec.KEY_ESC:
            voice.call_off()
        elif value == 1 and pressed < 0x100 and name.endswith(SHORTCUTS):
            voice.call_off(held=True)  # Ctrl+C is not speech
    while True:
        there, down = set(evdev.list_devices()), False
        seen &= there  # the next one may get the place of one that is gone
        for path in there - seen:
            try:
                d = evdev.InputDevice(path)
                has = d.capabilities().get(ec.EV_KEY, ())
                # not the AI's own; not a mouse or whatever has neither key
                if d.name == "qwen-hands" or not {code, ec.KEY_ESC} & {*has}:
                    d.close()
                else:
                    down = down or code in d.active_keys()
                    keys.register(d, selectors.EVENT_READ)
                seen.add(path)
            except OSError:  # not ready yet
                pass
        if first and voice.down and not down:
            voice.tapped()
        first = False
        for key, _ in keys.select(again_s):  # then: is there a new one?
            try:
                for e in key.fileobj.read():
                    if e.type == ec.EV_KEY:
                        on_key(e.code, e.value)
            except BlockingIOError:
                pass  # nothing there after all
            except OSError:  # unplugged: the key cannot come up any more
                keys.unregister(key.fileobj)
                key.fileobj.close()
                if voice.down:
                    voice.key(False)
