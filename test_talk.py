"""Tests for what the user and the AI say to each other on the screen: the
question, the remarks, the answer and the reply. The last class runs some of
gym/talk.py, with real windows on the hidden desktop."""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from unittest import mock

import qh_talk
import qwen_hands as q
import test_pause
from test_pause import HERE, lab_cases, lab_missing, until


class Case(test_pause.Case):
    """The conversation, with a stand-in for the bubble: what it is told is
    in self.view, and self.heard says what the user does in it."""

    def setUp(self):
        super().setUp()
        self.ctx["_call"] = "ask"
        self.ctx["current"] = 7
        self.shown = []
        popup = q._popup

        def show(on, stay=0):
            self.shown.append((on, stay))
        for p in (mock.patch.object(popup, "show", show),
                  mock.patch.object(q, "cue", lambda ctx, state: None),
                  mock.patch.object(qh_talk, "chime", lambda folder: None)):
            p.start()
            self.addCleanup(p.stop)
        qh_talk.begin(self.ctx, q, self.pauser)
        self.talk = self.ctx["talk"]
        self.heard = self.talk.heard

    @property
    def view(self):
        return q._popup.view

    def ask(self, question="Which one?", choices=("The first", "The second"),
            **more):
        """ask() as a call of its own: the answer comes later, in self.sent."""
        result = q.TOOL_FUNCS["ask"](dict(
            question=question, choices=list(choices), **more), self.ctx)
        return result

    def answer(self, seconds=5.0):
        def messages():  # not where the pointer went
            return [m for m in self.sent if isinstance(m, dict)]
        until(messages, seconds)
        (message,) = messages()
        self.assertEqual(message["id"], 7)
        return message["result"]["content"][0]["text"], \
            bool(message["result"].get("isError"))

    def user(self, **what):
        self.heard(dict(what, card=self.view["card"]["id"]))


