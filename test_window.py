"""The window that shows a hidden desktop, and who has the mouse in there. Your
own desktop is never touched: in InsideTests a hidden desktop plays it, with a
second mouse and keyboard for its user."""

import io
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import numpy as np

import qh_hidden
import qh_window
import qwen_hands as q

HERE = os.path.dirname(os.path.abspath(__file__))
INSIDE = "QWEN_HANDS_TEST_INSIDE"
ESC, RIGHT_CTRL, KEY_A, KEY_B = 1, 97, 30, 48


def until(what, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(0.02)
    return None


def text_of(result):
    return " ".join(c.get("text", "") for c in result["content"])


# --------------------------------------------------------------------------
# the line
# --------------------------------------------------------------------------

class WordsTests(unittest.TestCase):
    def clear(self, **about):
        return qh_window.words(**about)[3]

    def test_who_is_in_control(self):
        self.assertEqual(self.clear(theirs=True), "The mouse is yours in here")
        self.assertEqual(self.clear(ai=False), "No AI is at work in here")
        self.assertEqual(self.clear(), "Waiting for the AI")
        self.assertIn("asks something", self.clear(ai=False, asks=True))
        # what it asks can be answered: then the mouse is theirs
        self.assertIn("yours", self.clear(theirs=True, asks=True))

    def test_the_way_in_and_the_way_back(self):
        self.assertEqual(qh_window.words()[4:], ("Esc twice to take over", ""))
        hint, button = qh_window.words(theirs=True)[4:]
        self.assertEqual((hint, button), ("right Ctrl, or",
                                          "Let the AI go on"))
        self.assertEqual(qh_window.words(theirs=True, ai=False)[5],
                         "Give it back")
        with mock.patch.dict(os.environ, QWEN_HANDS_HIDDEN_BACK="F12 Pause"):
            self.assertEqual(qh_window.back_key(), "F12")

    def test_what_the_hands_are_doing(self):
        view = {"steps": [["click", "Save"], ["type", "hello"]], "at": 1,
                "ahead": True, "phase": "seek"}
        colour, done, verb, what = qh_window.words(
            {"mode": "busy", "view": view})[:4]
        self.assertEqual((done, verb, what), (0.5, "Type", "hello"))
        self.assertEqual(self.clear(banner={"mode": "waiting", "view": view}),
                         "Thinking")
        view = dict(view, phase="fail", note="Save is\tnot there\n")
        colour, _, verb, what = qh_window.words(
            {"mode": "busy", "view": view})[:4]
        self.assertEqual((colour, verb, what),
                         (qh_window.AMBER, "Stuck", "Save is not there"))
        self.assertEqual(self.clear(banner={"mode": "done", "view": {
            "total": (3, 75)}}), "3 steps in 1 min 15 s")


    def test_a_title_that_no_window_can_have(self):
        """4096 bytes are too much for the desktop: it ends such a window."""
        with mock.patch.object(qh_window.subprocess, "Popen") as popen:
            qh_window.View("wayland-1", "\u00e9" * 5000 + "\n", {},
                           qh_window.Place(), mock.Mock())
        self.assertEqual(popen.call_args[0][0][1:],
                         ["wayland-1", "\u00e9" * 300])

    def test_two_ais_in_one_desktop(self):
        """What one of them has done does not hide what the other one does."""
        folder = self.enterContext(tempfile.TemporaryDirectory())
        keeper = qh_hidden.Keeper(folder, {
            "outside": {"WAYLAND_DISPLAY": "w"}, "view": True, "name": "x",
            "size": "9x9"}, None)
        self.addCleanup(keeper.log.close)
        keeper.view = view = mock.Mock()
        keeper.windows = [{"title": "Note", "app": "note", "focused": True}]
        one, two = (keeper.guests.setdefault(n, {"as": "hands", "data": b""})
                    for n in "ab")

        def line(**banners):
            for name, (mode, *step) in banners.items():
                about = {"one": one, "two": two}[name]
                keeper.hear(None, about, {"banner": {
                    "mode": mode, "view": {"steps": [step] if step else [],
                                           "total": [3, 2.0]}}})
            keeper.mind_the_window(time.monotonic())
            return view.line.call_args[0][3]
        self.assertEqual(line(one=("done",)), "3 steps in 2.0 s")
        self.assertEqual(line(two=("acting", "click", "Save")), "Save")
        self.assertEqual(line(one=("waiting",)), "Save")
        self.assertEqual(line(one=("acting", "click", "Open")), "Open")
        # they say it again and again: only news counts
        self.assertEqual(line(two=("acting", "click", "Save")), "Open")
        self.assertEqual(line(one=("done",)), "Save")


# --------------------------------------------------------------------------
# a row of its own on niri
# --------------------------------------------------------------------------

class FakeNiri:
    """Rows and windows as niri 26.04 has them: the last row is empty and has
    no name, and a new window opens on the user's row with the focus."""

    def __init__(self, folder):
        self.path = os.path.join(folder, "niri")
        self.rows = [{"id": 5, "name": "chat"}, {"id": 6, "name": None}]
        self.windows = [{"id": 1, "pid": 100, "workspace_id": 5}]
        self.row, self.focus, self.fresh = 5, 1, 7
        self.listeners, self.did = [], []
        self.door = socket.socket(socket.AF_UNIX)
        self.door.bind(self.path)
        self.door.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

    def names(self):
        return [r["name"] for r in self.rows]

    def serve(self):
        while True:
            try:
                guest, _ = self.door.accept()
            except OSError:
                return
            what = json.loads(guest.makefile().readline())
            if what == "EventStream":
                guest.sendall(b'{"Ok": "Handled"}\n')
                self.listeners.append(guest)
                continue
            guest.sendall(json.dumps({"Ok": self.answer(what)}).encode() +
                          b"\n")
            guest.close()

    def _row(self, by):
        return next(r for r in self.rows if r["id"] == by["Id"])

    def answer(self, what):
        if what == "Workspaces":
            return {what: [dict(r, idx=i + 1, output="DP-1",
                                is_active=r["id"] == self.row,
                                is_focused=r["id"] == self.row)
                           for i, r in enumerate(self.rows)]}
        if what == "Windows":
            return {what: self.windows}
        if what == "FocusedWindow":
            return {what: next((w for w in self.windows
                                if w["id"] == self.focus), None)}
        if what == "Outputs":
            return {what: {"DP-1": {"logical": {"width": 2560}}}}
        (action, args), = what["Action"].items()
        self.did.append(action)
        if action == "SetWorkspaceName":
            self._row(args["workspace"])["name"] = args["name"]
            if self.rows[-1]["name"]:
                self.rows.append({"id": self.fresh, "name": None})
                self.fresh += 1
        elif action == "UnsetWorkspaceName":
            self._row(args["reference"])["name"] = None
        elif action == "MoveWorkspaceToIndex":
            row = self._row(args["reference"])
            self.rows.remove(row)
            self.rows.insert(args["index"] - 1, row)
        elif action == "FocusWorkspace":
            self.row = args["reference"]["Id"]
        elif action == "MoveWindowToWorkspace":
            win = next(w for w in self.windows if w["id"] == args["window_id"])
            win["workspace_id"] = args["reference"]["Id"]
            if self.focus == win["id"] and not args["focus"]:
                self.focus = next((w["id"] for w in self.windows
                                   if w["workspace_id"] == self.row), None)
        elif action == "FocusWindow":
            self.focus = args["id"]
        elif action == "SetWindowWidth":
            self.width = args["change"]["SetProportion"]
        return "Handled"

    def opens(self, pid):
        self.focus = 50 + len(self.windows)
        win = {"id": self.focus, "pid": pid, "workspace_id": self.row,
               "is_focused": True, "layout": {"window_size": [1256, 1408]}}
        self.windows.append(win)
        guest = self.listeners.pop()
        guest.sendall(json.dumps({"WindowOpenedOrChanged": {
            "window": win}}).encode() + b"\n")
        guest.close()

    def closes(self, pid):
        self.windows = [w for w in self.windows if w["pid"] != pid]


class NiriTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.niri = FakeNiri(self.folder)
        self.addCleanup(self.niri.door.close)

    def opened(self, pid):
        place = qh_window.place({"NIRI_SOCKET": self.niri.path,
                                 "XDG_RUNTIME_DIR": self.folder}, "hands",
                                (1600, 1000))
        place.before()
        self.assertTrue(until(lambda: self.niri.listeners), "no listener")
        self.niri.opens(pid)
        place.opened(pid)
        return place

    def closed(self, place, pid):
        self.niri.closes(pid)
        place.after()

    def test_a_row_at_the_top_that_goes_with_its_last_window(self):
        first = self.opened(200)
        self.assertEqual(self.niri.names(), ["hands", "chat", None])
        self.assertEqual(self.niri.windows[1]["workspace_id"], 6)
        self.assertEqual((self.niri.row, self.niri.focus), (5, 1))
        # as wide as its picture is at that height
        self.assertAlmostEqual(self.niri.width,
                               1 + 100 * (1408 - 34) * 1.6 / 2560)
        second = self.opened(201)
        self.assertEqual(self.niri.names(), ["hands", "chat", None])
        self.closed(first, 200)
        self.assertEqual(self.niri.names(), ["hands", "chat", None])
        self.closed(second, 201)
        self.assertEqual(self.niri.names(), [None, "chat", None])

    def test_the_user_on_an_empty_row_stays_on_one(self):
        self.niri.windows.clear()
        self.niri.row, self.niri.focus = 6, None
        self.opened(200)
        self.assertEqual(self.niri.names(), ["hands", "chat", None])
        self.assertEqual(self.niri.row, self.niri.rows[-1]["id"])

    def test_the_user_on_that_row_keeps_the_focus(self):
        self.opened(200)
        self.niri.row, self.niri.focus = 6, self.niri.windows[1]["id"]
        self.opened(201)
        self.assertEqual(self.niri.focus, self.niri.windows[1]["id"])

    def test_a_row_of_the_users_own_stays(self):
        self.niri.rows[0]["name"] = "Hands"
        place = self.opened(200)
        self.closed(place, 200)
        self.assertEqual(self.niri.names(), ["Hands", None])

    def test_the_mark_of_a_niri_before_this_one_does_nothing(self):
        with open(os.path.join(self.folder, "qwen-hands-workspace"),
                  "w") as f:
            f.write("5")
        self.niri.rows.insert(0, {"id": 9, "name": "hands"})
        place = self.opened(200)
        self.closed(place, 200)
        self.assertEqual(self.niri.names(), ["hands", "chat", None])

    def test_other_desktops_put_it_where_they_like(self):
        for outside, name in (({}, "hands"),
                              ({"NIRI_SOCKET": self.niri.path}, "")):
            place = qh_window.place(outside, name, None)
            self.assertIs(type(place), qh_window.Place)
            place.before(), place.opened(1), place.after()


class KdeTests(unittest.TestCase):
    """A pretended busctl notes what KWin would be asked for."""

    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.answers("""
[ "$6" = loadScript ] && cp "$8" "$XDG_RUNTIME_DIR/script"
echo "$6 $8 $9" >> "$XDG_RUNTIME_DIR/asked"
""")

    def answers(self, text):
        path = os.path.join(self.folder, "busctl")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + text)
        os.chmod(path, 0o755)

    def place(self, name="Hands", desktop="ubuntu:KDE"):
        return qh_window.place({
            "XDG_CURRENT_DESKTOP": desktop, "XDG_RUNTIME_DIR": self.folder,
            "PATH": self.folder + ":/usr/bin:/bin"}, name, None)

    def read(self, name):
        with open(os.path.join(self.folder, name)) as f:
            return f.read()

    def test_a_script_of_ours_is_in_kwin_only_while_it_opens(self):
        place = self.place()
        place.before()
        script = self.read("script")
        self.assertIn('resourceClass) !== "%s"' % qh_window.APP_ID, script)
        self.assertIn('=== "hands"', script)
        (load, path, name), start = map(
            str.split, self.read("asked").splitlines())
        self.assertEqual((load, start), ("loadScript", ["start"]))
        self.assertTrue(os.path.exists(path))  # KWin may not have read it yet
        place.opened(1), place.shown(), place.after()
        self.assertEqual(self.read("asked").splitlines()[2:],
                         ["unloadScript %s " % name])
        self.assertFalse(os.path.exists(path))

    def test_a_window_that_never_came(self):
        place = self.place()
        place.before(), place.after()
        self.assertIn("unloadScript", self.read("asked"))

    def test_it_opens_all_the_same_when_kwin_does_not_help(self):
        self.answers("echo no such service >&2; exit 1")
        log = tempfile.TemporaryFile()
        self.addCleanup(log.close)
        with mock.patch.object(qh_window, "WINDOW", shutil.which("true")):
            view = qh_window.View("wayland-1", "x", {}, self.place(), log)
        view.close()
        log.seek(0)
        self.assertIn(b"no such service", log.read())
        with mock.patch.object(
                qh_window.subprocess, "run",
                side_effect=subprocess.TimeoutExpired("busctl", 5)):
            place = self.place()
            view._try(place.before), view._try(place.after)
        log.seek(0)
        self.assertIn(b"KWin does not answer", log.read())

    def test_only_on_kde_and_with_a_name(self):
        self.assertIs(type(self.place()), qh_window.Kde)
        for more in {"desktop": "GNOME"}, {"name": ""}:
            self.assertIs(type(self.place(**more)), qh_window.Place)

    def test_the_place_hears_of_the_first_picture_once(self):
        place, (out, into) = mock.Mock(), os.pipe()
        with mock.patch.object(qh_window.subprocess, "Popen"):
            view = qh_window.View("wayland-1", "x", {}, place, io.BytesIO())
        view.it.stdout = open(out, "rb", 0)
        self.addCleanup(view.it.stdout.close)
        for line in b"area\t9\t9\n", b"shown\t9\t9\n", b"shown\t8\t8\n":
            os.write(into, line)
            view.read()
            self.assertEqual(view.seen, not line.startswith(b"area"))
        os.close(into)
        self.assertTrue(until(lambda: place.shown.called))
        time.sleep(0.05)
        place.shown.assert_called_once_with()


