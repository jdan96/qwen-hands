"""What the user and the AI say to each other on the screen, in the bubble:

  ask()       a question of the AI: a click, a key or a sentence answers it
  say=        a remark while it works, at no extra turn of the model
  the answer  its last words: short ones in the banner for a moment, longer
              ones in a card until the user closes it, with a line to reply
  Ctrl twice  the user tells it something: the hands wait, and it reads that
              with the result of the call it is in or makes next

The bubble never takes the keyboard by itself: that would close a menu that
is open. A click into it or Ctrl twice gives it the keyboard; sending, Esc or
a click elsewhere gives it back.

Where no banner can be shown there is no Talk in ctx: then ask() says so, and
the rest does nothing.
"""

import functools
import json
import math
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
import wave
import zlib

import qh_pause

# so that what bubble.qml says arrives here, whatever the user's settings are
QT_SAYS = {"QT_FORCE_STDERR_LOGGING": "1", "QT_MESSAGE_PATTERN": "%{message}",
           "QT_LOGGING_RULES": "qml.warning=true"}
CHOICES = 8            # more would not fit
SHORT = 105            # characters that the banner holds, in two lines
READ_S = 1.6, 0.05     # to read a text: at first, and for each character
FOR_US_S = 0.12        # a click comes from the mouse and from the bubble
WAKE_S = 1.5           # so long qh_reply.py looks for the server


# --------------------------------------------------------------------------
# what the server calls
# --------------------------------------------------------------------------

def begin(ctx, q, pauser):
    ctx["talk"] = Talk(ctx, q, pauser)


def say(ctx, text):
    """A remark: it stands in the banner for as long as it takes to read."""
    talk = ctx.get("talk")
    if talk and isinstance(text, str) and text.strip():
        talk.count += 1
        talk.popup._change(say={"n": talk.count, "text": plain(text)[:160]})


def answer(ctx, text):
    """The AI's last words of a task in which the hands did something."""
    if ctx.get("talk") and plain(text):
        ctx["talk"].answer(plain(text))


def acts(ctx):
    """The hands begin to do something: an older answer goes."""
    if ctx.get("talk"):
        ctx["talk"].acts()


def stay(ctx, seconds):
    """How long the banner stays after the last step; None: until the user
    closes the card."""
    talk = ctx.get("talk")
    return talk.stay(seconds) if talk else seconds


def told(ctx, result):
    """The result, with what the user has written meanwhile."""
    words = ctx["talk"].read() if ctx.get("talk") else ""
    if words:
        ctx.pop("_task_done", None)  # they want something more
        result.setdefault("content", []).append({"type": "text",
                                                 "text": words})
    return result


def tool_ask(args, ctx):
    q = ctx["talk"].q if ctx.get("talk") else None
    if q is None or q._popup.missing or q._popup.proc is None:
        return _error("no question can be shown on this desktop, so nothing "
                      "was asked: ask in the chat.")
    try:
        question = plain(args.get("question"))[:600]
        choices = args.get("choices") or []
        wait = args.get("wait_s") or 0
        if not question:
            raise ValueError("question must be a text")
        if not isinstance(choices, list) or len(choices) > CHOICES or \
                not all(isinstance(c, str) and c.strip() for c in choices):
            raise ValueError("choices must be a list of up to %d short texts"
                             % CHOICES)
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or \
                wait < 0 or wait and not choices:
            raise ValueError("wait_s must be a number of seconds, and needs "
                             "choices: the first is taken then")
    except ValueError as e:
        return _error("%s; nothing was asked." % e)
    return ctx["talk"].ask(question, [plain(c)[:160] for c in choices], wait)


def arrived(ctx, msg):
    """In the thread that reads the AI app's messages. True when this one has
    its answer already: these events come while a call still waits, and the
    app holds everything until they are answered."""
    params = msg.get("params") if isinstance(msg, dict) else None
    if not isinstance(params, dict) or msg.get("method") != "tools/call":
        return False
    args = params.get("arguments")
    event = args.get("event") if params.get("name") == "hook" and \
        isinstance(args, dict) else None
    if event not in ("stop", "interrupt"):
        if ctx.get("pauser"):
            ctx["pauser"].another()
        return False
    out = {}
    if ctx.get("talk"):
        try:
            out = ctx["talk"].over(event, args) or {}
        except Exception as e:  # never in the way of the chat
            ctx["talk"].q.log("hook: %r" % e)
    ctx["send"]({"jsonrpc": "2.0", "id": msg.get("id"), "result": {
        "content": [{"type": "text", "text": json.dumps(out)}]}})
    return True


def requested(ctx):
    """The user has written in the chat: what stood on the screen is old."""
    if ctx.get("talk"):
        ctx["talk"].requested()


