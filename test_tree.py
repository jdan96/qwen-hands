import unittest

import qh_read
import qh_tree


class Fake(qh_tree.Tree):
    """parts: {path: (role, name, state bits, [paths])}; None: no answer."""

    def __init__(self, parts):
        import gi
        from gi.repository import GLib
        self.GLib, self.parts, self.rounds = GLib, parts, 0

    def role(self, number):
        return number

    def ask(self, questions):
        self.rounds += 1
        out = []
        for bus, path, _, method, _ in questions:
            if method == "GetConnectionUnixProcessID":
                out.append((7,))
                continue
            if path == qh_tree.ROOT:
                out.append(([("app", "/app")],))
                continue
            part = self.parts[path]
            out.append(None if part is None else {
                "GetRole": (part[0],), "GetState": ([part[2], 0],),
                "Get": (part[1],),
                "GetChildren": ([("app", p) for p in part[3]],)}[method])
        return out


SHOWS = 1 << 25 | 1 << 24


class TreeTests(unittest.TestCase):
    def setUp(self):
        self.t = Fake({
            "/app": ("application", "x", 0, ["/w"]),
            "/w": ("frame", "Title", SHOWS | 2, ["/m", "/b", "/c"]),
            "/m": ("menu", "File", 1 << 24, ["/never"]),
            "/b": ("button", "Save", SHOWS, []),
            "/c": ("button", "Save as", 1 << 25, [])})

    def test_reads_a_level_at_a_time_and_skips_shut_menus(self):
        reading, state = qh_read.read(self.t.window(7))
        self.assertEqual({c[:2] for c in reading.controls},
                         {("button", "save"), ("button", "save as")})
        self.assertEqual(list(state.values()), [{"off"}])
        self.assertLessEqual(self.t.rounds, 5)

    def test_what_gave_no_answer_is_noted_as_unread(self):
        self.t.parts["/b"] = None
        self.assertTrue(qh_read.read(self.t.window(7))[0].unread)

    def test_no_such_program(self):
        self.assertIsNone(self.t.window(8))

    def test_find_wants_the_exact_control(self):
        top = self.t.window(7)
        self.assertEqual(len(qh_tree.find(top, ("button", "save", ()))), 1)
        self.assertEqual(qh_tree.find(top, ("menu", "save", ())), [])


if __name__ == "__main__":
    unittest.main()
