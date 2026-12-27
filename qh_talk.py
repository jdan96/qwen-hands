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
GONE_S = 0.4           # longest wait for a card to leave the screen
WAKE_S = 1.5           # so long qh_reply.py looks for the server
REPLY_S = 6.0          # a short answer stays so long when they can reply
NOT_READ = "Noted. The AI reads it with your next message in the chat."
# for the AI, at the end of what it is told about the hands
TALKS = " What only the user can decide you ask with ask(), on their screen. "\
    "When they take the mouse, the hands wait and go on by themselves; Esc "\
    "twice stops you."
STOPS = " The user stops you by moving the mouse or pressing Esc twice."


# --------------------------------------------------------------------------
# what the server calls
# --------------------------------------------------------------------------

def begin(ctx, q, pauser):
    ctx["talk"] = Talk(ctx, q, pauser)


def silent(tools):
    """The tools for a desktop where nothing can be said on the screen."""
    tools = [json.loads(json.dumps(t).replace(
        "focus, open_app or ask", "focus or open_app"))
        for t in tools if t["name"] != "ask"]
    for tool in tools:
        tool["inputSchema"].get("properties", {}).pop("say", None)
    return tools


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


def acts(ctx, name):
    """The hands begin to do something: what stood on the screen goes. They
    could click on it."""
    if ctx.get("talk"):
        ctx["talk"].acts(name)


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


def arrived(ctx, msg, over=lambda event: None):
    """In the thread that reads the AI app's messages. True when this one has
    its answer already: these events come while a call still waits, and the
    app holds everything until they are answered. over(event): what the end of
    a turn means where nothing can be said on the screen."""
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
    else:
        over(event)
    ctx["send"]({"jsonrpc": "2.0", "id": msg.get("id"), "result": {
        "content": [{"type": "text", "text": json.dumps(out)}]}})
    return True


def ended(ctx, session):
    """finish= was proven, and that ends the turn."""
    if ctx.get("talk"):
        with ctx["talk"].come:
            ctx["talk"].acted = False
            ctx["talk"].open_way(session)


def requested(ctx, prompt):
    """The user has written in the chat: what stood on the screen is old.
    (Claude Code calls it a request too when a call in the background ends.)"""
    if ctx.get("talk") and not str(prompt or "").lstrip().startswith(
            "<task-notification"):
        ctx["talk"].requested()