def _error(text):
    return {"isError": True, "content": [{"type": "text", "text": text}]}


# --------------------------------------------------------------------------
# the conversation
# --------------------------------------------------------------------------

def locked(method):
    @functools.wraps(method)
    def run(self, *args):
        with self.come:
            return method(self, *args)
    return run


class Talk:
    def __init__(self, ctx, q, pauser):
        self.ctx, self.q, self.pauser, self.popup = ctx, q, pauser, q._popup
        self.come = pauser.come   # one lock for both
        self.card = None          # what stands there: {id, kind, text, ...}
        self.count = self.keys = 0
        self.typing = False       # the card has the keyboard
        self.asking = False       # a call waits for the answer...
        self.got = None           # ...which is this: (chosen, words)
        self.unread = []          # what the user wrote, for the AI
        self.acted = False        # the hands, since the user's last request
        self.last_words = None    # the AI's, when they are short
        self.way = None           # into a chat whose turn is over
        self.hidden = False       # while another AI has the mouse
        pauser.talk, pauser.twice = self, self.twice
        self.popup.heard = self.heard

    # -- the card -------------------------------------------------------------

    @locked
    def stopped(self):
        """Esc twice: nothing waits for the user any more."""
        self._close()

    def _show(self, kind, text, **more):
        self.count += 1
        self.card = dict(more, id=self.count, kind=kind, text=text)
        self.popup._change(card=self.card)

    def _close(self):
        """The card goes, and the keyboard is the window's again."""
        if self.card:
            self.card = None
            self.popup.tall = 0
            self.popup._change(card=None)
        self.typing = False

    def _keyboard(self, wanted):
        self.keys = (abs(self.keys) + 1) * (1 if wanted else -1)
        self.popup._change(keys=self.keys)

    def holds(self):
        """The hands wait for what the user is writing."""
        return bool(self.card) and self.card["kind"] == "tell"

    @locked
    def heard(self, what):
        """The user did something in the bubble (bubble.qml says what)."""
        if "tall" in what:
            if self.card:
                self.popup.tall = what["tall"]
        elif "typing" in what:
            self.typing = bool(what["typing"]) and bool(self.card)
        elif what.get("pressed"):
            self.pauser.on_bubble()
        elif what.get("go"):
            self.pauser.on_bubble()
            self.pauser.go()
        elif self.card and what.get("card") == self.card["id"]:
            getattr(self, "_" + self.card["kind"])(what)
            self.come.notify_all()

    def _ask(self, what):
        pick = what.get("pick")
        choices = self.card.get("choices") or [""]
        if what.get("late"):
            got = 0, "The user did not answer in time, so it is your first " \
                "choice: “%s”." % choices[0]
        elif isinstance(pick, int) and 0 <= pick < len(choices):
            got = pick, "The user chose: “%s”." % choices[pick]
        elif what.get("text"):
            got = None, "The user answered in their own words: “%s”." % \
                what["text"]
        else:
            return
        if self.asking:
            self.got = got
        else:  # that call had to come back before the answer did
            self._write("To your question “%s”: %s" % (self.card["text"],
                                                       got[1]))
        self._close()
        self.pauser.go()

    def _tell(self, what):
        if what.get("text"):
            self._write("The user wrote to you on the screen: “%s”." %
                        what["text"])
        self._close()
        if not what.get("text"):
            self.pauser.go()  # as planned

    def _answer(self, what):
        if what.get("text"):
            self._write("The user replied on the screen: “%s”." % what["text"])
        self._shut_way()
        self._close()
        self.popup.show(False)

    def _write(self, words):
        """To the AI: at once when its turn is over and there is a way, else
        with its next result."""
        way, self.way = self.way, None
        if not (way and way.send(words)):
            self.unread.append(words)

    @locked
    def read(self):
        words, self.unread = " ".join(self.unread), []
        return words

    # -- keys and clicks, from the watcher ------------------------------------

    @locked
    def twice(self):
        """Ctrl was tapped twice."""
        if self.card:
            self._keyboard(True)
        elif self.pauser.paused and self.pauser.state()[0] == "offer":
            self.pauser.go()
        elif self.pauser.paused and self.popup.proc is not None:
            self._show("tell", "Paused, the mouse is yours")
            self._keyboard(True)

    def elsewhere(self):
        """A click or a shortcut while the card has the keyboard: when it was
        not for the card, the keyboard goes where the user is now."""
        def look():
            with self.come:
                if self.typing and self.pauser.clock() - \
                        self.pauser.bubbled > 2 * FOR_US_S:
                    self._keyboard(False)
        timer = threading.Timer(FOR_US_S, look)
        timer.daemon = True
        timer.start()

    # -- a question -------------------------------------------------------------

    def ask(self, question, choices, wait):
        q, ctx, pauser = self.q, self.ctx, self.pauser
        with self.come:
            card = self.card or {}
            if self.unread:  # they said something before they saw this one
                return self._not_yet(self.read(), "asked")
            if (card.get("kind"), card.get("text"), card.get("choices")) != (
                    "ask", question, choices):
                self._show("ask", question, choices=choices, wait=wait)
                chime(q.private_tmp())
            self.asking, self.got = True, None
            start = tell = pauser.clock()
            end = max(ctx.get("_call_at", start) + pauser.patience(),
                      start + qh_pause.LEAST_WAIT_S)
            pauser.waits(1)
            try:
                while self.got is None:
                    now = pauser.clock()
                    if ctx.get("stopped"):
                        self._close()
                        return q.err_result(q.STOP_MESSAGE)
                    if pauser.wrote:
                        pauser.wrote = False
                        self._close()
                        return self._not_yet(qh_pause.IN_THE_CHAT, "asked")
                    if self.popup.proc is None or \
                            self.popup.proc.poll() is not None:
                        self._close()
                        return _error("the question cannot be shown any more:"
                                      " ask in the chat.")
                    if pauser.more or now >= end:
                        return self._not_yet(
                            "NO ANSWER YET. The question stays on the screen, "
                            "and the answer comes with the result of your next"
                            " call. The same ask() again goes on waiting; or "
                            "end your turn and say what you are waiting for.",
                            "asked")
                    if now > tell:
                        tell = now + 10
                        qh_pause.progress(ctx, "waiting for the user's answer")
                    self.come.wait(0.05)
                pick, words = self.got
            finally:
                self.asking, self.got = False, None
                pauser.waits(-1, start)
        if pick == 0:
            return {"content": [{"type": "text", "text": words}]}
        return self._not_yet(words, "answered", error=False)

    def _not_yet(self, words, kind, error=True):
        """In a plan the rest is not done then."""
        self.ctx["_waits"] = kind
        return {"isError": error, "content": [{"type": "text",
                                               "text": words}]}

    # -- the AI's last words ----------------------------------------------------

    @locked
    def acts(self):
        self.acted, self.last_words = True, None
        if self.card and self.card["kind"] == "answer":
            self._close()
        self.hidden = False
        self.popup._change(alone=False, hide=False)
        self._shut_way()

    @locked
    def requested(self):
        self.acted = False
        self._shut_way()
        if self.card:
            answered = self.card["kind"] == "answer"
            self._close()
            if answered:
                self.popup.show(False)

    def _shut_way(self):
        if self.way:
            self.way.close()
            self.way = None

    @locked
    def answer(self, text):
        if self.popup.missing or self.q.desktop().name == "macos":
            return
        if self.popup.proc is None or self.popup.leaving:
            self.popup.show(True)  # the AI has written for a while
            self.popup.mode = "done"
        if len(text) <= SHORT and "\n" not in text:
            self.last_words = text
            self.count += 1
            self.popup._change(say={"n": self.count, "text": text,
                                    "keep": True})
        else:
            self._show("answer", text, note=self._sum(), reply=False)
            threading.Thread(target=self._give_way, args=(self.count,),
                             daemon=True).start()
        self.q._cue["over"] = True
        if self.q._cue["state"] != "busy":
            self.popup.show(False, self.stay(self.q.DONE_POPUP_S))

    def _sum(self):
        n, since = self.popup.steps, self.popup.since
        return "" if not n or since is None else "%d step%s in %s" % (
            n, "s"[:n > 1], qh_pause.span(self.q._cue["last"] - since))

    def stay(self, seconds):
        if self.card and self.card["kind"] == "answer":
            return None
        words, self.last_words = self.last_words, None
        return max(seconds, read_s(words)) if words else seconds

    def _give_way(self, number):
        """Two AIs may work by turns: while the other one acts, this card is
        not in its way (it would read it, or click on it)."""
        while self.card and self.card["id"] == number:
            time.sleep(0.4)
            other = another_acts(self.q._turn)
            with self.come:
                if self.card and self.card["id"] == number and \
                        other != self.hidden:
                    self.hidden = other
                    self.popup._change(hide=other)

    @locked
    def over(self, event, args):
        """The AI's turn is over, says its app. What the user wrote and it
        has not read makes it go on."""
        if self.unread and event == "stop":
            return {"decision": "block", "reason": self.read()}
        acted, self.acted = self.acted, False
        self.q._cue["over"] = True
        if self.card and self.card["kind"] == "ask" and event == "interrupt":
            self._close()
        if event == "interrupt" or not acted:
            return None
        text = plain(args.get("text"))
        if text and not self.last_words and not (
                self.card and self.card["kind"] == "answer"):
            self.answer(text)
        if args.get("session") and self.card:
            self._shut_way()
            self.way = Way(way_to(self.q.private_tmp(), args["session"]),
                           self._can_reply)
        return None

    @locked
    def _can_reply(self):
        """qh_reply.py waits now: a reply can reach the chat."""
        if self.card and self.card["kind"] == "answer":
            self.card = dict(self.card, reply=True)
            self.popup._change(card=self.card)


