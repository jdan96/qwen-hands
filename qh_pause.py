"""The user takes the mouse: the hands let go at once and wait, instead of
giving up. When the user has been still for a moment the banner says "Going
on..." and the step that was cut short is done again. What happens before
that depends on what the user did:

  only moved the mouse      it goes back to where it was, and on it goes
  clicked or scrolled       it goes on when the window looks as it did
  typed, or went elsewhere  it waits until they say so (the button in the
                            banner, Ctrl twice, Enter in the chat) or have
                            come back by themselves
  changed the page          the AI is told, with a new picture

Esc twice is the real stop, as ever. The AI need not do anything for a pause:
its call takes longer, or comes back before its app would give up on it.

Where no banner can be shown there is no Pauser in ctx: every function here
then does nothing, and the hands only wait a moment for the user before each
click and key (qwen_hands.wait_for_user).
"""

import collections
import functools
import subprocess
import threading
import time

REST_S = 1.5         # the user has been still for so long: the hands go on...
SAY_S = 0.6          # ...after "Going on..." has stood there for this long
REST_MAX_S = 6.0     # longer each time they take the mouse again at once
AT_ONCE_S = 6.0      # which is: so soon after the hands went on
FELT = 12            # counts of movement that make the hands hold still...
HOLD_S = 0.15        # ...for so long, to see whether more of it comes
TWICE_S = 0.45       # between two taps of Ctrl
ACCEPTED_S = 0.3     # after "go on" the hand may still come to rest
YES_S = 1.5          # a call that begins so soon after a click or a key or
YES_KEYS = 2         # two in the AI's own window: that was the yes to it
LOST_KEY_S = 20.0    # a key held for so long without any other sign: its
#                      release was lost
SAME = 0.85          # of the words still there: it is the same page
PICTURE_S = 0.5      # how old the picture from before the user's click may be
LEAST_WAIT_S = 15.0  # a call waits at least this long, however late it is
ROUNDS = 3           # so many calls in vain, and the AI ends its turn

# How long a call may take before the AI's app gives up on it: Codex ends one
# after 60 s, Qwen Code and Gemini after ten minutes. Claude Code lets it go on
# in the background after two minutes, and its result wakes the AI (half an
# hour without a sign of life would end it).
PATIENCE_S = (("claude", 1500.0), ("qwen", 500.0), ("gemini", 500.0),
              ("", 50.0))
IN_THE_CHAT = "The user has just written to you in the chat, so nothing more " \
    "was done. Read that first: it comes with this result or right after " \
    "your turn."

CTRL, ALT, SUPER = {29, 97}, {56}, {125, 126}
MODIFIERS = CTRL | ALT | SUPER | {42, 54, 100}
SWITCH = {15, 41}    # Alt+Tab and Alt+`
BOUND = {99, *range(183, 195)}  # Print and F13 to F24, also from a button of
#                      the mouse: nobody writes with them
TOUCH = 0x14a        # a finger came down on a touchpad
# volume, brightness, play and pause: they change nothing on the screen
NOT_FOR_WINDOWS = {113, 114, 115, 119, 163, 164, 165, 166, 168, 190, 200, 201,
                   207, 208, 224, 225, 228, 229, 230, 248}

LOOKING = ("look", "elements")       # only for the user's own windows
ANYWHERE = ("open_app", "focus")     # they do not care what is in front
BLIND = ("press", "type_text")       # they go where the keyboard is
STEPS = LOOKING + ANYWHERE + BLIND + ("click", "move", "drag", "scroll", "go",
                                      "fill")


# --------------------------------------------------------------------------
# what the tools call
# --------------------------------------------------------------------------

def resumable(name, func):
    """The tool, going on after a pause with what is left of it."""
    @functools.wraps(func)
    def run(args, ctx):
        pauser = ctx.get("pauser")
        if name == "fill" and "_ahead" not in ctx:
            pauser = None  # a plan of one step, and that one comes here too
        return pauser.run(name, func, args) if pauser else func(args, ctx)
    return run


def gate(ctx):
    """Everything the hands send passes here just before it goes out: raises
    Paused when the user has the mouse."""
    pauser = ctx.get("pauser")
    if pauser:
        pauser.gate()


def aim(ctx):
    """Just before a button goes down: the pointer goes back to its place
    when the user has nudged the mouse meanwhile."""
    pauser, pointer = ctx.get("pauser"), ctx["pointer"]
    if pauser and pauser.nudged:
        pauser.nudged = False
        if pointer.x is not None:
            pointer.move(pointer.x, pointer.y)


def cut_short(ctx):
    """Should a search for words end now? After the pause it starts anew."""
    pauser = ctx.get("pauser")
    return bool(pauser and pauser.paused and pauser.acting)


def steady(ctx, look):
    """look(), or Paused when the user took the mouse meanwhile: then it may
    have seen half of it, or a window of theirs."""
    pauser = ctx.get("pauser")
    if not pauser:
        return look()
    before = pauser.count
    try:
        return look()
    finally:
        pauser.unchanged(before)