class AskTests(Case):
    def test_a_click_answers(self):
        self.assertIsNone(self.ask())
        self.assertEqual(self.view["card"]["choices"],
                         ["The first", "The second"])
        self.user(pick=1)
        self.assertEqual(self.answer(),
                         ("The user chose: “The second”.", False))
        self.assertIsNone(self.view["card"])

    def test_their_own_words(self):
        self.ask()
        self.user(text="neither, wait for me")
        self.assertEqual(self.answer()[0], "The user answered in their own "
                         "words: “neither, wait for me”.")

    def test_nobody_answers(self):
        self.ask(wait_s=30)
        self.assertEqual(self.view["card"]["wait"], 30)
        self.user(late=True)
        self.assertEqual(self.answer()[0], "The user did not answer in time, "
                         "so it is your first choice: “The first”.")

    def test_an_answer_to_an_older_card_does_not_count(self):
        self.ask()
        old = self.view["card"]["id"]
        self.ask("Another one?")
        self.heard({"pick": 0, "card": old})
        self.assertIsNotNone(self.view["card"])

    def test_a_card_that_is_not_seen_does_not_get_the_keyboard(self):
        self.ask()
        self.talk.hidden = True  # another AI is at work
        self.tap(29, 29)
        self.assertNotIn("keys", self.view)
        self.talk.hidden = False
        self.tap(29, 29)
        self.assertGreater(self.view["keys"], 0)

    def test_it_makes_room_but_not_while_they_write(self):
        with mock.patch.object(qh_talk, "another_acts", lambda turn: True):
            self.ask()
            self.assertTrue(until(lambda: self.view.get("hide"), 2))
        self.assertTrue(until(lambda: not self.view["hide"], 2))
        self.heard({"typing": True})
        with mock.patch.object(qh_talk, "another_acts", lambda turn: True):
            time.sleep(0.6)
            self.assertFalse(self.view["hide"])

    def test_the_hands_wait_while_they_write_in_another_ais_card(self):
        """What the hands type now would land in that card."""
        with open(self.talk.writer, "w") as f:
            f.write("%d %s" % (os.getppid(), qh_talk.born(os.getppid())))
        done = []
        t = threading.Thread(target=lambda: done.append(self.step(
            name="type_text", args={"text": "for a window"})))
        t.start()
        self.assertTrue(until(lambda: self.mode() == "paused"))
        self.tap(30, 31)  # that is for the card, not for a window
        time.sleep(0.5)
        self.assertEqual(done, [])
        os.unlink(self.talk.writer)
        t.join(5)
        self.assertEqual(done[0]["content"][0]["text"], "done.")

    def test_the_ai_goes_on_while_they_write_the_answer(self):
        """The line is not taken from them; the step waits until it is sent."""
        self.ask()
        self.heard({"typing": True})
        self.talk.acts("click")
        self.assertIsNotNone(self.view["card"])
        done = []
        t = threading.Thread(target=lambda: done.append(self.step()))
        t.start()
        time.sleep(0.5)
        self.assertEqual(done, [])
        self.user(text="the blue one")
        self.assertIn("“the blue one”", self.answer()[0])
        t.join(5)
        self.assertEqual(done[0]["content"][0]["text"], "done.")
        self.ask("Another one?")
        self.heard({"typing": True})
        self.talk.acts("click")
        self.heard({"typing": False})  # they did not finish it
        self.assertIsNone(self.view["card"])

    def test_a_bubble_that_ends_has_no_keyboard(self):
        self.ask()
        self.heard({"typing": True})
        self.assertEqual(qh_talk.holder(self.talk.writer), os.getpid())
        proc = types.SimpleNamespace(stderr=open(os.devnull, "rb"))
        qh_talk.listen(proc, self.heard, print)
        self.assertFalse(self.talk.typing)
        self.assertIsNone(qh_talk.holder(self.talk.writer))

    def test_nothing_that_cannot_be_asked(self):
        for args in ({}, {"question": " "}, {"question": "A?", "choices": "B"},
                     {"question": "A?", "choices": ["B", 3]},
                     {"question": "A?", "choices": ["B"] * 9},
                     {"question": "A?", "wait_s": 5},
                     {"question": "A?", "choices": ["B"], "wait_s": -1},
                     {"question": "A?", "choices": ["B"], "wait_s": True}):
            result = q.TOOL_FUNCS["ask"](args, self.ctx)
            self.assertTrue(result["isError"], args)
            self.assertIn("nothing was asked",
                          result["content"][0]["text"])
        self.assertIsNone(self.view.get("card"))

    def test_a_monitor_that_is_off_for_a_moment_does_not_end_it(self):
        """The banner ends with its screen, and beat() starts it again."""
        popup = q._popup
        ended, runs = mock.Mock(), mock.Mock()
        ended.poll.return_value, runs.poll.return_value = 0, None
        self.ask()
        popup.proc = ended
        with mock.patch.object(popup, "command", lambda env=None: "qml6"), \
                mock.patch.object(q.subprocess, "Popen", return_value=runs), \
                mock.patch.object(q, "primary_output_name", lambda: "A"), \
                mock.patch.object(qh_talk, "listen", lambda *a: None):
            popup.born = time.monotonic() - 60
            popup.beat()
        time.sleep(0.2)
        self.assertEqual(self.view["card"]["text"], "Which one?")
        self.user(pick=0)
        self.assertEqual(self.answer()[0], "The user chose: “The first”.")

    def test_one_that_stays_away_does(self):
        self.ask()
        q._popup.proc.poll.return_value = 1
        q._popup.lost = time.monotonic() - q.POPUP_RETRY_S - 2
        text, wrong = self.answer()
        self.assertTrue(wrong)
        self.assertIn("cannot be shown any more", text)

    def test_without_a_bubble_it_says_so(self):
        for ctx in ({}, self.ctx):
            if ctx:
                q._popup.missing = True
            result = q.TOOL_FUNCS["ask"]({"question": "A?"}, ctx)
            self.assertTrue(result["isError"])
            self.assertIn("ask in the chat", result["content"][0]["text"])

    def test_an_app_that_does_not_wait_gets_the_answer_later(self):
        with mock.patch.object(test_pause.qh_pause, "PATIENCE_S",
                               (("", 0.05),)), \
                mock.patch.object(test_pause.qh_pause, "LEAST_WAIT_S", 0.05):
            self.ask()
            text, wrong = self.answer()
        self.assertTrue(wrong)
        self.assertIn("NO ANSWER YET", text)
        self.assertIsNotNone(self.view["card"])  # it stays there
        self.user(pick=0)
        result = qh_talk.told(self.ctx, {"content": []})
        self.assertEqual(result["content"][0]["text"], "To your question "
                         "“Which one?”: The user chose: “The first”.")
        self.assertEqual(qh_talk.told(self.ctx, {}), {})  # only once

    def test_it_is_taken_away_when_the_hands_go_on(self):
        self.ask()
        qh_talk.acts(self.ctx, "click")
        self.assertIn("went on without", self.answer()[0])
        self.assertIsNone(self.view["card"])

    def test_the_app_gives_up_on_the_call(self):
        self.ask()
        self.ctx.update(cancel_lock=threading.Lock(), cancel_ids=[],
                        current=None)  # the server is free for other calls
        q.cancel(self.ctx, 7)
        self.assertIsNone(self.view["card"])
        time.sleep(0.15)
        self.assertEqual(self.sent, [])  # nobody wants to know

    def test_the_real_stop_ends_it_too(self):
        self.ask()
        self.tap(1, 1)
        self.assertEqual(self.answer(), (q.say_why(self.ctx, q.err_result(
            q.STOP_MESSAGE))["content"][0]["text"], True))
        self.assertIsNone(self.view["card"])

    def test_a_word_in_the_chat_ends_it(self):
        self.ask()
        qh_talk.requested(self.ctx, "<task-notification>done</task-notif")
        self.assertIsNotNone(self.view["card"])  # that was not the user
        qh_talk.requested(self.ctx, "the first one, please")
        self.assertIn("in the chat", self.answer()[0])

    def test_what_they_wrote_before_comes_first(self):
        self.talk.unread.append("The user wrote to you on the screen: “x”.")
        result = self.ask()
        self.assertIn("“x”", result["content"][0]["text"])
        self.assertIsNone(self.view.get("card"))