# --------------------------------------------------------------------------
# the server inside, and its line to the keeper
# --------------------------------------------------------------------------

class LinkTests(unittest.TestCase):
    """The keeper is a pretend one, and so are the hands."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        door = socket.socket(socket.AF_UNIX)
        door.bind(os.path.join(self.folder, "desk"))
        door.listen(1)
        self.ctx = q.make_context(os.path.join(self.folder, "hands.log"))
        self.ctx["queue"] = queue.Queue()
        self.addCleanup(q._cue.update, dict(q._cue, over=False))

        def answer():
            self.keeper, _ = door.accept()
            self.heard = self.keeper.makefile()
            self.said = [json.loads(self.heard.readline())]
            self.tell(mouse="ai", x=":77")
        meeting = threading.Thread(target=answer)
        meeting.start()
        with mock.patch.dict(os.environ):
            self.link = self.ctx["_link"] = qh_window.Link(
                q, self.ctx, os.path.join(self.folder, "desk"))
            meeting.join()
            self.display = os.environ["DISPLAY"]
        door.close()
        self.addCleanup(self.keeper.close)
        self.addCleanup(self.link.sock.close)

    def tell(self, **what):
        self.keeper.sendall(json.dumps(what).encode() + b"\n")

    def hears(self):
        return json.loads(self.heard.readline())

    def call(self, name, **args):
        return qh_window.answer(self.ctx, name, args)

    def take(self):
        self.tell(mouse="user")
        self.assertEqual(self.hears(), {"free": True})

    def give(self, seconds=3):
        self.tell(mouse="ai", after=seconds)
        self.assertTrue(self.link.free.wait(5))

    def test_it_reports_and_learns_the_x_display(self):
        self.assertEqual(self.said[0]["as"], "hands")
        self.assertEqual(self.display, ":77")
        self.assertIsNone(self.call("click", x=1, y=1))

    def test_nothing_is_done_while_the_user_has_the_mouse(self):
        self.take()
        self.assertTrue(self.ctx["stopped"])
        result = self.call("click", x=1, y=1)
        self.assertTrue(result["isError"])
        self.assertTrue(text_of(result).startswith(q.STOP_MESSAGE))
        self.assertIsNone(self.call("windows"))

    def test_a_look_waits_for_the_mouse_and_shows_the_change(self):
        self.take()
        timer = threading.Timer(0.3, self.give, [75])
        timer.start()
        start = time.monotonic()
        result = self.call("look")
        self.assertGreater(time.monotonic() - start, 0.25)
        self.assertIn("for 1 min 15 s and has given them back",
                      text_of(result))
        self.assertIn("image", [c["type"] for c in result["content"]])
        self.assertFalse(self.ctx["stopped"])
        self.assertIsNone(self.call("look"))  # said once

    def test_the_first_action_afterwards_is_not_done(self):
        self.take()
        self.give()
        result = self.call("click", x=1, y=1)
        self.assertIn("nothing was done", text_of(result))
        self.assertIsNone(self.call("click", x=1, y=1))

    def test_what_the_user_says_afterwards_is_done(self):
        """The voice (qh_voice): they know what the screen looks like now. The
        AI still hears with its next call that they had the mouse."""
        import qh_voice
        self.take()
        self.give()
        done = []
        with mock.patch.dict(q.TOOL_FUNCS, press=lambda args, ctx: done.append(
                args["keys"]) or {"content": []}):
            hands = qh_voice.Hands(q, self.ctx, queue.Queue())
            self.assertTrue(hands._call("press", keys="F5")[0])
        self.assertEqual(done, ["F5"])
        self.assertIn("nothing was done", text_of(self.call("click", x=1,
                                                            y=1)))

    def test_an_interrupted_plan_does_not_go_on_when_they_give_it_back(self):
        """Even when they were quicker than the step that was running."""
        begun, done = threading.Event(), []

        def slow(args, ctx):
            begun.set()
            time.sleep(1.5)  # it reads the words of a large window, maybe
            return {"content": []}
        answers = []

        def work():
            with mock.patch.dict(q._cue, running=1):  # the fake mode does
                answers.append(q.handle(                    # not count it
                    {"id": 1, "method": "tools/call", "params": {
                        "name": "run_actions", "arguments": {"actions": [
                            {"tool": "press", "args": {"key": "a"}},
                            {"tool": "move", "args": {"x": 5, "y": 5}}]}}},
                    self.ctx))
        with mock.patch.dict(q.TOOL_FUNCS, press=slow, move=lambda *_: done
                             .append("moved") or {"content": []}):
            plan = threading.Thread(target=work)
            plan.start()
            begun.wait(5)
            self.take()
            self.give(1)
            plan.join()
        self.assertEqual(done, [])
        self.assertTrue(text_of(answers[0]["result"]).startswith(
            q.STOP_MESSAGE.split(".")[0]), answers)
        self.assertIn("nothing was done", text_of(self.call("click", x=1, y=1)))

    def test_a_server_that_starts_after_it_learns_it_too(self):
        self.tell(mouse="ai", after=4, x=":77")
        self.assertTrue(until(lambda: self.link.had))
        self.assertIn("for 4.0 s", text_of(self.call("press", key="a")))
        self.assertEqual(self.hears(), {"told": True})
        self.assertIsNone(self.call("press", key="a"))

    def test_a_look_in_vain_ends_the_turn_at_last(self):
        self.take()
        with mock.patch.object(qh_window, "PATIENCE_S", (("", 0.05),)):
            told = [text_of(self.call("look")) for _ in range(3)]
        self.assertEqual([qh_window.AGAIN in t for t in told],
                         [True, True, False])
        self.assertIn("End your turn now", told[2])

    def test_a_look_makes_room_for_the_next_call(self):
        self.take()
        self.ctx["queue"].put(("msg", {"method": "ping"}))
        threading.Timer(0.4, self.ctx["queue"].put, [
            ("msg", {"method": "tools/call"})]).start()
        start = time.monotonic()
        self.assertIn(qh_window.AGAIN, text_of(self.call("look")))
        self.assertGreater(time.monotonic() - start, 0.35)

    def test_a_new_turn_asks_whether_it_may_go_on(self):
        self.take()
        q._cue["over"] = True  # the AI's app: its turn is over
        thread = threading.Timer(0.1, self.give)
        thread.start()
        result = self.call("click", x=1, y=1)
        self.assertEqual(self.hears(), {"may": "go on"})
        self.assertIn("nothing was done", text_of(result))

    def app_says(self, **event):
        """Claude Code's hooks are calls of a tool."""
        said = self.ctx["send"] = mock.Mock()
        line = json.dumps({"id": 7, "method": "tools/call", "params": {
            "name": "hook", "arguments": event}})
        with mock.patch.object(sys, "stdin", io.StringIO(line)):
            q._reader(self.ctx, self.ctx["queue"], threading.Lock())
        said.assert_called_once()  # at once: the app waits for it

    def test_the_apps_word_that_the_turn_is_over(self):
        for event in "stop", "interrupt":
            with mock.patch.dict(q._cue, running=0, over=False):
                self.app_says(event=event)
                self.assertTrue(q._cue["over"], event)
        with mock.patch.dict(q._cue, running=1, over=False):
            self.app_says(event="stop")  # a call goes on in the background
            self.assertFalse(q._cue["over"])

    def test_a_proven_task_is_over_too(self):
        with mock.patch.dict(q._cue, running=0, over=False), \
                mock.patch.object(q, "proof_start"), \
                mock.patch.object(q, "proven", lambda *_: True):
            told = q.tool_run_actions({"actions": [
                {"tool": "move", "args": {"x": 5, "y": 5}}], "finish": {
                    "when": "Saved", "say": "It is saved."}}, self.ctx)
            self.assertIn(q.TASK_DONE, text_of(told))
            self.assertTrue(q._cue["over"])

    def test_a_plan_that_opens_an_app_is_proven_as_well(self):
        """The window's id is for the AI when it goes on, and nothing odd
        that it has to check."""
        opened = {"content": [{"type": "text", "text": "started: kcalc; its "
                               "window is 7 'KCalc' (kcalc)."}]}
        plan = {"actions": [
            {"tool": "open_app", "args": {"command": "kcalc"}},
            {"tool": "move", "args": {"x": 5, "y": 5}}],
            "finish": {"when": "KCalc", "say": "It is open."}}
        for proof in (True, False):
            with mock.patch.dict(q._cue, running=0, over=False), \
                    mock.patch.dict(q.TOOL_FUNCS,
                                    open_app=lambda args, ctx: opened), \
                    mock.patch.object(q, "proof_start"), \
                    mock.patch.object(q, "settle"), \
                    mock.patch.object(q, "proven", lambda *_: proof):
                text = text_of(q.tool_run_actions(
                    dict(plan, look_after=False), self.ctx))
            self.assertEqual(q.TASK_DONE in text, proof, text)
            self.assertEqual("its window is 7" in text, not proof, text)

    def test_a_desktop_that_has_ended_says_so(self):
        self.keeper.shutdown(socket.SHUT_RDWR)
        self.assertTrue(until(lambda: self.link.ended))
        for name in ("look", "click", "windows"):
            self.assertIn("has ended", text_of(self.call(name)))

    def test_the_first_words_fit_a_hidden_desktop(self):
        def first_words(ctx):
            with mock.patch.dict(os.environ, QWEN_HANDS_PAUSE="0"), \
                    mock.patch.object(q, "STOP_AFTER_S", 0):
                return q.handle({"jsonrpc": "2.0", "id": 1, "params": {},
                                 "method": "initialize"},
                                ctx)["result"]["instructions"]
        real, told = first_words({}), first_words(self.ctx)
        for word in ("real mouse", "dark strip", "moving the mouse"):
            self.assertIn(word, real)
            self.assertNotIn(word, told)
        self.assertIn("in a hidden desktop", told)
        self.assertIn("takes over there by pressing Esc twice.", told)
        self.assertNotIn("  ", told)

    def test_no_banner_covers_the_screen_in_there(self):
        """The line is in the user's window: words at the top centre are read
        like all others, and a change there counts."""
        ctx = {"fake": None, "capture": mock.Mock(),
               "screen": types.SimpleNamespace(width=1600, height=1000)}
        a = np.full((1000, 1600, 3), 200, np.uint8)
        with mock.patch.object(q, "_popup", qh_window.line_popup(
                q, self.link)), mock.patch.dict(q._cue, state="busy"):
            self.assertIs(q.without_banner(ctx, a, 0, 0, 1.0), a)
            tiles = q._tile_rects((0, 0, 1600, 1000), 1600, 1000, 1600)
            self.assertEqual(sum((x1 - x0) * (y1 - y0)
                                 for x0, y0, x1, y1 in tiles), 1600 * 1000)
            q._wait_for_change(ctx, (0, 0, 1600, 1000), 0.1)
        ctx["capture"].wait.assert_called_with(0, 0, 1600, 1000, 100)

    def test_every_ai_app_gets_its_patience(self):
        for name in ("claude-code", "codex", "", "qwen-code", "??"):
            next(s for key, s in qh_window.PATIENCE_S if key in name)
        self.assertEqual(qh_window.client_name(
            {"clientInfo": {"name": "Claude-Code"}}), "claude-code")
        for odd in (None, {}, {"clientInfo": "x"}, {"clientInfo": {}}):
            self.assertEqual(qh_window.client_name(odd), "")