def undisturbed(ctx, look):
    """The same outside a step: waits for the user and looks again. None when
    they are not done in time."""
    pauser = ctx.get("pauser")
    while pauser:
        if pauser.paused and pauser.wait():
            return None
        before = pauser.count
        got = look()
        if pauser.count == before or ctx.get("stopped"):
            return got
    return look()


def ready(ctx, name, args):
    """For a program's step: None once it may go out, else why it may not."""
    pauser = ctx.get("pauser")
    answer = pauser.ready(name, args) if pauser else None
    return pauser.q._text_of(answer) if answer else None


def again(ctx, step, do):
    """do(): one step of a replay, or what comes after a step; an error text
    or None. Once more when a pause cut it short."""
    pauser, sent = ctx.get("pauser"), ctx.get("_sent")
    if not pauser:
        return do()

    def func(_, ctx):
        wrong = do()
        return {"isError": bool(wrong),
                "content": [{"type": "text", "text": wrong or ""}]}
    result = pauser.run(step["tool"], func, {
        "field": step["args"].get("field"), "look_after": False})
    ctx["_sent"] = sent  # by the step around it
    return pauser.q._text_of(result) if result.get("isError") else None


def away(ctx):
    """None, or why there is no picture: the user is in a window of their
    own. Waits for them first, as long as the call may."""
    pauser = ctx.get("pauser")
    return pauser.away() if pauser else None


def seen(ctx):
    """The AI gets a picture: what the user did before is no news then."""
    pauser = ctx.get("pauser")
    if pauser:
        pauser.seen()


def noted_later(ctx):
    """While the user has the mouse the window in front may be theirs: which
    one the plan expects is noted when it goes on."""
    pauser = ctx.get("pauser")
    if pauser and pauser.paused:
        pauser.expects = True
        return True
    return False


def clock(ctx):
    """-> () -> seconds spent waiting for the user, from now on."""
    pauser = ctx.get("pauser")
    before = pauser.lost if pauser else 0.0
    return lambda: pauser.lost - before if pauser else 0.0


def client_name(params):
    info = params.get("clientInfo") if isinstance(params, dict) else None
    return str(info.get("name") or "").lower() if isinstance(info, dict) else ""


def called(ctx, name, params):
    """A call begins."""
    if ctx.get("pauser") and name != "hook":
        ctx["pauser"].begins()
    meta = params.get("_meta")
    ctx["_call_at"], ctx["_call"] = time.monotonic(), name
    ctx["_token"] = meta.get("progressToken") if isinstance(meta, dict) \
        else None
    for key in ("_waits", "_left", "_opened"):
        ctx.pop(key, None)


def superseded(ctx):
    """Did the call that waited for the user end because another one had come
    meanwhile? That one was not sent together with it."""
    pauser = ctx.get("pauser")
    more = bool(pauser and pauser.more)
    if more:
        pauser.more = False
    return more


def progress(ctx, text, call=None):
    """A sign of life during a long call, for an app that asked for it.
    `call`: (its token, when it began)."""
    token, since = call or (ctx.get("_token"), ctx.get("_call_at"))
    if token is None or not ctx.get("send"):
        return
    ctx["send"]({"jsonrpc": "2.0", "method": "notifications/progress",
                 "params": {"progressToken": token, "message": text,
                            "progress": round(time.monotonic() - since, 1)}})


# --------------------------------------------------------------------------
# the pause
# --------------------------------------------------------------------------