def cancelled(ctx, number):
    """The AI app does not want the answer to this call any more."""
    talk = ctx.get("talk")
    if talk and number is not None and talk.asking == number:
        with talk.come:
            talk.asking = None
            talk._close()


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
        self.asking = None        # the number of the call that waits for...
        self.got = None           # ...the answer: (chosen, words)
        self.closing = None       # a card is on its way out, since
        self.late = False         # it goes when they have written their line
        self.unread = []          # what the user wrote, for the AI
        self.acted = False        # the hands, since the user's last request
        self.last_words = None    # the AI's, when they are short: they stand
                                  # in the banner
        self.way = None           # into a chat whose turn is over
        self.hidden = False       # while another AI has the mouse
        self.speaking = False     # the user, to the voice (qh_words)
        self.top, self.writer = (os.path.join(q.private_tmp(), name) for name
                                 in ("qwen-hands-top", "qwen-hands-writer"))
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
        hold(self.top, True)
        if kind != "tell":
            threading.Thread(target=self._give_way, args=(self.count,),
                             daemon=True).start()

    def _close(self):
        """The card goes, and the keyboard is the window's again."""
        if self.card:
            self.card, self.closing = None, self.pauser.clock()
            self.popup._change(card=None)
            hold(self.top, False)
        self.late = False
        self._types(False)

    def _types(self, wanted):
        """The card has the keyboard, or no longer."""
        if self.typing != wanted:
            self.typing = wanted
            hold(self.writer, wanted)

    def clear(self):
        """Before the hands do something: a card that was just taken away is
        still there for a moment, and they could click on it."""
        while self.closing is not None and \
                self.pauser.clock() - self.closing < GONE_S and \
                self.popup.proc is not None:
            time.sleep(0.002)
        self.closing = None

    def _on_again(self, read=True):
        """The AI reads now what the user wrote, and goes on. Not `read`: with
        its next call, and if its turn is over the user has to say so."""
        busy = self.q._cue["state"] == "busy"
        self.popup._change(alone=False, hide=False)
        if not read and not busy:
            self.popup.show(False, self.stay(0))
            return
        self.q._cue.update(over=False, last=time.monotonic())
        self.q.cue(self.ctx, "busy")
        if not self.q._cue["running"]:
            self.popup.set_mode("waiting")

    def _keyboard(self, wanted):
        self.keys = (abs(self.keys) + 1) * (1 if wanted else -1)
        self.popup._change(keys=self.keys)

    def holds(self):
        """The hands wait for what the user is writing."""
        return bool(self.card) and self.card["kind"] == "tell" or \
            self.typing or self.others()

    def others(self):
        """Is the user writing in another AI's card? What the hands type
        would land there."""
        return holder(self.writer) not in (None, os.getpid())

    @locked
    def heard(self, what):
        """The user did something in the bubble (bubble.qml says what)."""
        if "tall" in what:
            if self.card or not what["tall"]:
                self.popup.tall = what["tall"]
            if not what["tall"]:
                self.closing = None
        elif "typing" in what:
            self._types(bool(what["typing"]) and bool(self.card))
            if self.late and not self.typing:
                self._close()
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
        self.got = got
        # that call may have had to come back before the answer did
        read = self.asking is not None or self._write(
            "To your question “%s”: %s" % (self.card["text"], got[1]))
        self._close()
        self.pauser.go()
        self._on_again(read)

    def _tell(self, what):
        if what.get("text"):
            self._write("The user wrote to you on the screen: “%s”." %
                        what["text"])
        self._close()
        if not what.get("text"):
            self.pauser.go()  # as planned

    def _answer(self, what):
        sent = what.get("text") and self._write(
            "The user replied on the screen: “%s”." % what["text"])
        self._shut_way()
        self._close()
        if sent:
            self._on_again()
        else:
            self.popup.show(False)

    def _write(self, words):
        """To the AI: at once when its turn is over and there is a way (then
        it is True), else with its next result."""
        way, self.way = self.way, None
        if way and way.send(words):
            return True
        self.unread.append(words)
        return False

    @locked
    def read(self):
        words, self.unread = " ".join(self.unread), []
        return words

    # -- the voice (qh_voice) ---------------------------------------------------

    @locked
    def speaks(self, on):
        """The microphone is open, or no longer: the bubble shows the words."""
        if on and not self.speaking:
            self.hidden = False
            self.popup._change(hide=False)
        self.speaking = on

    @locked
    def asked(self):
        """What the user says now is for the card that stands there."""
        return bool(self.card) and (
            self.card["kind"] == "tell" or
            self.card["kind"] == "ask" and self.asking is not None)

    @locked
    def said(self, text):
        """A spoken sentence. True when it was for the card; else it is a new
        request in the chat, and what stood on the screen is old."""
        if self.asked():
            self.heard({"card": self.card["id"], "text": text})
            return True
        self.acted, self.last_words = False, None
        self._shut_way()
        self._close()
        self.popup._change(alone=False, hide=False, reply=False)
        return False

    # -- keys and clicks, from the watcher ------------------------------------

    @locked
    def twice(self):
        """Ctrl was tapped twice."""
        if self.card and self.hidden:
            return  # it is for the one that can be seen
        if self.card:
            self._keyboard(True)
        elif self.can_reply():
            words, self.last_words = self.last_words, None
            self.popup.show(True)  # it was about to leave
            self._show("answer", words, reply=True)
            self._keyboard(True)
            self.popup.show(False, None)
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
        """The answer, for a step of a plan. For a call of its own None: the
        answer is sent when it comes, and other calls go on meanwhile."""
        ctx = self.ctx
        alone = ctx.get("_call") == "ask"
        with self.come:
            if self.unread:  # they said something before they saw this one
                return self._not_yet(self.read(), "asked")
            card = self.card or {}
            if (card.get("kind"), card.get("text"), card.get("choices")) != (
                    "ask", question, choices):
                self._show("ask", question, choices=choices, wait=wait)
                chime(self.q.private_tmp())
            self.asking, self.got = ctx.get("current") or -1, None
            self.come.notify_all()  # an older call that waits ends now
            call = self.asking, ctx.get("_token"), ctx.get(
                "_call_at", self.pauser.clock())
        if not alone:
            return self._wait(*call)

        def later():
            result = self._wait(*call, more=False)
            if result:
                ctx["send"]({"jsonrpc": "2.0", "id": call[0],
                             "result": self.q.say_why(ctx, result)})
        threading.Thread(target=later, daemon=True).start()
        return None

    def _wait(self, number, token, since, more=True):
        """`more`: does another call end this one?"""
        q, ctx, pauser = self.q, self.ctx, self.pauser
        start = tell = pauser.clock()
        end = max(since + pauser.patience(), start + qh_pause.LEAST_WAIT_S)
        with self.come:
            pauser.waits(1)
            try:
                while self.got is None or self.asking != number:
                    now = pauser.clock()
                    if self.asking is None:
                        return None  # nobody wants to know any more
                    if ctx.get("stopped"):
                        self._close()
                        return q.err_result(q.STOP_MESSAGE)
                    if pauser.wrote:
                        pauser.wrote = False
                        self._close()
                        return self._not_yet(qh_pause.IN_THE_CHAT, "asked")
                    if self.asking != number or not self.card:
                        return self._not_yet("You went on without the answer, "
                                             "so the question was taken away.",
                                             "asked")
                    if self.popup.proc is None or \
                            self.popup.proc.poll() is not None:
                        self._close()
                        return _error("the question cannot be shown any more:"
                                      " ask in the chat.")
                    if more and pauser.more or now >= end:
                        return self._not_yet(
                            "NO ANSWER YET. The question stays on the screen "
                            "until you act again. The same ask() again goes on"
                            " waiting; or end your turn and say what you are "
                            "waiting for: the answer comes with your next call"
                            " at the latest.", "asked")
                    if now > tell:
                        tell = now + 10
                        qh_pause.progress(ctx, "waiting for the user's answer",
                                          (token, since))
                    self.come.wait(0.05)
                pick, words = self.got
            finally:
                if self.asking == number:
                    self.asking = self.got = None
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

    def can_reply(self):
        """To the short answer in the banner."""
        return bool(self.last_words and self.way and self.way.peer)

    @locked
    def acts(self, name):
        self.acted, self.last_words = True, None
        if self.card and (self.card["kind"] == "answer" or
                          self.card["kind"] == "ask" and name != "ask"):
            if self.typing:
                self.late = True
            else:
                self._close()
        self.hidden = False
        self.popup._change(alone=False, hide=False, reply=False)
        self._shut_way()

    @locked
    def requested(self):
        self.acted, self.last_words = False, None
        self.pauser.wrote = self.asking is not None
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
            self.popup._change(reply=False, say={
                "n": self.count, "text": text, "keep": True})
        else:
            self._show("answer", text, note=self._sum(), reply=False)
        self.q._cue["over"] = True
        if self.q._cue["state"] != "busy":
            self.popup.show(False, self.stay(self.q.DONE_POPUP_S))

    def _sum(self):
        n, since = self.popup.steps, self.popup.since
        if n < 3 or since is None:
            return ""
        s = self.q._cue["last"] - since
        return "%d steps in %s" % (n, "%.1f s" % s if s < 60 else
                                   "%d min %d s" % divmod(round(s), 60))

    def stay(self, seconds):
        if self.card:
            return None
        words = self.last_words
        if self.unread:
            words = NOT_READ
            self.count += 1
            self.popup._change(reply=False, say={
                "n": self.count, "text": words, "keep": True})
        return max(seconds, REPLY_S if self.way else 0, read_s(words)) \
            if words else seconds

    def _give_way(self, number):
        """Two AIs may work by turns: while the other one acts, this card is
        not in its way (it would read it, or click on it). Nor does it lie
        under a newer one of the other's. But nobody loses the line they are
        writing."""
        while True:
            time.sleep(0.4)
            with self.come:
                if not self.card or self.card["id"] != number:
                    return
                newest = holder(self.top)
                if newest is None:
                    hold(self.top, True)  # it is this one again
                other = not self.typing and not self.speaking and (
                    newest not in (None, os.getpid()) or
                    another_acts(self.q._turn))
                if other != self.hidden:
                    self.hidden = other
                    self.popup._change(hide=other)

    @locked
    def over(self, event, args):
        """The AI's turn is over, says its app. What the user wrote and it
        has not read makes it go on."""
        if self.unread and event == "stop":
            return {"decision": "block", "reason": self.read()}
        if event == "stop" and (self.q._cue["running"] or
                                self.asking is not None):
            return None  # a call goes on in the background and will wake it
        acted, self.acted = self.acted, False
        self.q._cue["over"] = True
        if event == "interrupt":
            self._close()
        if event == "interrupt" or not acted:
            return None
        text = plain(args.get("text"))
        self.open_way(args.get("session"))
        if text and not self.last_words and not self.card:
            self.answer(text)
        if not self.last_words and not self.card:
            self._shut_way()
        return None

    def open_way(self, session):
        """What the user writes under the answer goes into this chat."""
        self._shut_way()
        if session:
            self.way = Way(way_to(self.q.private_tmp(), session),
                           self._can_reply)

    @locked
    def _can_reply(self):
        """qh_reply.py waits now: a reply can reach the chat."""
        if self.card and self.card["kind"] == "answer":
            self.card = dict(self.card, reply=True)
            self.popup._change(card=self.card)
        elif self.last_words:
            self.popup._change(reply=True)
            way = self.way

            def over():
                with self.come:
                    if self.way is way and not self.card:
                        self.last_words = None
                        self._shut_way()
            timer = threading.Timer(REPLY_S + 1, over)
            timer.daemon = True
            timer.start()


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
    heard({"typing": False})  # it has ended


