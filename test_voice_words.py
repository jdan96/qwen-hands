"""Tests for the words of the voice in the bubble: what stands there while the
user speaks and after it, and for whom a sentence is. The last classes run
gym/words.py and the voice with a hidden desktop, with real windows."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import qh_hidden
import qh_talk
import qh_voice
import qh_words
import qwen_hands as q
import test_talk
from test_pause import HERE, lab_cases, lab_missing, until
from test_voice import CLAUDE, Base, FakeEars, put

INSIDE = "QWEN_HANDS_TEST_WORDS"


class Case(test_talk.Case):
    """The bubble has a stand-in: what it would show is in self.view, and
    self.shown says when it comes and goes. The hands rest."""

    def setUp(self):
        super().setUp()
        q._cue["running"] = 0
        q._popup.view = {}
        q._popup.proc = None  # there is no bubble yet

        def show(on, stay=0):
            self.shown.append((on, stay))
            if on:
                q._popup.proc = q._popup.proc or mock.Mock(
                    **{"poll.return_value": None})
            elif not q._popup.view.get("hear"):
                q._popup.leaving = True

        def cue(ctx, state):
            q._cue["state"] = state
        for p in (mock.patch.object(q._popup, "show", show),
                  mock.patch.object(q, "cue", cue)):
            p.start()
            self.addCleanup(p.stop)
        q._cue["state"] = "idle"
        self.words = qh_words.Words(q, self.ctx)

    def says(self, state, text="", sure=0):
        """Until the bubble's thread has done it."""
        self.words(state, text, sure)
        self.assertTrue(until(lambda: not self.words.todo))
        done = []
        self.words._mark = lambda *a: done.append(1)
        self.words("mark")
        self.assertTrue(until(lambda: done))


class StateTests(Case):
    def test_from_the_first_word_to_the_answer(self):
        self.says("listening")
        self.assertEqual(self.shown, [(True, 0)])
        self.assertEqual(self.view["hear"], {"text": "", "sure": 0})
        self.says("listening", "turn on", 4)
        self.assertEqual(self.view["hear"], {"text": "turn on", "sure": 4})
        self.assertEqual(len(self.shown), 1)
        self.says("heard", "Turn on the light.")
        self.assertIsNone(self.view["hear"])
        self.assertEqual(self.view["say"]["text"], "“Turn on the light.”")
        self.assertFalse(self.view["say"]["keep"])  # as long as it takes
        # the AI has something to do now: Esc twice stops it
        self.assertEqual(q._cue["state"], "busy")
        self.assertTrue(q.ai_active())
        self.assertEqual(self.modes[-1], ("waiting", ""))
        self.says("done", "It is **on** now.")
        self.assertEqual(self.view["say"]["text"], "It is on now.")
        self.assertTrue(q._cue["over"])

    def test_a_step_without_the_ai_shows_itself(self):
        self.says("heard", "Click save.")
        self.says("doing", "click Save")
        self.assertEqual(self.view["say"]["text"], "")
        self.says("done", "click Save", 1)
        self.assertEqual(self.view["say"]["text"], "")  # not the AI's words
        self.assertTrue(q._cue["over"])

    def test_nothing_was_said(self):
        self.says("listening")
        self.says("off")
        self.assertEqual(self.shown, [(True, 0), (False, 0)])
        self.assertNotIn("hear", self.view)

    def test_nothing_was_said_while_the_ai_works(self):
        q._cue["state"] = "busy"
        q._popup.show(True)
        self.says("listening", "and", 3)
        self.says("off")
        self.assertEqual(self.shown, [(True, 0)])
        self.assertNotIn("hear", self.view)

    def test_nothing_was_said_and_an_answer_stands_there(self):
        self.talk.answer("A long one.\n" * 9)
        self.says("listening", "and", 3)
        self.assertEqual(self.view["card"]["kind"], "answer")
        self.says("off")
        self.assertEqual(self.shown[-1], (False, None))  # until they close it
        self.assertEqual(self.view["card"]["kind"], "answer")

    def test_what_went_wrong_can_be_read(self):
        self.says("off", "no microphone")
        self.assertEqual(self.view["say"]["text"], "no microphone")
        self.assertEqual(self.view["phase"], "fail")
        self.assertEqual(self.shown, [(True, 0), (False, 5.0)])
        # and is forgotten with the next sentence
        self.says("heard", "Now?")
        self.assertEqual(self.view["phase"], "seek")

    def test_the_end_of_a_turn_leaves_the_words_there(self):
        """The real Popup: the AI has finished, and the user goes on speaking."""
        popup = q.Popup()
        popup.path = os.path.join(self.enterContext(
            tempfile.TemporaryDirectory()), "state")
        popup.proc = mock.Mock(**{"poll.return_value": None})
        popup.view = {"hear": {"text": "and", "sure": 3}}
        popup.show(False, 3)
        self.assertFalse(popup.leaving)
        popup._change(hear=None)
        popup.show(False, 3)
        self.assertTrue(popup.leaving)

    def test_only_the_newest_words_wait(self):
        with mock.patch.object(qh_words.threading, "Thread"):
            words = qh_words.Words(q, self.ctx)
        for n in range(9):
            words("listening", "a" * n, 0)
        words("heard", "aaa", 3)
        words("done", "x")
        self.assertEqual([s for s, _, _ in words.todo],
                         ["listening", "heard", "done"])
        self.assertEqual(words.todo[0][1], "a" * 8)

    def test_a_mistake_does_not_end_it(self):
        self.words._doing = lambda *a: 1 / 0
        self.words("doing", "x")
        self.says("listening", "still here", 5)
        self.assertEqual(self.view["hear"]["text"], "still here")

    def test_where_there_can_be_no_bubble(self):
        for env, command, noctalia in (
                ({"QWEN_HANDS_NO_CUE": "1"}, "qml6", False),
                ({}, None, False), ({}, "qml6", True)):
            ctx = {}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(q.Popup, "command",
                                      staticmethod(lambda env=None: command)),\
                    mock.patch.object(q, "noctalia_popup", lambda: noctalia):
                qh_words.begin(q, ctx)
            self.assertEqual(ctx, {})


