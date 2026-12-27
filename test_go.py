import os
import tempfile
import unittest

import qh_go
import qh_tree


def node(role, name="", inner=(), states=("showing", "sensitive")):
    n = qh_tree.Node("bus", "/")
    n.role, n.name, n.inner, n.states = role, name, list(inner), set(states)
    return n


SCREENS = {"main": ["File", "Settings"], "menu": ["Options…", "About"],
           "options": ["Theme", "Cancel"]}


class Tree:
    at = "main"

    def window(self, pid):
        if pid != 7:
            return None
        return node("frame", "x", [node("button", b) for b in
                                   SCREENS[self.at]])


class GuideTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree, self.folder, self.v = Tree(), tmp.name, "1"
        self.g = self.new()

    def new(self):
        return qh_go.Guide(self.folder, self.tree, lambda pid: self.v)

    def visit(self, g):
        self.tree.at = "main"
        g.clicking(7, "app", ["Settings"])
        self.tree.at = "menu"
        g.clicking(7, "app", ["Options...", "Preferences"])
        self.tree.at = "options"
        g.arrived(7, "app")
        self.tree.at = "main"

    def press(self, g, wrong=None):
        def press(control):
            self.assertIsNotNone(g.node(control))
            self.tree.at = wrong or {"settings": "menu",
                                     "options": "options"}[control[1]]
            return True
        return press

    def test_learns_from_clicks_and_goes_there_after_a_restart(self):
        self.visit(self.g)
        self.assertEqual(self.g.known(7, "app"), [])  # once is not enough
        self.visit(self.g)
        g = self.new()
        self.assertEqual(g.known(7, "app"),
                         ["options", "about", "theme", "cancel"])
        got = g.walk(7, "app", "Theme", self.press(g))
        self.assertEqual((got[0][1], got[2]), ("theme", []))

    def test_a_new_version_starts_a_new_book(self):
        self.visit(self.g)
        self.visit(self.g)
        self.v = "2"
        self.assertEqual(self.new().known(7, "app"), [])
        self.assertEqual(len(os.listdir(self.folder)), 1)

    def test_a_label_there_twice_is_not_learned(self):
        SCREENS["main"].append("Settings")
        self.addCleanup(SCREENS["main"].pop)
        self.g.clicking(7, "app", ["Settings"])
        self.assertIsNone(self.g.pending)

    def test_a_window_of_another_program_is_no_move(self):
        self.g.clicking(7, "app", ["Settings"])
        self.g.arrived(8, "other")
        self.assertIsNone(self.g.pending)
        self.assertEqual(self.g.book(7, "app").moves, {})

    def test_a_program_that_tells_nothing(self):
        self.g.clicking(8, "app", ["Settings"])
        self.assertIsNone(self.g.pending)
        self.assertIsNone(self.g.walk(8, "app", "Theme", None)[0])

    def test_the_version_is_that_of_the_script(self):
        path = os.path.join(self.folder, "a.py")
        with open(path, "w") as f:
            f.write("import time; time.sleep(9)")
        import subprocess
        import sys
        import time
        p = subprocess.Popen([sys.executable, path])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        time.sleep(0.2)
        one = qh_go.version_of(p.pid)
        self.assertTrue(one)
        os.utime(path, (1, 1))
        self.assertNotEqual(qh_go.version_of(p.pid), one)
        self.assertEqual(qh_go.version_of(999999999), "")


if __name__ == "__main__":
    unittest.main()