# --------------------------------------------------------------------------
# a reply after the end: see qh_reply.py
# --------------------------------------------------------------------------

def way_to(folder, session):
    return os.path.join(folder, "qwen-hands-reply-%08x" % zlib.crc32(
        str(session).encode()))


class Way:
    """qh_reply.py connects here and waits. What it is sent wakes the AI."""

    def __init__(self, path, ready):
        self.path, self.peer = path, None
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.door.bind(path)
        os.chmod(path, 0o600)
        self.door.listen(1)
        threading.Thread(target=self._wait, args=(ready,),
                         daemon=True).start()

    def _wait(self, ready):
        try:
            self.peer = self.door.accept()[0]
        except OSError:
            return  # closed: no one came
        ready()

    def send(self, words):
        ok = False
        if self.peer:
            try:
                self.peer.sendall(words.encode())
                ok = True
            except OSError:
                pass
        self.close()
        return ok

    def close(self):
        for s in (self.peer, self.door):
            try:
                if s:
                    s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            if s:
                s.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


# --------------------------------------------------------------------------
# small things
# --------------------------------------------------------------------------

def listen(proc, heard, log):
    """Reads what bubble.qml says until it ends."""
    with proc.stderr as lines:
        for line in lines:
            if line.startswith(b"qh "):
                try:
                    heard(json.loads(line[3:]))
                except Exception as e:
                    log("bubble: %r" % e)