class CardTests(Case):
    """A question of the AI is on the screen."""

    def setUp(self):
        super().setUp()
        q._popup.show(True)

    def test_a_sentence_answers_it(self):
        self.assertFalse(self.talk.asked())
        self.ask()
        self.assertTrue(self.talk.asked())
        self.says("listening", "the second", 3)
        self.assertEqual(self.view["card"]["kind"], "ask")
        self.assertTrue(self.talk.said("the second one"))
        said, wrong = self.answer()
        self.assertEqual((said, wrong), (
            "The user answered in their own words: “the second one”.", False))
        self.assertIsNone(self.view["card"])
        self.assertFalse(self.talk.asked())

    def test_a_question_whose_call_is_over_is_answered_in_the_chat(self):
        """There the AI reads it at once; with its next call it might never."""
        self.ask()
        self.talk.asking = None
        self.assertFalse(self.talk.said("the second one"))
        self.assertIsNone(self.view["card"])
        self.assertEqual(self.talk.unread, [])

    def test_the_line_for_a_word_in_between(self):
        q._cue["running"] = 1
        self.pauser.waits(1)
        self.tap(29, 29)
        self.assertEqual(self.view["card"]["kind"], "tell")
        self.assertTrue(self.talk.said("not that one"))
        self.assertEqual(self.talk.read(), "The user wrote to you on the "
                         "screen: “not that one”.")

    def test_a_step_of_the_voice_takes_no_words_from_the_ai(self):
        """What the user wrote comes with the AI's next result, not with that
        of a step which the user asked for aloud."""
        self.talk.unread = ["use the blue one"]
        self.ctx.update(fake=mock.Mock(), stopped=False, cancel_lock=mock.
                        MagicMock())
        said = []
        with mock.patch.dict(q.TOOL_FUNCS, press=lambda args, ctx: {
                "content": [{"type": "text", "text": "pressed"}]}), \
                mock.patch.multiple(q, refresh_speed=mock.DEFAULT,
                                    write_timing=mock.DEFAULT):
            self.ctx["screen"] = mock.Mock(**{"place.return_value": (0, 0)})
            hands = qh_voice.Hands(q, self.ctx, None)
            said.append(hands._call("press", keys="F5"))
        self.assertEqual(said, [(True, "pressed")])
        self.assertEqual(self.talk.unread, ["use the blue one"])

    def test_an_old_answer_goes_with_the_next_request(self):
        self.talk.answer("A long one.\n" * 9)
        q._popup.view["alone"] = True
        self.assertFalse(self.talk.asked())
        self.assertFalse(self.talk.said("and the other one"))
        self.assertIsNone(self.view["card"])
        self.assertFalse(self.view["alone"])

    def test_it_does_not_make_room_while_they_speak(self):
        with mock.patch.object(qh_talk, "another_acts", lambda turn: True):
            self.ask()
            self.assertTrue(until(lambda: self.view.get("hide")))
            self.says("listening", "the", 3)
            self.assertFalse(self.view["hide"])
            time.sleep(0.5)
            self.assertFalse(self.view["hide"])
            self.says("off")
            self.assertTrue(until(lambda: self.view.get("hide")))