# --------------------------------------------------------------------------
# all of it, in a desktop that plays the user's
# --------------------------------------------------------------------------

NOTE = """
import sys
from PySide6 import QtCore, QtWidgets
log = open(sys.argv[1], "a", buffering=1)
class Note(QtWidgets.QPlainTextEdit):
    def mousePressEvent(self, event):
        print("click", file=log)
        super().mousePressEvent(event)
    def closeEvent(self, event):
        print("asked", file=log)
        if self.toPlainText():
            box = QtWidgets.QMessageBox(self)
            box.setText("Save it?")
            box.addButton("Save", QtWidgets.QMessageBox.AcceptRole)
            box.exec()
            print("saved", file=log)
app = QtWidgets.QApplication(sys.argv[:1])
note = Note()
note.setWindowTitle("Note")
note.textChanged.connect(lambda: print("text " + note.toPlainText(), file=log))
note.show()
app.exec()
print("ended", file=log)
"""


def can():
    if not (shutil.which("sway") and shutil.which("dbus-daemon") and
            os.access(qh_hidden.SEAT, os.X_OK) and
            os.access(qh_window.WINDOW, os.X_OK)):
        return False
    try:
        import PySide6.QtWidgets  # noqa: F401
    except ImportError:
        return False
    return True


@unittest.skipUnless(can(), "needs sway, PySide6 and hidden/build.sh")
class DesktopTests(unittest.TestCase):
    def test_in_a_desktop_that_plays_the_users(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("QWEN_HANDS")}
        p = subprocess.run(
            [sys.executable, qh_hidden.__file__, sys.executable, "-m",
             "unittest", "test_window.InsideTests"], cwd=HERE,
            env=dict(env, **{INSIDE: "1"}), capture_output=True, text=True,
            timeout=150)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