class Pauser:
    """Takes the place of StopLatch in the watcher, and leaves the real stop
    to it. `q` is the module qwen_hands. `twice` is called when Ctrl was
    tapped twice."""

    def __init__(self, ctx, q, latch, clock=time.monotonic):
        self.ctx, self.q, self.latch, self.clock = ctx, q, latch, clock
        self.come = threading.Condition(threading.RLock())
        self.device = self.code = None  # the watcher says whose event it is
        self.twice = self.go
        self.talk = None        # qh_talk: what is said in the bubble
        self.bubbled = -9.0     # the last click that was for the bubble
        # what comes in
        self.moves, self.total = collections.deque(), 0
        self.hold, self.nudged = 0.0, False  # hold still until then
        self.held = {}          # keys and buttons the user has down: since
        self.finger = None      # on the touchpad: [since, movement]
        self.ctrl, self.tapped = False, -9.0  # Ctrl alone is down; last tap
        self.events = []        # [(kind, when)], not yet said of a window
        # the pause
        self.count, self.paused, self.acting = 0, False, False
        self.dealt = 0  # the last pause that a step has seen to
        self.last = -9.0        # the user's last sign of life
        self.since = self.went_on = -99.0
        self.rest = REST_S
        self.accepted = None    # when they said "go on"
        self.wrote = False      # they sent something in the chat
        self.more = False       # another call has come meanwhile
        self.waiting = 0        # calls that wait for the user to be done
        self.rounds, self.gave_up = 0, None
        self.lost = 0.0         # seconds spent waiting, in all
        self.said, self.clicks = None, (0, -9.0)
        self.row = None, 0, -9.0  # the last signs of one kind: how many, when
        self._forget()

    def _forget(self):
        """Nothing of what was is left to check."""
        self.home = self.front = None  # the window the hands work in; now
        self.other = None       # or perhaps this one
        self.known = set()      # the windows there were
        self.did = {}           # window id -> {what the user did in it: when}
        self.before = None      # (picture, scale, when), before they did
        self.next_look = 0.0
        self.pending = False
        self.unseen = False     # the AI has no picture of that window yet
        self.unsure = False     # ...or it is not certain which one it is
        self.expects = False    # the last step may have opened a window
        self.elsewhere = False  # a step since then has chosen a window

    # -- what the watcher tells ---------------------------------------------

    def on(self):
        """Is the AI at work, so that there can be a pause? Between its tasks
        the mouse means nothing here."""
        return not self.ctx.get("stopped") and not self.q._popup.missing and \
            (self.paused or self.q._cue["running"] > 0 or
             self.q._cue["state"] == "busy" or
             bool(self.talk) and self.talk.asking is not None)

    def _old_rules(self):
        """StopLatch's: after a stop (Enter lets the AI go on), and where the
        banner cannot be shown."""
        self.latch.device = self.device
        return self.latch if self.q._popup.missing or \
            self.ctx.get("stopped") else None

    def on_move(self, amount):
        now, amount = self.clock(), abs(amount)
        self.nudged = True
        self.moves.append((now, amount))
        self.total += amount
        while now - self.moves[0][0] > self.q.STOP_WINDOW_S:
            self.total -= self.moves.popleft()[1]
        if self.finger:
            self.finger[1] += amount
        if not self.on():
            if self._old_rules():
                self.latch.on_move(amount)
        elif self.total > (FELT if self.paused else self.q.STOP_MOVE_COUNTS):
            self._sign("moved", now)
        elif self.total > FELT:
            self.hold = now + HOLD_S

    def on_input(self):
        """A button, the wheel (no code) or a finger on a touchpad."""
        code, now = self.code, self.clock()
        typing = self.talk and self.talk.typing
        if typing and code is not None:
            self.talk.elsewhere()
        if not self.on():
            if self._old_rules():
                self.latch.on_input()
        elif code is None:
            self._sign("scrolled", now)
        elif code < 0x140:
            self.held[code] = now
            self._sign("moved" if now - self.bubbled < 0.1 else "clicked", now)
        else:
            if code == TOUCH:
                self.finger = [now, 0]
            self._sign("moved", now)

    def on_key(self, name):
        code, now = self.code, self.clock()
        if code not in NOT_FOR_WINDOWS:
            self.held[code] = now
        self.ctrl = code in CTRL and len(self.held) == 1
        shortcut = SUPER & self.held.keys() or code in BOUND or \
            code in SWITCH and ALT & self.held.keys()
        typing = self.talk and (self.talk.typing or self.talk.others())
        if typing and shortcut:
            self.talk.elsewhere()
        if not self.on():
            if self._old_rules() and not typing:
                self.latch.on_key(name)
            return
        if name == "esc":
            self.latch.device = self.device
            if self.latch.on_esc(self._stop, not typing):
                if self.ctx.get("stopped"):
                    return
                self.hold = now + self.q.ANSWER_S  # until that is decided
        if code in NOT_FOR_WINDOWS or not self.q.STOP_ON_KEYS:
            return
        self._sign("moved" if code in MODIFIERS else "shortcut" if shortcut
                   else "moved" if typing else "typed", now)
        if name == "enter" and not typing:
            threading.Thread(target=self._enter, daemon=True).start()

    def _stop(self):
        """Esc twice, and not in the window of a hidden desktop."""
        self.latch.stop("you pressed Esc twice")
        if self.talk:
            self.talk.stopped()
        with self.come:
            self.come.notify_all()

    def on_release(self, value):
        """A key or button was let go (0), or repeats because it is held."""
        code, now = self.code, self.clock()
        if value:
            self.last = now
            return
        if self.held.pop(code, None) is not None:
            self.last = now
        if code == TOUCH and self.finger:
            (since, moved), self.finger = self.finger, None
            if self.paused and now - since < 0.3 and moved < 40:
                self._sign("clicked", now)  # a tap on the touchpad
        if code in CTRL and self.ctrl:
            self.ctrl = False
            again, self.tapped = now - self.tapped < TWICE_S, now
            if again and (self.paused or self.talk and (
                    self.talk.card or self.talk.can_reply())):
                self.tapped = -9.0
                self.twice()

    def _enter(self):
        """In the chat it says "go on": a call that waits comes back, so that
        the AI reads what they wrote. (Without one it was perhaps the yes to
        the next call.)"""
        try:
            if not self.latch.may_allow():
                return
        except Exception as e:
            self.q.log("could not tell which window Enter was for: %s" % e)
            return
        self.wrote = self.waiting > 0
        self.go()

    def go(self):
        """The user says "go on"."""
        with self.come:
            self.accepted = self.clock()
            self.come.notify_all()

    def begins(self):
        """A call begins while the user has the mouse. Some apps ask them
        before each one: then their click on "Allow" (or the "1" they pressed)
        says "go on" as well, and nothing more is needed for it."""
        kind, many, when = self.row
        if not self.paused or self.waiting or self.clock() - when > YES_S or \
                not (kind == "clicked" or
                     kind == "typed" and many <= YES_KEYS):
            return
        try:
            win = self.q.focused_window(self.ctx, fresh=True) or {}
            if win.get("pid") and win["pid"] in self.q.parent_pids():
                self.go()
        except Exception as e:
            self.q.log("could not tell which window the click was for: %s" % e)

    def on_bubble(self):
        """The last click was for the bubble, not for a window. (Says the
        bubble: mostly a moment after the watcher, but not always.)"""
        with self.come:
            self.bubbled = now = self.clock()
            if self.clicks[1] < now - 0.6:
                return
            self.events = [e for e in self.events
                           if e != ("clicked", self.clicks[1])]
            if self.clicks[0] == 1:  # there was no other
                for kinds in self.did.values():
                    kinds.pop("clicked", None)
                self.did = {w: k for w, k in self.did.items() if k}
            self.clicks = self.clicks[0] - 1, -9.0

    def another(self):
        """The AI, or its app for the user, makes another call: one that
        waits would hold it up."""
        with self.come:
            self.more = self.waiting > 0
            self.come.notify_all()

    def waits(self, more, since=None):
        """A call begins (1) or ends (-1) to wait for the user."""
        with self.come:
            self.waiting += more
            if more > 0:
                self.more = False
            if since is not None:
                self.lost += self.clock() - since

    def _sign(self, kind, now):
        """The user did something."""
        with self.come:
            self.last = now
            if kind != "moved":
                self.row = kind, 1 + self.row[1] * (
                    kind == self.row[0] and self.paused), now
                self.events.append((kind, now))
                if self.accepted and now - self.accepted > 0.1:
                    self.accepted, self.wrote = None, False
            if self.paused:
                if kind == "clicked":
                    self.clicks = self.clicks[0] + 1, now
                return
            self.paused, self.since, self.count = True, now, self.count + 1
            self.clicks = int(kind == "clicked"), \
                now if kind == "clicked" else -9.0
            self.accepted, self.wrote, self.said = None, False, None
            self.rest = min(REST_MAX_S, self.rest * 2) \
                if now - self.went_on < AT_ONCE_S else REST_S
            self.next_look = 0.0
            self.ctx["paused"] = True
        self.q.log("paused: the user %s (%s)" % (
            kind, self.device or "unknown device"))
        threading.Thread(target=self._watch, args=(self.count,),
                         daemon=True).start()

    # -- until the user is done ----------------------------------------------

    def _watch(self, count):
        while True:
            with self.come:
                if not self.paused or self.count != count:
                    return
                if self.ctx.get("stopped") or \
                        not self.waiting and self.q._cue["state"] != "busy":
                    self._end(forget=True)  # nothing goes on after this
                    return
            try:
                self._look_around()
            except Exception as e:  # a pause must end, whatever happens
                self.q.log("pause: %r" % e)
            with self.come:
                state, why = self.state()
                if state == "free":
                    self._end()
                    return
                # while the AI only thinks there is nothing to go on with
                said = (state, why) if self.waiting else ("waiting", "yours")
                if said != self.said and not self.ctx.get("stopped"):
                    self.said = said
                    self.q._popup.set_mode(*said)
                self.come.wait(0.04)

    def _look_around(self):
        """Which window is in front, and what the hands' one looks like."""
        q, ctx, now = self.q, self.ctx, self.clock()
        if now < self.next_look and not self.events:
            return
        win = q.focused_window(ctx) or {}
        wid = win.get("id")
        self.next_look = self.clock() + max(0.05, 8 * (self.clock() - now))
        with self.come:
            events, self.events = self.events, []
        if self.home is None:
            expected = (ctx.get("_seen_focus") or (None,))[0]
            self.known, self.home = self._windows(), win
            if expected in self.known and expected != wid:
                # by the last step, by this first click, or because this
                # desktop gives the focus to what the mouse is over
                self.other = expected
        elif not self.did and not events and wid not in (
                None, self.home.get("id")) and (
                wid not in self.known or
                self.home.get("id") not in self._windows()):
            # the last step has opened this one, or closed the other
            self.known.add(wid)
            self.home, self.before, self.unseen = win, None, True
        self.front = win
        if events and self.other:
            self.home, self.unsure = {"id": self.other}, True
        for kind, when in events:
            self.did.setdefault(wid, {})[kind] = when
        if not self.did and (self.before is None or
                             now - self.before[2] > PICTURE_S):
            self.before = self._picture()

    def _windows(self):
        snapshot = self.q._windows_snapshot(self.ctx)
        return set(snapshot[0]) if snapshot else set()

    def _holds(self, now):
        """Does the user hold a key or a button down?"""
        for code, since in list(self.held.items()):
            if now - max(since, self.last) > LOST_KEY_S:
                self.held.pop(code, None)
        return bool(self.held)

    def state(self):
        """(paused | going | offer | free, what it says to that)."""
        now = self.clock()
        still = 0.0 if self._holds(now) else now - self.last
        if self.talk and self.talk.holds():
            return "paused", ""
        if self.accepted:
            return ("free" if still >= ACCEPTED_S else "going"), ""
        home, front = (w or {} for w in (self.home, self.front))
        if self.events:  # not looked at yet
            return "paused", ""
        if self.did and front.get("id") != home.get("id"):
            return "offer", "you are in " + self.q.clean(
                front.get("title") or front.get("app_id") or
                "another window", 28)
        if "typed" in self.did.get(home.get("id"), ()):
            return "offer", "you typed something"
        if still >= self.rest:
            return "free", ""
        return ("going" if still >= self.rest - SAY_S else "paused"), ""

    def _end(self, forget=False):
        self.paused, self.pending = False, True
        self.went_on = self.clock()
        if self.waiting:
            self.q._cue["over"] = False  # its app may think the turn is over
        self.ctx.pop("paused", None)
        if forget:
            self._forget()
        if self.q._cue["state"] == "busy" and not self.ctx.get("stopped"):
            self.q._popup.set_mode("acting" if self.q._cue["running"]
                                   else "waiting")
        self.come.notify_all()

    # -- what the tools ask ----------------------------------------------------

    def gate(self):
        while not self.paused and self.clock() < self.hold and \
                not self.ctx.get("stopped"):
            time.sleep(0.002)
        if self.paused and not self.ctx.get("stopped"):
            raise self.q.Paused("the user has the mouse")
        if self.talk and self.talk.closing is not None:
            self.talk.clear()

    def unchanged(self, count):
        if (self.count != count or self.paused) and \
                not self.ctx.get("stopped"):
            raise self.q.Paused("the user took the mouse")

    def seen(self):
        if self.paused and self.home:  # they are not done yet
            self.before = self._picture()
            return
        with self.come:
            self.events = []
            self._forget()

    def _picture(self):
        return self.q.screen_picture(self.ctx) + (
            self.clock(), self.q.settle_mask()[0])

    def patience(self):
        name = str(self.ctx.get("client") or "")
        return next(s for word, s in PATIENCE_S if word in name)

    def wait(self):
        """Until the user is done. None when the hands may go on, else the
        answer for the AI."""
        q, ctx, start = self.q, self.ctx, self.clock()
        call = ctx.get("_call_at", start)
        end = start if self.gave_up == call else \
            max(call + self.patience(), start + LEAST_WAIT_S)
        tell = start + 5
        with self.come:
            self.waits(1)
            self.said = None
            try:
                while self.paused:
                    now = self.clock()
                    if ctx.get("stopped"):
                        return q.err_result(q.STOP_MESSAGE)
                    if self.wrote:
                        self.wrote = False
                        return self._answer("paused", IN_THE_CHAT)
                    if self.talk and self.talk.unread:
                        return self._answer("paused", self.talk.read())
                    if self.more:
                        return self._answer(
                            "paused", "PAUSED: the user has the mouse. Another"
                            " call came meanwhile, so this one ends here.")
                    if now >= end:
                        self.rounds += self.gave_up != call
                        self.gave_up = call
                        return self._answer(
                            "paused", "PAUSED: the user has had the mouse for "
                            "%s and is not done, so nothing more was done yet"
                            ". Nothing is wrong: the next call waits for them "
                            "and goes on by itself." % span(now - self.since)
                            if self.rounds < ROUNDS else
                            "PAUSED: the user has been busy with something "
                            "else for %s. End your turn now: say in one "
                            "sentence where you are, and that a word from "
                            "them lets you go on." % span(now - self.since))
                    if now > tell:
                        tell = now + 10
                        progress(ctx, "the user has the mouse: waiting")
                    self.come.wait(0.04)
                self.rounds = 0
            finally:
                self.waits(-1, start)
        return None

    def _answer(self, kind, text):
        self.ctx["_waits"] = kind  # this is no mistake of the plan
        return self.q.err_result(text)

    def run(self, name, func, args):
        """The tool, begun when the user is done and going on after them."""
        result = self._run(name, func, args)
        self.dealt = self.count  # not once more by a step around this one
        return result

    def _run(self, name, func, args):
        q, ctx, todo, typed = self.q, self.ctx, args, 0
        refused = None
        while True:
            for key in ("_waits", "_sent", "_left", "_opened"):
                ctx.pop(key, None)
            answer = self.ready(name, todo, typed) or \
                refused and self._answer("changed", refused)
            if answer:
                if typed:
                    answer["content"][0]["text"] += \
                        " The first %d of its characters were typed before " \
                        "that." % typed
                if todo is not args:
                    ctx["_left"] = todo
                if q.look_after_arg(args) and not self.paused and \
                        name not in LOOKING and not ctx.get("stopped") and \
                        not self.away():
                    answer["content"] += q.tool_look({}, ctx)["content"]
                return answer
            finder = ctx.get("_finder")
            # which field was entered last is no note for the step: it says
            # what stands on the screen, and may be open there
            memory = {k: v for k, v in vars(finder).items() if k not in (
                "entered", "careful")} if finder else None
            spots = self._spots(todo) if name == "drag" else None
            there = self._windows() if name == "open_app" else None
            n, began, was = self.count, self.clock(), self.acting
            self.acting, result = True, None
            try:
                result = func(todo, ctx)
            except q.Paused:
                pass
            finally:
                self.acting = was
            sent = ctx.pop("_sent", None)
            if name == "open_app":
                self._opened(ctx.pop("_opened", None), there)
            if result and (self.count in (n, self.dealt) or
                           ctx.get("stopped") or ctx.get("_waits")):
                return self._whole(name, args, todo, result)
            if result and not result.get("isError"):
                left = self._unheld(name, todo, began)
                if not left:
                    return self._whole(name, args, todo, result)
                todo = left
                continue
            # cut short, or gone wrong by what the user did, most likely
            if memory:  # what was noted or half read for this step is void
                vars(finder).update(memory)
            elif ctx.get("_finder"):  # made by this step, the first one
                finder = ctx["_finder"]
                entered = finder.entered
                finder.forget()
                finder.read_from, finder.views = None, []
                finder.entered = entered
            if ctx.get("_guide"):
                ctx["_guide"].pending = None  # not by that click alone
            rest, left = left_of(name, todo, sent, bool(result)), \
                ctx.pop("_left", None)
            if left is not None:  # a form knows which values have no place
                rest = left if left.get("values") or left.get("if_there") or \
                    ctx.get("_ahead") else None
            if rest is None:
                return result or {"content": [{"type": "text",
                                               "text": "done."}]}
            if name == "type_text" and rest is not todo:
                typed += sent.typed
            todo = rest
            if spots and self._spots(todo, spots):
                refused = "The user took the mouse in the middle of this " \
                    "drag, so it was called off, but it has changed " \
                    "something: see before you do it again."

    def _spots(self, args, was=None):
        """Pictures of both ends of a drag; with `was`: do they look
        different from those?"""
        q = self.q
        got = []
        for x, y in places("drag", args, self.ctx):
            x0, y0 = max(0, int(x - 60)), max(0, int(y - 40))
            got.append(q.Image.fromarray(q.screen_picture(
                self.ctx, (x0, y0, min(120, self.ctx["screen"].width - x0),
                           min(80, self.ctx["screen"].height - y0)))[0]))
        if was is None:
            return got
        return any(q.looks_other(a, b) for a, b in zip(was, got))

    def _opened(self, wid, there):
        """After open_app, when the user had the mouse meanwhile: the plan
        goes on in the app's window, whatever is in front."""
        with self.come:
            if not self.paused and not self.pending:
                return
            if wid is not None and (wid not in there or
                                    not self.did and not self.events):
                self.home, self.before = {"id": wid}, None
                self.unseen = True
                self.known.add(wid)
            else:
                self.unsure = True

    def _unheld(self, name, todo, began):
        """What is left of a key or button that should be held for longer."""
        hold = todo.get("hold_ms")
        if name not in ("press", "click") or not isinstance(
                hold, (int, float)) or hold < 300:
            return None
        left = hold - (self.since - began) * 1000
        return dict(todo, hold_ms=left) if left > 100 else None

    def _whole(self, name, args, todo, result):
        """For replay(save): a step done in two parts is still one."""
        steps = self.ctx.get("_steps")
        if todo is not args and steps and steps[-1].get("tool") == name:
            if name == "type_text":
                steps[-1]["args"] = dict(steps[-1]["args"], **{
                    k: args[k] for k in ("text", "field") if k in args})
            elif name == "click":
                steps[-1]["args"].pop("_clicked", None)
                if not self.q.by_words(args):
                    steps[-1]["spots"] = None  # some of its places are missing
        return result

    def away(self):
        none = " No picture: the user is in another window. look() waits for "\
            "them."
        if self.ctx.get("_waits") == "paused":  # it ends before they are done
            home = (self.home or {}).get("id")
            return none if (self.paused or self.pending) and \
                home is not None and self._front() != home else None
        if not self.paused or self.state()[0] != "offer":
            return None
        if self.wait():
            return none
        if not self.unsure and not self._bring_back():
            self._still(1.2)
        return None

    # -- is the screen what the plan expects? ----------------------------------

    def ready(self, name, args, typed=0):
        """None when this step may go out now, else the answer for the AI."""
        while True:
            if self.talk and self.talk.holds() and not self.paused:
                self._sign("moved", self.clock())  # they write in a card
            if self.talk and self.talk.unread and name not in LOOKING:
                # it made this call before it could know that
                return self._answer("paused", self.talk.read())
            if self.paused:
                if name in LOOKING and self.state()[0] != "offer":
                    return None
                answer = self.wait()
                if answer:
                    return answer
            if not self.pending or name == "wait":
                return None
            if name in ANYWHERE:
                self.elsewhere = True
                return None
            try:
                wrong = self._check(name, args, typed)
            except self.q.qh_target.NotHere as e:
                wrong = str(e)
            except self.q.Paused:
                continue
            if not self.paused:  # else they are at it again: judge it later
                break
        self.wrote = False
        what, expects = self._what(), self.expects
        self._forget()
        if (wrong or name in LOOKING) and self.ctx.get("_finder"):
            # the AI sees what became of it: nothing is written once more
            self.ctx["_finder"].entered = None
        if name in LOOKING:
            return None  # it sees what there is
        if wrong:
            return self._answer("changed", "The user took the mouse (they %s) "
                                "and %s, so this was not done." % (what, wrong))
        if expects:
            self.q.note_focus(self.ctx)
        return None

    def _what(self):
        """What the user did, for the AI. Not where, when it was in a window
        of their own."""
        home = (self.home or {}).get("id")
        said = [{"shortcut": "pressed a shortcut"}.get(k, k) for k in (
            "clicked", "scrolled", "typed", "shortcut")
            if k in self.did.get(home, ())]
        if any(w != home for w in self.did):
            said.append("went to another window")
        return " and ".join(said) or "moved it"

    def _front(self):
        return (self.q.focused_window(self.ctx, fresh=True) or {}).get("id")

    def _bring_back(self):
        """The hands' window in front again: None, or why it is not."""
        home = (self.home or {}).get("id")
        if self._front() == home:
            return None
        if home is None or home not in self._windows():
            return "the window this was meant for is closed"
        for _ in range(2):  # a busy desktop may not have heard
            try:
                self.q.real_niri("msg", "action", "focus-window", "--id",
                                 str(home))
            except (OSError, RuntimeError, subprocess.SubprocessError) as e:
                self.q.log("pause: %s" % e)
            end = self.clock() + 0.4
            while self.clock() < end:
                if self._front() == home:
                    return None
                time.sleep(0.02)
        return "the window this was meant for did not come back in front"

    def _still(self, most_s):
        """(picture of the screen, scale) once it stands still: a window that
        comes back may slide into place."""
        q, end = self.q, self.clock() + most_s
        now, scale = q.screen_picture(self.ctx)
        while self.clock() < end and not self.paused:
            time.sleep(0.05)
            was, (now, scale) = now, q.screen_picture(self.ctx)
            cells = q.qh_target.changed_cells(was, now)
            if cells is None or cells.mean() < 0.002:
                break
        self.ctx.pop("win_origins", None)
        return now, scale

    def _check(self, name, args, typed):
        """None when all is as it was, else what is different."""
        q, ctx, pointer = self.q, self.ctx, self.ctx["pointer"]
        home = (self.home or {}).get("id")
        if self.elsewhere and self._front() != home:
            return None  # a step of the plan has chosen this window
        if not self.did and not self.unsure:  # only moved
            if pointer.x is not None:
                # what it was over (a menu; with some desktops the window
                # itself) is under it again
                pointer.move(pointer.x, pointer.y)
                time.sleep(0.03)
            front = self._front()
            if front in (home, self.other) or front not in self.known or \
                    home not in self._windows():
                return None
            return "another window came in front" \
                if self.expects or self.other else self._bring_back()
        came_back = self._front() != home
        wrong = self._bring_back()
        if wrong or self.unsure:
            return wrong or "another window came in front"
        if self._new_one():
            return "a new window came up"  # which one was the plan for?
        now, scale = self._still(1.2 if came_back else 0.35)
        now = self._even(now, scale)
        win = q.focused_window(ctx, fresh=True) or {}
        if self.unseen:  # the AI has planned for it without seeing it
            share, moved = 0.0, True
        else:
            share, moved = self._share(now, scale, win)
        if share >= q.qh_target.BIG and not self._same_words(now, scale, win):
            return "what is in the window changed"
        if name in BLIND:
            if args.get("field") is None and (self.did.get(home) or typed):
                return "the keyboard may be somewhere else in the window now"
            if pointer.x is not None:
                pointer.move(pointer.x, pointer.y)
        for x, y in places(name, args, ctx):
            if moved or self._other(now, scale, x, y):
                return "what is at that place looks different now"
        return None

    def _even(self, now, scale):
        """The bubble may have been larger in one of the two pictures: blank
        there in both."""
        below, top, half = self.q.settle_mask()
        if self.before and self.before[3] != below:
            below = max(below, self.before[3])
            middle = self.ctx["screen"].width // 2
            now, was = now.copy(), self.before[0].copy()
            for picture in (now, was):
                picture[int(top * scale):int(below * scale), int(
                    (middle - half) * scale):int((middle + half) * scale)] = 0
            self.before = (was,) + self.before[1:]
        return now

    def _new_one(self):
        """Has a window come up that may be the plan's own? One of another
        program, in which the user did something, is theirs."""
        new = self._windows() - self.known
        if not new:
            return False
        snapshot = self.q._windows_snapshot(self.ctx)
        wins = {w.get("id"): w for w in snapshot[2]} if snapshot else {}
        home = wins.get((self.home or {}).get("id")) or self.home or {}
        for wid in new:
            w = wins.get(wid) or {}
            app = str(w.get("app_id") or "")
            if wid not in self.did or not app or "portal" in app.lower() or \
                    app == home.get("app_id") or w.get("pid") and \
                    w["pid"] == home.get("pid"):
                return True
        return False

    def _both(self, now, scale, win):
        """The window as it was and as it is, and whether it has moved; None
        when there is no picture from before."""
        ctx = self.ctx
        if self.before is None or self.before[0].shape != now.shape:
            return None
        rect = self.q.front_rect(ctx) or (0, 0, ctx["screen"].width,
                                          ctx["screen"].height)
        old, new = place_of(self.home) or rect, place_of(win) or rect
        return cut(self.before[0], old, scale), cut(now, new, scale), \
            tuple(old[:2]) != tuple(new[:2])

    def _share(self, now, scale, win):
        """(share of the window that looks different, has it moved?)"""
        both = self._both(now, scale, win)
        if both is None:
            return 1.0, True
        cells = self.q.qh_target.changed_cells(*both[:2])
        return 1.0 if cells is None else float(cells.mean()), both[2]

    def _same_words(self, now, scale, win):
        """Does it still say the same? Then only a field has the cursor now, a
        line is marked or the page a bit further down."""
        both = self._both(now, scale, win)
        if both is None:
            return False
        read = self.q.finder(self.ctx).reader.read
        a, b = (collections.Counter(
            self.q.qh_target.qh_text.plain(p.text) for p in read(
                part, scale, lambda: self.paused)) for part in both[:2])
        most = max(sum(a.values()), sum(b.values()))
        return most > 3 and sum((a & b).values()) >= SAME * most

    def _other(self, now, scale, x, y):
        """Does the place look different from before the user did something?"""
        wide, high = self.q.MOVED_BOX
        box = x - wide, y - high, 2 * wide, 2 * high
        a, b = (cut(p, box, scale) for p in (self.before[0], now))
        return self.q.looks_other(*(self.q.Image.fromarray(p)
                                    for p in (a, b)))


