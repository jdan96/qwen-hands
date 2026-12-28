"""Words on the desktop itself (KDE's widgets), with a window in front that is
not the place to look in: the chat, one on another screen, or one beside them.
The server's real-mode code on a pretend KWin with two screens."""

import json
import os
import tempfile
import time
import types
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None
import qh_desktop
import qh_pages
import qwen_hands as q
from test_words import piece

CHAT, APP = 1, 2  # the programs


def window(name, pid, x, y, w, h, bar=0, shown=True):
    """`bar`: so tall a title bar is above it."""
    return {"id": name, "title": name, "app": "org.example." + name,
            "pid": pid, "desktop": 1, "x": x, "y": y, "w": w, "h": h,
            "shown": shown, "frame": [x, y - bar, w, h + bar]}


CHAT_AWAY = window("chat", CHAT, 2000, 50, 900, 900)
CHAT_HERE = window("chat", CHAT, 0, 30, 900, 1050, bar=30)
FILM = window("film", APP, 1920, 0, 1920, 1080)
SHOP = window("shop", APP, 1000, 500, 800, 500)


@unittest.skipIf(np is None, "needs numpy")
class Desk(unittest.TestCase):
    """Two screens; the AI's is the left one. Words are drawn as marks, and
    the pretend reader reads them."""

    def desk(self, windows, active, *labels):
        """labels: (words, x, y)"""
        self.windows, self.active = list(windows), active
        self.names = [text for text, _, _ in labels]
        a = np.full((1080, 1920, 3), 60, np.uint8)
        for n, (text, x, y) in enumerate(labels):
            a[y:y + 14:2, x:x + 8 * len(text)] = 230
            a[y, x] = (1, n, 77)
        self.picture = a
        kde = qh_desktop.KDE(runner=lambda argv, **k: "", helper=self)
        for name, value in (
                ("desktop", lambda: kde),
                ("parent_pids", lambda: {CHAT}),
                ("cue", mock.Mock()), ("cue_key", mock.Mock()),
                ("show_found", mock.Mock()),
                ("_wait_for_change", lambda ctx, rect, s: time.sleep(s)),
                ("capture", lambda ctx, x, y, w, h, side=None:
                 kde.capture(x, y, w, h))):
            patch = mock.patch.object(q, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.kde, self.screens = kde, [
            {"name": "A", "x": 0, "y": 0, "w": 1920, "h": 1080},
            {"name": "B", "x": 1920, "y": 0, "w": 1920, "h": 1080}]
        patch = mock.patch.dict(os.environ, {"QWEN_HANDS_SCREEN": ""})
        patch.start()
        self.addCleanup(patch.stop)
        self.ctx = {"fake": None, "screen": q.Screen(None), "speed": "instant",
                    "pointer": mock.Mock()}
        self.ctx["map"] = q.Map(self.ctx["screen"], None)
        q.finder(self.ctx).reader = self

    # KWin
    def script(self, path):
        return json.dumps({
            "active": self.active, "desk": self.active == "desk",
            "menu": self.active == "menu",
            "cursor": [5, 5], "windows": self.windows,
            "screens": self.screens})

    def grab(self, x, y, w, h):
        return w, h, self.picture[y:y + h, x:x + w].tobytes()

    # the text reader
    def read(self, rgb, scale=1.0, stop=None):
        ys, xs = np.nonzero((rgb[..., 0] == 1) & (rgb[..., 2] == 77))
        return [piece(self.names[rgb[y, x, 1]], int(x), int(y))
                for y, x in zip(ys, xs)]

    def find(self, text, **more):
        """(x of what was found or None, why not)."""
        found, error = q.target_by_words(
            dict({"text": text, "wait_ms": 300}, **more), self.ctx)
        return found and found.x, q._text_of(error) if error else ""


class DesktopWordsTests(Desk):
    def test_the_focus_is_on_the_other_screen(self):
        for windows, active in (([CHAT_AWAY], "chat"), ([FILM], "film")):
            self.desk(windows, active, ("Rain", 1200, 300))
            x, why = self.find("Rain")
            self.assertTrue(x, why)

    def test_the_chat_beside_it_shows_the_same_words(self):
        self.desk([CHAT_HERE], "chat", ("Rain", 1200, 300), ("Rain", 100, 300))
        self.assertGreater(self.find("Rain")[0] or 0, 1190)
        self.desk([CHAT_HERE], "chat", ("Rain", 100, 300), ("Wind", 100, 8))
        for word in ("Rain", "Wind"):  # "Wind" is in its title bar
            x, why = self.find(word)
            self.assertIsNone(x)
            self.assertIn("chats with you", why)

    def test_the_words_of_a_window_still_need_its_focus(self):
        for front, say in ((CHAT_AWAY, "chats with you"),
                           (FILM, "on another screen")):
            self.desk([SHOP, front], front["id"], ("Pay", 1100, 600))
            x, why = self.find("Pay")
            self.assertIsNone(x)
            self.assertIn("Only the desktop was searched", why)
            self.assertIn(say, why)

    def test_a_window_that_does_not_show_covers_nothing(self):
        self.desk([dict(SHOP, shown=False), FILM], "film", ("Pay", 1100, 600))
        self.assertTrue(self.find("Pay")[0])

    def test_beside_the_window_in_front(self):
        self.desk([SHOP], "shop", ("Rain", 200, 300), ("Pay", 1100, 600))
        self.assertLess(self.find("Rain")[0], 400)
        self.assertIn("on the desktop", self.ctx["_notes"][0])
        self.assertGreater(self.find("Pay")[0], 1000)  # as ever
        self.assertEqual(len(self.ctx["_notes"]), 1)

    def test_the_window_in_front_comes_first(self):
        self.desk([SHOP], "shop", ("Pay", 200, 300), ("Pay", 1100, 600))
        self.assertGreater(self.find("Pay")[0], 1000)
        # it is there, but not clear which: no reason to look elsewhere
        self.desk([SHOP], "shop", ("Pay", 200, 300), ("Pay", 1100, 600),
                  ("Pay", 1100, 700))
        self.assertIn("2 times", self.find("Pay")[1])

    def test_not_while_the_plan_is_in_an_app_or_one_opens(self):
        for windows, front in (([CHAT_AWAY], "chat"), ([SHOP], "shop")):
            for state in ({"_opening": time.monotonic()},
                          {"_words_app": (APP, "org.example.shop")}):
                self.desk(windows, front, ("Save", 200, 300))
                self.ctx.update(state)
                self.assertIsNone(self.find("Save")[0], (front, state))

    def test_not_after_a_click_that_may_open_an_app(self):
        """On a task bar, say: an icon on the desktop can have the name that
        is meant in the app."""
        self.desk([CHAT_AWAY], "chat", ("Music", 200, 300))
        r = q.tool_click({"points": [[5, 700]], "look_after": False}, self.ctx)
        self.assertIn("clicked", q._text_of(r))
        self.assertIsNone(self.find("Music")[0])

    def test_no_field(self):
        """If the click did not take the keyboard, the text would go to the
        window in front, in place of what that has."""
        for windows, front in (([CHAT_AWAY], "chat"), ([SHOP], "shop")):
            self.desk(windows, front, ("City", 200, 300))
            found, error = q.target_by_words({"field": "City",
                                              "wait_ms": 200}, self.ctx)
            self.assertIsNone(found)
            self.assertNotIn("no field", q._text_of(error))
            step = {"tool": "click", "args": {}, "words": "City",
                    "is_field": True, "spots": [{"x": 200, "y": 300}]}
            self.ctx["_field"] = False  # from the call before
            with mock.patch.object(q, "wait_for_app", return_value=None), \
                    mock.patch.object(q.qh_target, "WAIT_S", 0.2):
                self.assertNotIn("no field", q.replay_step(self.ctx, step))

    def test_other_desktops_do_as_before(self):
        self.desk([CHAT_HERE], "chat", ("Rain", 1200, 300))
        with mock.patch.object(q, "desktop", return_value=types.SimpleNamespace(
                name="sway")), self.assertRaisesRegex(
                    q.qh_target.NotHere, "why"):
            q.bare_desktop(self.ctx, {"id": 1}, "why")

    def test_a_widget_has_the_focus(self):
        """The chat beside it is no place to look; a launcher over it is."""
        self.desk([CHAT_HERE], "desk", ("Rain", 100, 300))
        x, why = self.find("Rain")
        self.assertIsNone(x)
        self.assertIn("was left out", why)
        self.desk([CHAT_HERE], "desk", ("Rain", 100, 300), ("Rain", 1300, 300))
        self.assertGreater(self.find("Rain")[0], 1290)
        self.desk([CHAT_HERE], None, ("Files", 100, 300))  # a launcher
        self.assertLess(self.find("Files")[0], 900)
        self.desk([CHAT_HERE, SHOP], "desk", ("Pay", 1100, 600))
        self.assertTrue(self.find("Pay")[0])  # another window: as before


class FormTests(Desk):
    """fill() and the maps of the programs' pages: both are about a window,
    and never take the desktop for one."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(q, "BOOKS", folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = folder.name

    def test_no_form_on_the_desktop(self):
        for windows, front, say in (
                ([CHAT_AWAY], "chat", "chats with you"),
                ([FILM], "film", "on another screen")):
            self.desk(windows, front, ("City", 200, 300))
            self.ctx["_field"] = False  # from the call before
            self.ctx["_ahead"] = []     # a step of a plan
            r = q.tool_fill({"values": {"City": "Lima"}}, self.ctx)
            self.assertTrue(r["isError"])
            self.assertIn(say, q._text_of(r))
            self.assertEqual(self.ctx["pointer"].mock_calls, [])

    def test_the_desktop_is_no_page_of_a_program(self):
        """A click on a widget, while a film runs on the other screen."""
        self.desk([FILM], "film", ("Rain", 1200, 300))
        found, error = q.target_by_words({"text": "Rain", "wait_ms": 300},
                                         self.ctx)
        self.assertTrue(found, error)
        f = q.finder(self.ctx)
        f.note((int(found.x), int(found.y)), found)
        maps = qh_pages.Maps(q, self.folder)
        maps.clicked(self.ctx, ["Rain"])
        self.assertEqual(maps.trail, [])
        with mock.patch.object(q, "guide", return_value=None):
            self.assertEqual(maps.words(self.ctx, True), "")

    def test_the_chat_has_no_map(self):
        self.desk([CHAT_AWAY], "chat", ("Rain", 1200, 300))
        self.assertIsNone(qh_pages.Maps(q, self.folder).of(self.ctx))


class CameInFrontTests(Desk):
    """A click on a widget by its words, and what comes up on the way."""

    def click(self, active, comes_up):
        self.desk([CHAT_AWAY, dict(SHOP, x=100, y=100)], active,
                  ("Rain", 1200, 300))

        def glide(x, y, seconds):
            self.active = comes_up or active
        self.ctx["pointer"].glide.side_effect = glide
        r = q.tool_click({"text": "Rain", "look_after": False}, self.ctx)
        return self.ctx["pointer"].press.call_count, q._text_of(r)

    def test_nothing_does(self):
        for active in (None, "chat", "shop"):
            presses, text = self.click(active, None)
            self.assertEqual(presses, 1, text)

    def test_a_window_without_the_focus_does(self):
        self.desk([CHAT_AWAY], "chat", ("Rain", 1200, 300))
        self.ctx["pointer"].glide.side_effect = lambda x, y, s: \
            self.windows.append(dict(SHOP, y=200))
        r = q.tool_click({"text": "Rain", "look_after": False}, self.ctx)
        self.ctx["pointer"].press.assert_not_called()
        self.assertIn("nothing was clicked", q._text_of(r))

    def test_a_window_does(self):
        """With no window in front before, as after a click on a widget, it
        got the click."""
        for active in (None, "chat"):
            presses, text = self.click(active, "shop")
            self.assertEqual(presses, 0)
            self.assertIn("'shop' came in front", text)


class ScreensChangeTests(Desk):
    """A monitor goes off while the AI is at work. The server reads the
    screens every 5 s; a click before that would go by the old ones, and the
    desktop would put it somewhere else."""

    def setUp(self):
        self.desk([SHOP], "shop", ("Pay", 1100, 600))
        self.ctx["screen"].ensure()
        self.kde._query()

    def test_in_the_middle_of_a_call_nothing_is_pressed(self):
        q.may_act(self.ctx)
        del self.screens[1]
        self.kde.windows()  # as every look for words and each click does
        with self.assertRaisesRegex(q.Stopped, "screens changed.*look again"):
            q.may_act(self.ctx)
        self.assertEqual(self.ctx["screen"].layout, (1920, 1080))
        q.may_act(self.ctx)  # told once

    def test_the_next_call_knows(self):
        self.assertIsNone(q.screens_changed(self.ctx))
        self.screens[0]["w"] = 1600
        self.assertIsNone(q.screens_changed(self.ctx))  # nobody asked KWin
        self.kde.windows()
        self.assertIn("now 1600x1080", q.screens_changed(self.ctx))
        self.assertIsNone(q.screens_changed(self.ctx))

    def test_one_that_changes_nothing_here_is_no_reason_to_stop(self):
        self.screens[1]["name"] = "C"
        self.kde.windows()
        q.may_act(self.ctx)
        self.assertFalse(self.kde.changed)


class NextWordsTests(Desk):
    """After a click on a widget the desktop has the focus (or nothing has):
    the shop is no longer left out of the picture. That is not what the click
    did."""

    def clicks(self, *words):
        """(the places of the clicks, the answer) of a plan."""
        at = []
        self.ctx["pointer"].glide.side_effect = lambda x, y, s: at.append(x)
        self.ctx["pointer"].press.side_effect = lambda *_: setattr(
            self, "active", self.after)
        r = q.tool_run_actions({"look_after": False, "actions": [
            {"tool": "click", "args": {"text": w, "wait_ms": 1500}}
            for w in words]}, self.ctx)
        return at, q._text_of(r)

    def test_a_window_is_not_new(self):
        for self.after in ("desk", None):
            self.desk([CHAT_AWAY, SHOP], "chat", ("Rain", 200, 300),
                      ("Open", 200, 400), ("Open", 1100, 600))
            at, text = self.clicks("Rain", "Open")
            self.assertEqual(len(at), 1)  # it clicked in the shop
            self.assertIn("'Open' is there 2 times", text)

    def test_nor_a_reason_to_click_again(self):
        for self.after in ("desk", None):
            self.desk([CHAT_AWAY, SHOP], "chat", ("Next", 200, 300),
                      ("Day 1", 200, 200), ("Pay", 1100, 600))
            at, text = self.clicks("Next", "Next")
            self.assertEqual(len(at), 1)
            self.assertIn("nothing changed after the click", text)


class NothingIntoTheChatTests(Desk):
    """A click that did not take the keyboard leaves it in the chat."""

    def setUp(self):
        self.desk([CHAT_HERE], "chat")
        for name, value in (("layout_char_map", {"a": (30, [])}),
                            ("caps_lock_on", False)):
            patch = mock.patch.object(q, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        q.note_focus(self.ctx)

    def keys(self, tool, **args):
        """(how many keys went out, the answer)"""
        pointer = self.ctx["pointer"] = mock.Mock(ENTER=28, TAB=15)
        r = q.TOOL_FUNCS[tool](dict(args, look_after=False), self.ctx)
        return len(pointer.key.mock_calls + pointer.key_code.mock_calls), \
            q._text_of(r)

    def test_text_and_plain_keys_are_refused(self):
        for tool, args in (("type_text", {"text": "a"}),
                           ("press", {"keys": "Return"}),
                           ("press", {"keys": "ctrl+a"})):
            sent, text = self.keys(tool, **args)
            self.assertEqual(sent, 0, args)
            self.assertIn("nothing was typed", text)

    def test_keys_for_the_desktop_are_not(self):
        for keys in ("super", "super+d", "alt+f2", "alt+Tab", "ctrl+alt+t",
                     "Print", "shift+print"):
            sent, text = self.keys("press", keys=keys)
            self.assertGreater(sent, 0, text)
        for keys in ("alt+f4", "alt+Return", "alt+p"):  # for the window
            self.assertEqual(self.keys("press", keys=keys)[0], 0, keys)

    def test_nor_is_a_window_that_was_named(self):
        wid = q.focused_window(self.ctx)["id"]
        for tool, args in (("type_text", {"text": "a"}),
                           ("press", {"keys": "Return"})):
            sent, text = self.keys(tool, window=wid, **args)
            self.assertGreater(sent, 0, text)

    def test_a_program_with_more_windows(self):
        """Any of them can be the chat, but not one that the AI opened."""
        self.windows.append(window("other", CHAT, 950, 30, 900, 900))
        self.assertEqual(self.keys("press", keys="Return")[0], 0)
        known = q._windows_snapshot(self.ctx)
        self.windows.append(window("new", CHAT, 950, 30, 900, 900))
        self.active = "new"
        with mock.patch.object(q, "real_spawn"), \
                mock.patch.object(q, "_windows_snapshot", return_value=known), \
                mock.patch.object(q, "_wait_new_window", return_value=q.
                                  focused_window(self.ctx)):
            q.tool_open_app({"command": "true", "look_after": False},
                            self.ctx)
        self.assertGreater(self.keys("type_text", text="a")[0], 0)
        self.ctx.pop("_named")  # and not in a later call either
        self.assertGreater(self.keys("type_text", text="a")[0], 0)
        self.active = "other"
        q.note_focus(self.ctx)
        self.assertEqual(self.keys("press", keys="Return")[0], 0)

    def test_nor_into_a_window_beside_the_widget(self):
        steps = [{"tool": "click", "args": {"text": "City", "wait_ms": 300}},
                 {"tool": "type_text", "args": {"text": "a"}}]
        for more, typed in (([], False), ([{"tool": "click", "args": {
                "text": "Name"}}], True), ([{"tool": "click", "args": {
                    "points": [[800, 500]]}}], True)):
            self.desk([SHOP], "shop", ("City", 200, 300), ("Name", 1100, 600))
            sent, text = self.keys("run_actions", actions=steps[:1] + more +
                                   steps[1:])
            self.assertEqual(sent > 0, typed, text)
            self.assertEqual("'shop', not the desktop, has" in text, not typed)

    def test_another_app_is_not_the_chat(self):
        self.windows, self.active = [CHAT_HERE, SHOP], "shop"
        q.note_focus(self.ctx)
        self.assertGreater(self.keys("press", keys="Return")[0], 0)


class FocusTests(Desk):
    """A window gets the focus a moment later than asked for."""

    def seen(self, *windows):
        left = list(windows)
        return mock.patch.object(
            q, "focused_window", lambda ctx, fresh=False:
            left.pop(0) if len(left) > 1 else left[0])

    def test_focus_waits_a_moment(self):
        self.desk([SHOP], None)
        for windows, fails in (((None, FILM, dict(SHOP, id=7)), False),
                               ((None,), True)):
            with mock.patch.object(q, "real_niri"), self.seen(*windows):
                r = q.tool_focus({"id": 7, "look_after": False}, self.ctx)
            self.assertEqual(bool(r.get("isError")), fails, r)

    def test_letters_for_no_window_open_the_launcher(self):
        self.desk([], None)
        for windows, said in (((None,), False),   # a field of a widget
                              ((None, None, None, SHOP), True)):
            with mock.patch.object(q, "type_uinput"), \
                    mock.patch.object(q, "layout_char_map",
                                      return_value={"a": (30, [])}), \
                    self.seen(*windows):
                r = q.tool_type_text({"text": "a", "look_after": False},
                                     self.ctx)
            self.assertEqual("opened 'shop'" in q._text_of(r), said, r)
        self.assertNotIn("..", q._text_of(r))

    def test_in_the_start_menu_there_is_nothing_to_wait_for(self):
        self.desk([], "menu")
        self.assertIsNone(q.focused_window(self.ctx))
        with mock.patch.object(q, "type_uinput"), \
                mock.patch.object(q, "layout_char_map",
                                  return_value={"a": (30, [])}):
            start = time.monotonic()
            q.tool_type_text({"text": "a", "look_after": False}, self.ctx)
            self.assertLess(time.monotonic() - start, 0.2)

    def test_a_plan_tells_it_in_its_own_answer(self):
        """What a step says is not in the answer of the plan."""
        self.desk([], None)
        typed = {"tool": "type_text", "args": {"text": "a"}}
        with mock.patch.object(q, "type_uinput"), \
                mock.patch.object(q, "layout_char_map",
                                  return_value={"a": (30, [])}), \
                self.seen(None, None, None, None, SHOP):
            r = q.tool_run_actions({"actions": [typed], "look_after": False},
                                   self.ctx)
        self.assertIn("opened 'shop'", q._text_of(r))


class LookAtAWindowTests(Desk):
    def test_one_on_the_other_screen(self):
        self.desk([FILM], "film")
        r = q.tool_look_screen({"window": True}, self.ctx)
        self.assertTrue(r["isError"])
        self.assertIn("on another screen", q._text_of(r))
        self.assertIn("image", [c["type"] for c in r["content"]])
        self.assertEqual(self.ctx["map"].rect, (0, 0, 1920, 1080))

    def test_none_has_the_focus(self):
        self.desk([SHOP], None)
        r = q.tool_look_screen({"window": True}, self.ctx)
        self.assertIn("no window has the focus", q._text_of(r))
        self.assertIn("image", [c["type"] for c in r["content"]])


if __name__ == "__main__":
    unittest.main()