@unittest.skipUnless(os.environ.get(INSIDE), "runs in DesktopTests")
class InsideTests(unittest.TestCase):
    def setUp(self):
        self.assertIn(qh_hidden.PREFIX, os.environ["XDG_RUNTIME_DIR"])
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.log = os.path.join(self.folder, "log")
        self.note = os.path.join(self.folder, "note.py")
        with open(self.note, "w") as f:
            f.write(NOTE)
        open(self.log, "w").close()
        self.env = {k: v for k, v in os.environ.items()
                    if k not in (INSIDE, "QWEN_HANDS_DESK", "QWEN_HANDS_SEAT",
                                 "QWEN_HANDS_NO_CUE")}
        for name in ("BOOKS", "LOOKS", "PREPARED"):  # not the user's own
            self.env["QWEN_HANDS_" + name] = os.path.join(self.folder, name)
        self.user = qh_hidden.Seat((1600, 1000))
        self.addCleanup(self.user.close)

    # -- the user ------------------------------------------------------------

    def press(self, *keys):
        for key in keys:
            for value in (1, 0):
                self.user.write(1, key, value)
                self.user.syn()

    def point(self, x, y, click=False):
        self.user.write(3, 0, x)
        self.user.write(3, 1, y)
        self.user.syn()
        for value in (1, 0) if click else ():
            self.user.write(1, 0x110, value)
            self.user.syn()

    def said(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def note_says(self, last):
        until(lambda: self.said()[-1:] == [last])
        self.assertEqual(self.said()[-1:], [last], self.said())

    def windows(self):
        out = []

        def walk(node, row=None):
            row = node["name"] if node.get("type") == "workspace" else row
            if node.get("app_id") == qh_window.APP_ID:
                out.append((node["name"], row, node["focused"]))
                self.pid = node["pid"]
            for n in node["nodes"] + node["floating_nodes"]:
                walk(n, row)
        with qh_window.Ipc(os.environ["SWAYSOCK"]) as sway:
            walk(sway.ask(sway.TREE))
        return out

    def do(self, command):
        with qh_window.Ipc(os.environ["SWAYSOCK"]) as sway:
            sway.do(command)

    def to_the_window(self):
        self.do('workspace "hands"')
        self.do('[app_id="qwen-hands"] focus')

    def play(self, *keys):
        """The user takes over, presses these and gives it back."""
        self.to_the_window()
        self.press(ESC, ESC)
        time.sleep(0.3)
        self.press(*keys)
        self.press(RIGHT_CTRL)
        time.sleep(0.1)

    def cli(self, *args):
        p = subprocess.run([sys.executable, qh_hidden.__file__] + list(args),
                           env=self.env, capture_output=True, text=True,
                           timeout=30)
        return p.returncode, p.stdout + p.stderr

    # -- the AI --------------------------------------------------------------

    def serve(self, **more):
        self.server = subprocess.Popen(
            [sys.executable, qh_hidden.__file__], env=dict(self.env, **more),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self.server.stdout.close)
        self.addCleanup(self.server.wait, 10)
        self.addCleanup(self.server.stdin.close)
        self.n = 0
        return self.ask("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "claude", "version": "1"}})

    def begin(self, method, params):
        self.n += 1
        self.server.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": self.n, "method": method,
            "params": params}) + "\n")
        self.server.stdin.flush()

    def answer(self):
        return json.loads(self.server.stdout.readline())["result"]

    def ask(self, method, params):
        self.begin(method, params)
        return self.answer()

    def call(self, name, **args):
        return text_of(self.ask("tools/call", {"name": name,
                                               "arguments": args}))

    # -- the tests -----------------------------------------------------------

    def test_watch_take_over_and_give_back(self):
        hello = self.serve(QWEN_HANDS_HIDDEN_VIEW="1")["instructions"]
        for word in ("real mouse", "dark strip", "moving the mouse"):
            self.assertNotIn(word, hello)
        self.assertIn("in a hidden desktop", hello)
        self.do("workspace 1")
        self.call("open_app", command="%s %s %s" % (sys.executable, self.note,
                                                    self.log))
        self.assertTrue(until(self.windows))
        self.assertEqual(self.windows(), [("Note - qwen-hands", "hands",
                                           False)])
        self.call("click", points=[[640, 400]])
        self.call("type_text", text="ab")
        self.assertTrue(until(lambda: "text ab" in self.said()))
        # they only watch: neither their mouse nor a key gets in there
        self.to_the_window()
        self.point(300, 300, click=True)
        self.press(KEY_A, KEY_B, ESC)
        self.call("type_text", text="c")
        self.note_says("text abc")
        # Esc twice in the middle of a plan
        self.begin("tools/call", {"name": "run_actions", "arguments": {
            "actions": [{"tool": "wait", "args": {"ms": 400}}] * 30}})
        time.sleep(0.6)
        self.press(ESC, ESC)
        start = time.monotonic()
        self.assertIn("The user took over: they pressed Esc twice",
                      text_of(self.answer()))
        self.assertLess(time.monotonic() - start, 1)
        time.sleep(0.3)  # nobody is faster
        self.press(KEY_A)
        self.note_says("text abca")
        self.assertIn("The user took over", self.call("type_text", text="NO"))
        self.begin("tools/call", {"name": "look", "arguments": {}})
        time.sleep(0.3)
        self.assertTrue(self.windows())
        os.kill(self.pid, signal.SIGSTOP)  # it is slow, and hears all at once
        self.press(KEY_B, RIGHT_CTRL, KEY_A)  # the last one is for nobody
        os.kill(self.pid, signal.SIGCONT)
        self.assertIn("has given them back", text_of(self.answer()))
        self.call("type_text", text="d")
        self.note_says("text abcabd")
        # closing the window does not stop the AI, and `show` brings it back
        self.do('[app_id="qwen-hands"] kill')
        self.assertTrue(until(lambda: not self.windows()))
        self.call("type_text", text="e")
        self.note_says("text abcabde")
        self.assertEqual(self.cli("show")[0], 0)
        self.assertTrue(until(self.windows))
        # the end of the server: the note asks, and the user answers
        self.server.stdin.close()
        self.assertTrue(until(lambda: "asked" in self.said()))
        self.assertTrue(until(self.windows))
        self.to_the_window()
        self.press(ESC, ESC)
        time.sleep(0.3)
        self.press(28)
        self.assertTrue(until(lambda: self.said()[-2:] == ["saved", "ended"]))
        self.assertTrue(until(lambda: not self.windows()))

    def test_a_mouse_and_a_keyboard_that_are_plugged_in_again(self):
        self.serve(QWEN_HANDS_HIDDEN_VIEW="1")
        self.call("open_app", command="%s %s %s" % (sys.executable, self.note,
                                                    self.log))
        self.assertTrue(until(self.windows))
        self.to_the_window()
        for time_ in range(2):
            self.user.close()  # this desktop has no other ones
            time.sleep(0.3)
            self.user = qh_hidden.Seat((1600, 1000))
            time.sleep(0.3)
            self.press(ESC, ESC)
            time.sleep(0.3)
            self.assertIn("The user took over",
                          self.call("press", keys="F5"))
            self.press(KEY_A)
            self.note_says("text " + "a" * (time_ + 1))
            self.point(700, 500, click=True)
            self.note_says("click")
            self.press(RIGHT_CTRL)
            time.sleep(0.2)
            self.assertIn("given them back", self.call("look"))
        self.call("press", keys="ctrl+a")
        self.call("press", keys="Delete")
        self.note_says("text ")  # it need not ask as it closes
        self.server.stdin.close()
        self.assertTrue(until(lambda: not self.windows()))

    def test_a_user_with_another_keyboard_layout(self):
        """What they typed in there does not change what the AI's keys mean."""
        self.serve(QWEN_HANDS_HIDDEN_VIEW="1")
        self.call("open_app", command="%s %s %s" % (sys.executable, self.note,
                                                    self.log))
        self.assertTrue(until(self.windows))
        self.user.close()
        with mock.patch.dict(os.environ, XKB_DEFAULT_LAYOUT="es"):
            self.user = qh_hidden.Seat((1600, 1000))
        time.sleep(0.3)
        self.play(39)  # the key right of the L
        self.note_says("text \u00f1")
        self.assertIn("given them back", self.call("look"))
        self.call("press", keys="ctrl+a")
        self.call("press", keys="Delete")
        self.call("type_text", text="a;b:c/d?e'f-g_h=i(j)\"")
        self.note_says("text a;b:c/d?e'f-g_h=i(j)\"")
        self.call("press", keys="ctrl+a")
        self.call("press", keys="Delete")
        self.note_says("text ")
        self.server.stdin.close()
        self.assertTrue(until(lambda: not self.windows()))

    def test_open_list_and_close(self):
        code, told = self.cli("open", "--name", "notes", "--size", "800x600",
                              sys.executable, self.note, self.log)
        self.assertEqual(code, 0, told)
        self.assertTrue(until(self.windows))
        code, told = self.cli("list")
        self.assertEqual(told.split()[:4], ["notes", "800x600", "no", "AI"])
        self.play(KEY_A)  # no AI has seen it yet: none has to know
        # an AI finds it by its name, and leaves it as it is
        self.serve(QWEN_HANDS_HIDDEN_NAME="Notes")
        self.call("click", points=[[400, 300]])
        self.call("type_text", text="x")
        self.assertTrue(until(lambda: "text ax" in self.said()))
        self.server.stdin.close()
        self.server.wait(10)
        # it comes back, and its picture is an old one
        self.play(KEY_B)
        self.serve(QWEN_HANDS_HIDDEN_NAME="notes")
        self.assertIn("nothing was done", self.call("type_text", text="NO"))
        self.call("type_text", text="y")
        self.note_says("text axby")
        self.server.stdin.close()
        self.server.wait(10)
        code, told = self.cli("close", "notes")
        self.assertEqual(code, 1, told)
        self.assertIn("It is still open", told)
        self.assertIn("asked", self.said())
        self.assertNotIn("saved", self.said())
        self.assertEqual(self.cli("close", "--now", "notes")[0], 0)
        self.assertIn("no hidden desktop", self.cli("list")[1])
        self.assertEqual(self.windows(), [])

    def test_those_who_come_at_once_meet_in_one_desktop(self):
        """As when a terminal opens all its tabs again."""
        crowd = [subprocess.Popen(
            [sys.executable, qh_hidden.__file__, "sleep", "4"],
            env=dict(self.env, QWEN_HANDS_HIDDEN_NAME="one"))
            for _ in range(5)]
        time.sleep(3)
        told = self.cli("list")[1]
        for p in crowd:
            p.wait(20)
        self.assertEqual(told.count("1600x1000"), 1, told)

    def test_nothing_outlives_the_keeper(self):
        self.serve()
        self.call("open_app", command="%s %s %s" % (sys.executable, self.note,
                                                    self.log))
        inside, = [d for d in os.listdir(os.environ["XDG_RUNTIME_DIR"])
                   if d.startswith(qh_hidden.PREFIX)]
        inside = os.path.join(os.environ["XDG_RUNTIME_DIR"], inside)

        def theirs():
            found = subprocess.run(["pgrep", "-f", inside], text=True,
                                   capture_output=True).stdout.split()
            return [int(pid) for pid in found]
        self.assertTrue(theirs())
        them = qh_hidden.processes()
        shell = next(p for p in theirs() if them[p][0] not in theirs())
        os.kill(them[shell][0], signal.SIGKILL)
        self.assertTrue(until(lambda: not theirs()))
        self.assertIn("has ended", self.call("look"))
        self.cli("list")
        self.assertFalse(os.path.exists(inside))


if __name__ == "__main__":
    unittest.main()