def cut(picture, rect, scale):
    x, y, w, h = (int(round(v * scale)) for v in rect)
    x0, y0 = max(0, x), max(0, y)
    return picture[y0:max(y0, y + h), x0:max(x0, x + w)]


def place_of(win):
    """(x, y, w, h) when the desktop says where a window is, else None."""
    layout = (win or {}).get("layout") or {}
    at, size = (win or {}).get("screen_pos"), layout.get("window_size")
    if at is None and layout.get("tile_pos_in_workspace_view"):
        at = [a + b for a, b in zip(
            layout["tile_pos_in_workspace_view"],
            layout.get("window_offset_in_tile") or (0, 0))]
    return tuple(int(v) for v in (*at, *size)) if at and size else None


def places(name, args, ctx):
    """The screen points that a step names by numbers of an older picture."""
    points = []
    if name == "click":
        points = args.get("points") or []
        marks = ctx.get("marks") or []
        if isinstance(args.get("mark"), int) and \
                0 < args["mark"] <= len(marks):
            mark = marks[args["mark"] - 1]
            points = [(mark["pic_x"], mark["pic_y"])]
    elif name == "drag":
        points = [(args.get("x1"), args.get("y1")),
                  (args.get("x2"), args.get("y2"))]
    elif name in ("scroll", "move") and args.get("x") is not None:
        points = [(args.get("x"), args.get("y"))]
    out = []
    for point in points:
        try:
            out.append(ctx["map"].check(point[0], point[1]))
        except (TypeError, ValueError, IndexError):
            pass  # the tool itself says what is wrong with it
    return out