def leave_card(popup, folder):
    """The server ends, and the answer stays readable. Called with the lock."""
    popup.view["card"] = dict(popup.view.get("card") or {}, reply=False)
    popup._write()
    with open(os.path.join(folder, "qwen-hands-card"), "w") as f:
        f.write("%d" % popup.proc.pid)


def clear_old(folder):
    """The card of a server that has ended makes room."""
    path = os.path.join(folder, "qwen-hands-card")
    try:
        with open(path) as f:
            pid = int(f.read())
        os.unlink(path)
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            if b"bubble.qml" in f.read():
                os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass


def plain(text):
    """A text without the marks that a chat turns into bold and headings."""
    if not isinstance(text, str):
        return ""
    text = "".join(c for c in text if c == "\n" or c.isprintable())
    text = re.sub(r"(?m)^\s*```.*\n?", "", text)
    text = re.sub(r"\[([^\]\n]+)\]\([^)\s]+\)", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^(\s*)[-*]\s+", r"\1• ", text)
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:6000]


def read_s(text):
    return min(12.0, READ_S[0] + READ_S[1] * len(text))


def another_acts(turn):
    """Does another server have the mouse now? Only looks, because a lock
    taken here, however short, would turn that one away."""
    try:
        inode = os.stat(turn.file.name).st_ino
        with open("/proc/locks") as f:
            rows = [line.split() for line in f]
    except (OSError, AttributeError, ValueError):
        return False
    return any(r[1] == "FLOCK" and r[3] == "WRITE" and
               r[5].endswith(":%d" % inode) and int(r[4]) != os.getpid()
               for r in rows if len(r) > 5 and r[4].lstrip("-").isdigit())


def chime(folder):
    """Two soft notes: there is a question. QWEN_HANDS_SOUND=0 is silent."""
    player = next((p for p in ("pw-play", "paplay", "aplay")
                   if shutil.which(p)), None)
    if player is None or os.environ.get("QWEN_HANDS_SOUND") == "0":
        return
    path = os.path.join(folder, "qwen-hands-ask.wav")
    try:
        if not os.path.exists(path):
            write_chime(path)
        p = subprocess.Popen([player, path], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError:
        pass


def write_chime(path, rate=48000):
    notes = ((0.0, 659.26), (0.13, 987.77))  # E5, B5
    samples = []
    for i in range(int(0.75 * rate)):
        t, v = i / rate, 0.0
        for start, tone in notes:
            s = t - start
            if s > 0:
                v += min(1.0, s / 0.006) * math.exp(-7.5 * s) * (
                    math.sin(2 * math.pi * tone * s) +
                    0.25 * math.sin(4 * math.pi * tone * s))
        samples.append(int(max(-1.0, min(1.0, 0.13 * v)) * 32767))
    with wave.open(path + ".new", "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(struct.pack("<%dh" % len(samples), *samples))
    os.replace(path + ".new", path)
