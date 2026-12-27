import os
import tempfile
import unittest

import qh_moves as m
import qh_views as v

SCREENS = {  # screen: {button: where it leads}
    "home": {"File": "file", "Tools": "tools", "Help": "help"},
    "file": {"New": "new", "Close": "home", "Delete all": "gone"},
    "tools": {"Options": "options", "Close": "home"},
    "options": {"Dark theme": "options", "Cancel": "home"},
    "new": {"Create": "home"}, "help": {"Close": "home"},
    "gone": {"Undo all": "home"}}


class Program:
    """Buttons that open screens, after a moment."""

    def __init__(self):
        self.at, self.pressed, self.now = "home", [], 0.0
        self.coming, self.extra, self.slow = None, {}, 0.3

    def read(self):
        self.now += 0.01
        if self.coming and self.now >= self.coming[0]:
            self.at, self.coming = self.coming[1], None
        box = ("window",)
        return v.reading([("button", b, box) for b in SCREENS[self.at]] +
                         [("button", b, box)
                          for b in self.extra.get(self.at, ())])

    def press(self, control):
        for name, to in SCREENS[self.at].items():
            if v.plain(name) == control[1]:
                self.pressed.append(name)
                self.coming = self.now + self.slow, to
                return True
        return False

    def nap(self, s):
        self.now += s


class MovesTests(unittest.TestCase):
    def setUp(self):
        self.p, self.book = Program(), m.Book()
        self.t = {"clock": lambda: self.p.now, "nap": self.p.nap}
        for _ in range(2):
            for screen in SCREENS:
                for button, to in SCREENS[screen].items():
                    self.p.at = screen
                    a = self.book.add(self.p.read(), screen)
                    self.p.at = to
                    self.book.learn(a, ("button", v.plain(button),
                                        ("window",)),
                                    self.book.add(self.p.read(), to))
        self.p.at = "home"

    def go(self, words):
        return m.walk(self.book, self.p.read, self.p.press, words, **self.t)

    def test_goes_straight_there_and_stops_in_front(self):
        control, at, why = self.go("Dark theme")
        self.assertEqual((control[1], why), ("dark theme", []))
        self.assertEqual(self.p.pressed, ["Tools", "Options"])
        self.assertEqual(self.book.views[at].name, "options")
        self.assertLess(self.p.now, 1.5)  # it does not wait for stillness

    def test_from_anywhere(self):
        self.p.at = "help"
        self.assertTrue(self.go("Create")[0])
        self.assertEqual(self.p.pressed, ["Close", "File", "New"])

    def test_a_surprise_stops_it(self):
        self.p.extra["tools"] = ["Update now"]
        control, at, why = self.go("Dark theme")
        self.assertEqual((control, at), (None, None))
        self.assertIn("update now", why[0])
        self.assertEqual(self.p.pressed, ["Tools"])

    def test_led_somewhere_else(self):
        SCREENS["home"]["Tools"] = "help"
        self.addCleanup(SCREENS["home"].update, Tools="tools")
        control, at, _ = self.go("Dark theme")
        self.assertIsNone(control)
        self.assertEqual(self.book.views[at].name, "help")

    def test_nothing_happens(self):
        self.p.slow = 99
        self.assertIsNone(self.go("Dark theme")[0])
        self.assertEqual(self.p.pressed, ["Tools"])  # once

    def test_an_unknown_screen_and_an_unknown_goal(self):
        self.assertIn("no known way", self.go("Fly")[2][0])
        self.p.extra["home"] = ["Hello"]
        self.assertIn("unknown screen", self.go("Create")[2][0])
        self.assertEqual(self.p.pressed, [])

    def test_never_presses_what_deletes_or_sends(self):
        self.assertIn("no known way", self.go("Undo all")[2][0])
        for words in ("Delete all", "Send", "Pagar ahora", "Enviar"):
            self.assertTrue(m.CAREFUL.search(words), words)
        for words in ("Sender name", "Reorder", "Payload", "Open"):
            self.assertFalse(m.CAREFUL.search(words), words)

    def test_seen_once_or_leading_to_two_places_is_not_used(self):
        key = next(k for k in self.book.moves if k[1][1] == "tools")
        self.book.moves[key] = m.Counter({2: 1})
        self.assertIsNone(self.go("Dark theme")[0])
        self.book.moves[key] = m.Counter({2: 5, 3: 1})
        self.assertIsNone(self.go("Dark theme")[0])
        self.assertEqual(self.p.pressed, [])

    def test_saved_and_opened_again(self):
        path = os.path.join(tempfile.mkdtemp(), "books", "b.json")
        self.book.path = path
        self.book.save()
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.book = m.Book(path)
        self.assertTrue(self.go("Dark theme")[0])
        self.assertEqual(m.Book(path + "x").views, [])


if __name__ == "__main__":
    unittest.main()