class VoiceTests(Base):
    """qh_voice: for whom a sentence is, and what is said of a turn."""

    def test_an_answer_is_no_request_and_no_step(self):
        self.hands.question = []
        self.speak("Open Firefox", "Open Firefox", "Open Firefox")
        self.assertEqual(self.hands.question, ["Open Firefox"])
        self.assertEqual((self.hands.did, self.sent), ([], []))

    def test_the_last_word_that_came_while_they_spoke(self):
        for final, last in (("", ("done", "It is on.")), ("And louder", None)):
            self.press(True)
            self.voice.tell("done", "It is on.")
            self.assertEqual(self.shown[-1], ("listening",))
            self.press(False, 1.0)
            FakeEars.all[-1].final(final)
            self.settle()
            self.assertEqual(self.shown[-1] == ("done", "It is on."),
                             last is not None)
        self.press(True)  # it is not told a second time
        self.voice.call_off()
        self.settle()
        self.assertEqual(self.shown[-1], ("off",))


@unittest.skipIf(lab_missing(), "needs sway, grim, qml6, layer-shell-qt and "
                 "hidden/build.sh")
class DesktopTests(unittest.TestCase):
    """With real windows. All cases: python3 gym/words.py"""

    def test_with_real_windows(self):
        lab_cases(self, "words.py", "an_answer_to_a_question", "called_off",
                  "without_the_ai", "while_the_ai_works")

    def test_hands_in_a_hidden_desktop(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("QWEN_HANDS")}
        p = subprocess.run(
            [sys.executable, qh_hidden.__file__, sys.executable, "-m",
             "unittest", "test_voice_words.InsideTests"], cwd=HERE,
            env=dict(env, **{INSIDE: "1"}), capture_output=True, text=True,
            timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


EARS = r"""
import json, sys, time
def say(kind, text):
    print(json.dumps({"is": kind, "text": text, "sure": 4, "words": [],
                      "began": 0.0, "at": time.monotonic()}), flush=True)
time.sleep(.5)                # longer than a tap of the key
say("text", "make it")
sys.stdin.readline()          # "stop": the key went up
say("final", "make it louder")
"""
START = """
import sys, threading, qh_speak, qh_voice
qh_voice.watch = lambda *a: None  # never the real keyboard
class Voice(qh_voice.Voice):
    def begin(self):
        super().begin()
        threading.Thread(target=self.wait, daemon=True).start()
    def wait(self):
        sys.__stdin__.readline()  # then the key goes up
        self.key(False)
qh_speak.Voice = Voice
sys.exit(qh_speak.main(["--key", "KEY_F13", "--hidden"]))
"""


@unittest.skipUnless(os.environ.get(INSIDE), "runs in DesktopTests")
class InsideTests(unittest.TestCase):
    """This desktop plays the user's; the hands get another one."""

    def views(self):
        """What the bubbles on this desktop show."""
        folder = os.environ["XDG_RUNTIME_DIR"]
        for name in os.listdir(folder):
            if name.startswith("qwen-hands-popup-") and "." not in name:
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    return json.loads(f.read().split("\n")[5])
        return {}

    def words(self):
        return (self.views().get("say") or {}).get("text")

    def test_the_words_are_on_the_users_own_desktop(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        put(folder, "claude", CLAUDE)
        ears = put(folder, "ears", EARS)
        env = {k: v for k, v in os.environ.items() if k not in (
            INSIDE, "QWEN_HANDS_DESK", "QWEN_HANDS_SEAT", "QWEN_HANDS_NO_CUE")}
        p = subprocess.Popen(
            [sys.executable, "-c", START], cwd=HERE, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            env=dict(env, HOME=folder, QWEN_HANDS_VOICE_STAY="4",
                     PATH=folder + ":" + os.environ["PATH"],
                     QWEN_HANDS_EARS_PYTHON=ears, QWEN_HANDS_EARS_MODEL=ears,
                     QWEN_HANDS_BOOKS=folder, QWEN_HANDS_PREPARED=folder))
        self.addCleanup(p.stderr.close)
        self.addCleanup(p.wait, 20)
        self.addCleanup(p.stdin.close)
        self.assertTrue(until(lambda: self.views().get("hear", {}).get("text")
                              == "make it", 15), self.views())
        if shutil.which("grim") and os.environ.get("WORDS_SHOT"):
            time.sleep(0.8)
            subprocess.run(["grim", os.environ["WORDS_SHOT"]])
        p.stdin.write("\n")
        p.stdin.flush()
        self.assertTrue(until(lambda: self.words() == "“make it louder”"),
                        self.views())
        self.assertTrue(until(lambda: (self.words() or "").startswith(
            "did: make it louder")), self.views())
        self.assertIsNone(self.views().get("hear"))
        # and it is gone before the voice is
        self.assertTrue(until(lambda: not self.views(), 12), self.views())
        self.assertEqual(p.wait(20), 0, p.stderr.read())


if __name__ == "__main__":
    unittest.main()
