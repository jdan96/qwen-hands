"""What the user says to the voice (qh_voice.py), in the bubble: the words while
the microphone is open, and then what comes of them.

It is the banner of the hands. When those work in a hidden desktop, their
banner is the line of its window, and the words get a bubble of their own on
the user's desktop: it comes with the talk key, goes once the sentence can
have been read, and comes back with the answer.
"""

import atexit
import collections
import os
import threading
import time

import qh_talk

BEAT_S = 0.5       # bubble.qml ends when nothing comes for 4 s
WRONG_S = 5.0      # so long it says at least what went wrong


def begin(hands, ctx, env=None):
    """ctx["show_words"], where there can be a bubble. `hands` is the module
    qwen_hands; env: that of the user's desktop, when the hands work in a
    hidden one."""
    if not (os.environ if env is None else env).get("QWEN_HANDS_NO_CUE") and \
            hands.Popup.command(env) and (env or not hands.noctalia_popup()):
        ctx["show_words"] = Words(hands, ctx, env)


class Words:
    """What Voice calls: see qh_voice.show_nothing. The keys are read in its
    thread, so the work is done in another one."""

    def __init__(self, hands, ctx, env=None):
        self.q, self.ctx, self.far = hands, ctx, env is not None
        self.popup = hands.Popup(env) if self.far else hands._popup
        if self.far:
            self.popup.size = 0  # as the screen there needs it
            self.popup.heard = self._closed
            atexit.register(self.popup.leave)
        self.count = 0
        self.mine = False  # the banner is up only for what they say
        self.come, self.todo = threading.Condition(), collections.deque()
        threading.Thread(target=self._run, daemon=True).start()

    def __call__(self, state, text="", sure=0):
        with self.come:
            if state == "listening" and self.todo and \
                    self.todo[-1][0] == state:
                self.todo.pop()  # it hears more every moment
            self.todo.append((state, text, sure))
            self.come.notify()

    def _run(self):
        end = time.monotonic() + 2  # the watcher of the mouse makes the Talk
        while not self.far and time.monotonic() < end and \
                not {"talk", "watching"} & set(self.ctx):
            time.sleep(0.01)
        while True:
            with self.come:
                self.come.wait_for(lambda: self.todo, BEAT_S)
                state = self.todo.popleft() if self.todo else None
            try:
                if state:
                    getattr(self, "_" + state[0])(*state[1:])
                else:
                    self.popup.beat()
            except Exception as e:  # the next words may do better
                self.q.log("the words in the bubble: %r" % e)

    @property
    def talk(self):
        return None if self.far else self.ctx.get("talk")

    def _up(self):
        p = self.popup
        if p.missing or p.proc is not None and not p.leaving:
            return
        self.mine = p.proc is None
        if self.mine and not self.far:
            p.size = self.q.popup_size(self.ctx)
        p.show(True)

    def _say(self, text, keep=False):
        """`keep`: until the bubble goes, else as long as it takes to read."""
        self.count += 1  # Talk counts upwards from 0
        self.popup._change(hear=None, say={"n": -self.count, "text": text,
                                           "keep": keep})

    def _heard_out(self):
        """The microphone is closed."""
        if self.talk:
            self.talk.speaks(False)

    # -- the states ------------------------------------------------------------

    def _listening(self, text, sure):
        self._up()
        if self.talk:
            self.talk.speaks(True)
        self.popup._change(hear={"text": text, "sure": sure})

    def _heard(self, text, sure):
        q, self.mine = self.q, False
        self._heard_out()
        self._up()
        if self.far:
            self.popup.mode = "idle"
            self.popup._change(card=None, alone=False)
        if self.far or not q._cue["running"]:  # what went wrong is old
            self.popup._change(phase="seek", note="")
        self._say("“%s”" % text, keep=self.far)
        q._cue.update(over=False, last=time.monotonic())
        q.cue(self.ctx, "busy")
        if not q._cue["running"]:
            q._popup.set_mode("waiting")
        if self.far:
            self.popup.show(False, qh_talk.read_s(text))

    def _doing(self, text, sure):
        if not self.far:
            self._say("")  # the step shows itself

    def _done(self, text, sure):
        self._heard_out()
        self.q.turn_over("stop")
        text = qh_talk.plain(text)
        if self.talk:
            self.popup._change(hear=None)
            if text and not sure:
                self.talk.answer(text)
            return
        if sure or not text:
            text = "Done: %s." % text if text else "Done."
        self._up()
        self.popup.mode = "done"
        if self.far and (len(text) > qh_talk.SHORT or "\n" in text):
            self.count += 1
            self.popup._change(say=None, card={
                "id": self.count, "kind": "answer", "text": text})
            self.popup.show(False, None)
            return
        self._say(text, keep=True)
        self.popup.show(False, max(self.q.DONE_POPUP_S, qh_talk.read_s(text)))

    def _off(self, text, sure):
        self._heard_out()
        busy = self.q._cue["state"] == "busy" and not self.far
        if text:
            self._up()
            if not busy:
                self.popup.mode = "idle"
                self.popup._change(phase="fail", note=text)
            self._say(text, keep=not busy)
        with self.popup.lock:  # not shown: what lies under it is over
            self.popup.view.pop("hear", None)
        if busy or self.popup.proc is None:
            self.popup.beat()
        elif self.popup.view.get("card"):
            self.popup.show(False, None)  # an older answer
        elif text:
            self.popup.show(False, max(WRONG_S, qh_talk.read_s(text)))
        elif self.q._cue["state"] != "stopped" or self.far:
            self.popup.show(False, 0 if self.mine else qh_talk.stay(
                self.ctx, self.q.DONE_POPUP_S))

    def _closed(self, what):
        """The user closed the answer in the bubble of its own."""
        if what.get("close"):
            self.popup._change(card=None, alone=False)
            self.popup.show(False)