def outlives(popup):
    """Does what stands there stay when the server ends? An answer does; a
    question would have nobody to hear the reply. (Nor does one that is
    hidden: nobody would be left to show it again.)"""
    view = popup.view
    return popup.proc is not None and bool(view.get("alone")) and \
        not view.get("hide") and \
        (view.get("card") or {}).get("kind") == "answer"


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
    text = re.sub(r"(?m)^[ \t]*```.*\n?", "", text)
    text = re.sub(r"\[([^\]\n]+)\]\([^)\s]+\)", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^(\s*)[-*]\s+", r"\1• ", text)
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:6000]


def read_s(text):
    return min(12.0, READ_S[0] + READ_S[1] * len(text))


# Several servers may run at once. A file with a server's number in it says
# which one has the newest card, and in whose card the user is writing.

def born(pid):
    """When this process began: its number may be another one's later."""
    with open("/proc/%d/stat" % pid) as f:
        return f.read().rpartition(")")[2].split()[19]


def holder(path):
    """The number of the server that this file names, while it still runs."""
    try:
        with open(path) as f:
            pid, since = f.read().split()
        return int(pid) if born(int(pid)) == since else None
    except (OSError, ValueError, IndexError):
        return None


def hold(path, wanted):
    """This server's number goes into the file, or out of it again."""
    me = os.getpid()
    try:
        if wanted:
            with open("%s.%d" % (path, me), "w") as f:
                f.write("%d %s" % (me, born(me)))
            os.replace(f.name, path)
        elif holder(path) == me:
            os.unlink(path)
    except OSError:
        pass  # then there is only one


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