class PlanTests(Case):
    """ask() as a step of run_actions."""

    def run_plan(self, pick):
        self.ctx["_call"] = "run_actions"
        done = []

        def click(args, ctx):
            done.append(args["text"])
            return {"content": [{"type": "text", "text": "clicked."}]}

        def user():
            until(lambda: self.view.get("card"))
            self.user(**pick)
        threading.Thread(target=user, daemon=True).start()
        with mock.patch.dict(q.TOOL_FUNCS, click=click), \
                mock.patch.object(q, "settle"), \
                mock.patch.object(q, "settle_begin"):
            result = q.tool_run_actions({"actions": [
                {"tool": "click", "args": {"text": "New"}, "say": "A new one."},
                {"tool": "ask", "args": {"question": "Send it?",
                                         "choices": ["Yes", "No"]}},
                {"tool": "click", "args": {"text": "Send"}}],
                "look_after": False}, self.ctx)
        return done, result

    def test_the_first_choice_goes_on(self):
        done, result = self.run_plan({"pick": 0})
        self.assertEqual(done, ["New", "Send"])
        self.assertNotIn("isError", result)

    def test_any_other_answer_comes_back_and_is_no_mistake(self):
        for pick, words in (({"pick": 1}, "chose: “No”"),
                            ({"text": "tomorrow"}, "“tomorrow”")):
            self.ctx.pop("_waits", None)  # as every new call does
            done, result = self.run_plan(pick)
            self.assertEqual(done, ["New"])
            self.assertFalse(result.get("isError"))
            text = result["content"][0]["text"]
            self.assertIn("has its answer", text)
            self.assertIn(words, text)
            self.assertEqual([a["args"]["text"]
                              for a in self.ctx["_rest"]["actions"]], ["Send"])

    def test_a_remark_stands_in_the_banner(self):
        self.run_plan({"pick": 0})
        self.assertEqual(self.view["say"]["text"], "A new one.")