def left_of(name, args, sent, failed):
    """The arguments for what is left of a step that was cut short, or None
    when all of it went out. `sent`: what the tool noted as it went; `failed`:
    it came back with an error."""
    if name == "open_app":
        return None if sent else args
    if name == "click" and isinstance(sent, tuple):
        i, clicks, targets, count = sent
        if clicks >= count:
            i, clicks = i + 1, 0
        if i >= targets:
            return None
        # the second click of a double click alone would be another thing
        clicks = clicks if count > 3 else 0
        out = dict(args, _clicked=clicks) if clicks else {
            k: v for k, v in args.items() if k != "_clicked"}
        if i and args.get("points"):
            out["points"] = args["points"][i:]
        return out
    if name == "type_text":
        n, text = getattr(sent, "typed", 0), args.get("text") or ""
        if not n:
            return args
        if n >= len(text):
            return None
        if args.get("field") is not None and "\n" not in text[:n]:
            return args  # the field is emptied first
        if failed:
            return None  # some of it may have gone elsewhere: the AI decides
        return dict({k: v for k, v in args.items() if k not in (
            "field", "near", "optional", "wait_ms")}, text=text[n:])
    return args


def span(seconds):
    s = int(round(seconds))
    return "%d s" % s if s < 100 else "%d minutes" % round(s / 60.0)