class AnswerTests(Case):
    def test_a_short_one_stands_in_the_banner(self):
        qh_talk.answer(self.ctx, "**Saved** in `Taxes`.")
        self.assertEqual(self.view["say"]["text"], "Saved in Taxes.")
        self.assertIsNone(self.view.get("card"))
        self.assertGreaterEqual(qh_talk.stay(self.ctx, 1.0), 2.0)

    def test_a_long_one_stays_until_it_is_closed(self):
        qh_talk.answer(self.ctx, "Word. " * 60)
        self.assertEqual(self.view["card"]["kind"], "answer")
        self.assertIsNone(qh_talk.stay(self.ctx, 3.0))
        self.user(close=True)
        self.assertIsNone(self.view["card"])
        self.assertEqual(self.shown[-1], (False, 0))

    def test_the_words_at_the_end_of_a_turn(self):
        long = "One. " * 60
        self.talk.over("stop", {"text": long})
        self.assertIsNone(self.view.get("card"))  # the hands did nothing
        qh_talk.acts(self.ctx, "click")
        q._cue["running"] = 0
        self.assertIsNone(self.talk.over("stop", {"text": long}))
        self.assertEqual(self.view["card"]["text"], long.strip())

    def test_not_while_a_call_goes_on_in_the_background(self):
        qh_talk.acts(self.ctx, "click")
        self.talk.over("stop", {"text": "One. " * 60})
        self.assertIsNone(self.view.get("card"))

    def test_what_the_user_wrote_keeps_the_turn_going(self):
        self.talk.unread.append("The user wrote to you: “wait”.")
        self.assertEqual(self.talk.over("stop", {}), {
            "decision": "block", "reason": "The user wrote to you: “wait”."})

    def test_the_apps_events_are_answered_while_a_call_waits(self):
        """Claude Code holds everything until its hook is answered."""
        call = {"id": 9, "method": "tools/call", "params": {
            "name": "hook", "arguments": {"event": "stop"}}}
        self.assertTrue(qh_talk.arrived(self.ctx, call))
        self.assertEqual(self.sent[0]["id"], 9)
        for other in ({"event": "after"}, {"event": "request"}):
            call["params"]["arguments"] = other
            self.assertFalse(qh_talk.arrived(self.ctx, call))
        self.assertFalse(qh_talk.arrived(self.ctx, {"method": "ping"}))
        self.assertFalse(qh_talk.arrived(self.ctx, []))

    def test_only_an_answer_outlives_the_server(self):
        popup = q._popup
        for kind, want in (("answer", True), ("ask", False)):
            popup.view = {"alone": True, "card": {"kind": kind}}
            self.assertEqual(qh_talk.outlives(popup), want)
        for view in ({}, {"alone": True, "hide": True}):
            popup.view = dict(view, card={"kind": "answer"})
            self.assertFalse(qh_talk.outlives(popup))

    def test_the_closing_sentence_may_be_a_whole_answer(self):
        _, say = q.finish_arg({"finish": {"when": "Saved", "say":
                                          "Two rows:\n- one\n- two  \n"}})
        self.assertEqual(say.split("\n")[0], "Two rows:")
        self.assertEqual(len(say.split("\n")), 3)


class TellTests(Case):
    """Ctrl twice, and a line to write."""

    def tell(self):
        self.pauser.waits(1)
        self.tap(29, 29)
        self.assertEqual(self.view["card"]["kind"], "tell")
        self.assertGreater(self.view["keys"], 0)  # it gets the keyboard

    def test_the_hands_wait_while_the_user_writes(self):
        self.tell()
        time.sleep(0.4)
        self.assertTrue(self.pauser.paused)
        self.user(text="use the blue one")
        self.assertEqual(self.pauser.ready("click", {})["content"][0]["text"],
                         "The user wrote to you on the screen: “use the blue "
                         "one”.")
        self.assertTrue(self.goes_on())

    def test_nothing_to_say(self):
        self.tell()
        self.user(close=True)
        self.assertTrue(self.goes_on())
        self.assertEqual(self.talk.unread, [])

    def test_keys_in_the_bubble_are_not_for_a_window(self):
        self.tell()
        self.heard({"typing": True})
        self.tap(30, 48)
        until(lambda: not self.pauser.events)
        self.assertEqual(self.pauser.did, {})

    def test_a_click_elsewhere_gives_the_keyboard_back(self):
        self.tell()
        self.heard({"typing": True})
        self.tap(0x110)
        self.assertTrue(until(lambda: self.view["keys"] < 0))

    def test_one_into_the_bubble_does_not(self):
        self.tell()
        self.heard({"typing": True})
        self.tap(0x110)
        self.pauser.on_bubble()
        time.sleep(0.3)
        self.assertGreater(self.view["keys"], 0)


class ReplyTests(Case):
    """qh_reply.py, as Claude Code starts it at the end of a turn."""

    def start(self, session="abc"):
        p = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "qh_reply.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
            env=dict(os.environ, XDG_RUNTIME_DIR=q.private_tmp()))
        self.addCleanup(p.communicate)
        self.addCleanup(p.kill)
        p.stdin.write(json.dumps({"session_id": session}))
        p.stdin.close()
        p.stdin = None
        return p

    def end(self, text="One. " * 60):
        qh_talk.acts(self.ctx, "click")
        q._cue["running"] = 0
        self.talk.over("stop", {"text": text, "session": "abc"})

    def test_a_reply_goes_into_the_chat(self):
        p = self.start()
        self.end()
        self.assertTrue(until(lambda: self.view["card"]["reply"]))
        self.user(text="and April?")
        self.assertEqual(p.wait(5), 2)
        self.assertEqual(p.stderr.read(),
                         "The user replied on the screen: “and April?”.")
        self.assertEqual(self.talk.unread, [])

    def test_a_card_that_is_closed_lets_it_end(self):
        p = self.start()
        self.end()
        self.assertTrue(until(lambda: self.view["card"]["reply"]))
        self.user(close=True)
        self.assertEqual((p.wait(5), p.stderr.read()), (0, ""))

    def test_when_the_hands_did_nothing_it_ends_by_itself(self):
        self.assertEqual(self.start("another").wait(10), 0)

    def test_without_it_there_is_no_line_to_reply(self):
        self.end()
        time.sleep(0.2)
        self.assertFalse(self.view["card"]["reply"])

    def test_words_that_find_no_way_wait_for_the_next_call(self):
        self.end()
        self.user(text="and April?")
        self.assertEqual(self.talk.read(),
                         "The user replied on the screen: “and April?”.")

    def test_only_this_user_can_connect(self):
        self.end()
        mode = os.stat(self.talk.way.path).st_mode
        self.assertTrue(stat.S_ISSOCK(mode))
        self.assertEqual(stat.S_IMODE(mode), 0o600)


class SmallThingsTests(unittest.TestCase):
    def test_a_text_without_the_marks_of_a_chat(self):
        self.assertEqual(qh_talk.plain(
            "## Done\n\nSee [the file](https://a.b/c) **now**, `x` too:\n"
            "- one\n* two\n\n\n\n```py\ncode\n```\n2 * 3 * 4\x1b[31m"),
            "Done\n\nSee the file now, x too:\n• one\n• two\n\ncode\n"
            "2 * 3 * 4[31m")
        self.assertEqual(qh_talk.plain(None), "")
        self.assertEqual(len(qh_talk.plain("a" * 9000)), 6000)

    def test_the_sound(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        played = os.path.join(folder, "played")
        player = os.path.join(folder, "pw-play")
        with open(player, "w") as f:
            f.write('#!/bin/sh\nprintf %%s "$1" > "%s"\n' % played)
        os.chmod(player, 0o755)
        with mock.patch.dict(os.environ, PATH=folder + ":/usr/bin",
                             QWEN_HANDS_SOUND="0"):
            qh_talk.chime(folder)
            time.sleep(0.1)
            self.assertFalse(os.path.exists(played))
            os.environ["QWEN_HANDS_SOUND"] = "1"
            qh_talk.chime(folder)
            self.assertTrue(until(lambda: os.path.exists(played) and
                                  os.path.getsize(played)))
        with open(played) as f, wave.open(f.read()) as sound:
            self.assertLess(sound.getnframes() / sound.getframerate(), 1.0)
            loudest = max(abs(int.from_bytes(sound.readframes(1), "little",
                                             signed=True))
                          for _ in range(sound.getnframes()))
        self.assertGreater(loudest, 2000)
        self.assertLess(loudest, 10000)  # soft

    def test_does_another_server_have_the_mouse(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = os.path.join(folder, "turn")
        turn = q.Turn(path)
        self.assertFalse(qh_talk.another_acts(turn))
        self.assertTrue(turn.take({}))
        self.assertFalse(qh_talk.another_acts(turn))  # it is ours
        import fcntl
        fcntl.flock(turn.file, fcntl.LOCK_UN)
        other = subprocess.Popen(
            [sys.executable, "-c", "import fcntl, sys\n"
             "f = open(sys.argv[1], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
             "print('ok', flush=True)\nsys.stdin.read()", path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.assertEqual(other.stdout.readline(), b"ok\n")
        self.assertTrue(qh_talk.another_acts(turn))
        other.communicate()
        self.assertFalse(qh_talk.another_acts(turn))

    def test_where_the_banner_cannot_ask(self):
        """There the AI is told what it always was, and gets no tool that
        would only fail."""
        def offered(name, **env):
            with mock.patch.object(q, "desktop", lambda: types.SimpleNamespace(
                    name=name)), mock.patch.dict(os.environ, env):
                tools = {t["name"]: t for t in q.tools_for_list()}
                text = q.handle({"id": 1, "method": "initialize",
                                 "params": {}}, {})["result"]["instructions"]
            return tools, text
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("QWEN_HANDS_NO_CUE", "QWEN_HANDS_PAUSE")}
        with mock.patch.dict(os.environ, clean, clear=True):
            for name in ("niri", "kde", "sway", "hyprland"):
                tools, text = offered(name)
                self.assertIn("ask", tools)
                self.assertIn("say", tools["do"]["inputSchema"]["properties"])
                self.assertIn("ask()", text)
            for where in (offered("macos"), offered("gnome"), offered("x11"),
                          offered("niri", QWEN_HANDS_PAUSE="0"),
                          offered("niri", QWEN_HANDS_NO_CUE="1")):
                tools, text = where
                self.assertNotIn("ask", tools)
                self.assertNotIn(" ask", tools["run_actions"]["inputSchema"]
                                 ["properties"]["actions"]["description"])
                for name in ("run_actions", "do", "run_code"):
                    self.assertNotIn("say", tools[name]["inputSchema"]
                                     ["properties"])
                self.assertNotIn("ask()", text)
                self.assertIn("The user stops you by pressing Esc twice.",
                              text)
        self.assertIn("ask", [t["name"] for t in q.TOOLS])  # it is a copy
        for after, how in ((0, "moving the mouse or "),
                           (2.0, "using the mouse for 2 s or ")):
            with mock.patch.object(q, "STOP_AFTER_S", after):
                self.assertEqual(q.how_to_stop(), how + "pressing Esc twice")

    def test_only_the_newest_card_of_several_servers_is_seen(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = os.path.join(folder, "qwen-hands-top")
        self.assertIsNone(qh_talk.holder(path))
        qh_talk.hold(path, True)
        self.assertEqual(qh_talk.holder(path), os.getpid())
        other = subprocess.Popen([sys.executable, "-c",
                                  "import time; time.sleep(60)"])
        self.addCleanup(other.kill)
        with open(path, "w") as f:
            f.write("%d %s" % (other.pid, qh_talk.born(other.pid)))
        self.assertEqual(qh_talk.holder(path), other.pid)
        qh_talk.hold(path, False)  # ours goes, theirs stays the newest
        self.assertTrue(os.path.exists(path))
        with open(path, "w") as f:
            f.write("%d 1" % other.pid)  # another process with that number
        self.assertIsNone(qh_talk.holder(path))
        with open(path, "w") as f:
            f.write("%d %s" % (other.pid, qh_talk.born(other.pid)))
        other.kill()
        other.wait()
        self.assertIsNone(qh_talk.holder(path))  # that server has ended
        qh_talk.hold(path, True)
        qh_talk.hold(path, False)
        self.assertEqual(os.listdir(folder), [])

    def test_the_card_of_a_dead_server_makes_room(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        note = os.path.join(folder, "qwen-hands-card")
        old = subprocess.Popen([sys.executable, "-c",
                                "import time; time.sleep(60)", "bubble.qml"])
        self.addCleanup(old.kill)
        bystander = subprocess.Popen([sys.executable, "-c",
                                      "import time; time.sleep(60)"])
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        for p in (bystander, old):  # a number may belong to somebody else now
            with open(note, "w") as f:
                f.write("%d" % p.pid)
            time.sleep(0.1)
            qh_talk.clear_old(folder)
            self.assertFalse(os.path.exists(note))
        self.assertEqual(old.wait(5), -signal.SIGTERM)
        self.assertIsNone(bystander.poll())
        qh_talk.clear_old(folder)  # none there


@unittest.skipUnless(os.path.exists("/usr/bin/qml6") and
                     sys.platform == "linux", "needs qml6")
class DrawTests(unittest.TestCase):
    def test_every_card_draws_without_a_warning(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = os.path.join(folder, "all.qml")
        with open(path, "w", encoding="utf-8") as f:
            f.write('''import QtQuick
import "file://%s"
Item { width: 900; height: 900
  Banner { id: b }
  Card { id: c; x: 200; y: 100; onHeard: what => heard_.push(JSON.stringify(what)) }
  property var heard_: []
  property var steps: [["click", "<b>A</b>"], ["press", "B"]]
  property int n: 0
  Timer { interval: 30; running: true; repeat: true; onTriggered: {
    const all = [["paused", "", {}], ["going", "", {}],
      ["offer", "you are in <i>Mail</i>", {}], ["waiting", "yours", {}],
      ["acting", "", {say: {n: 1, text: "<b>one</b>"}}],
      ["done", "", {reply: true, say: {n: 2, text: "Saved. ".repeat(14), keep: true}}],
      ["acting", "", {card: {id: 1, kind: "ask", text: "<b>A?</b>", choices: ["<i>B</i>", "C"], wait: 0.05}}],
      ["acting", "", {}], ["acting", "", {}], ["acting", "", {}], ["acting", "", {}],
      ["acting", "", {card: {id: 2, kind: "ask", text: "A?", choices: [], wait: 0}}],
      ["done", "", {card: {id: 3, kind: "answer", text: "Word\\n".repeat(90), note: "3 steps", reply: false}}],
      ["done", "", {card: {id: 3, kind: "answer", text: "Word\\n".repeat(90), note: "3 steps", reply: true}}],
      ["paused", "", {card: {id: 4, kind: "tell", text: "Paused"}}],
      ["paused", "", {hear: {text: "", sure: 0}, card: {id: 4, kind: "tell", text: "Paused"}}],
      ["waiting", "", {hear: {text: "", sure: 0}}],
      ["waiting", "", {hear: {text: "<b>open</b> & ".repeat(20), sure: 9}}],
      ["waiting", "", {hear: {text: "this", sure: 2}, card: {id: 5, kind: "ask", text: "Which?", choices: ["A", "B"], wait: 9}}],
      ["waiting", "", {}]];
    if (n === all.length) { console.log(heard_.join(" ")); Qt.quit(); return; }
    b.mode = all[n][0]; b.why = all[n][1]; b.view = all[n][2];
    if (all[n][2].card) { c.view = all[n][2].card; c.typing = n %% 2 === 1; }
    c.hear = all[n][2].hear || null;
    if (c.height > c.most + 60) console.warn("too tall: " + c.height);
    n++; } }
}''' % HERE)
        p = subprocess.run(["qml6", path], capture_output=True, text=True,
                           timeout=30, env=dict(
                               os.environ, QT_QPA_PLATFORM="offscreen",
                               QT_FORCE_STDERR_LOGGING="1"))
        # the question whose time was up has taken its first choice
        self.assertEqual(p.stderr.strip(), 'qml: {"late":true,"card":1}')


@unittest.skipIf(lab_missing(), "needs sway, grim, qml6, layer-shell-qt and "
                 "hidden/build.sh")
class DesktopTests(unittest.TestCase):
    """With real windows. All cases: python3 gym/talk.py"""

    def test_with_real_windows(self):
        lab_cases(self, "talk.py", "answered_by_a_click", "answered_by_a_key",
                  "a_plan_goes_on_after_the_first_choice",
                  "the_hands_do_not_answer_themselves", "told_while_it_acts",
                  "a_long_answer_stays", "a_reply_wakes_the_chat",
                  "the_server_ends_and_the_answer_stays")


if __name__ == "__main__":
    unittest.main()
