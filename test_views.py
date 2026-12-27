import json
import random
import unittest

import qh_views as v

FORM = ("window", "form")
CONTROLS = [("button", "Save", FORM), ("button", "Cancel", FORM),
            ("entry", "Name", FORM), ("entry", "City", FORM),
            ("menu", "File", ("window",)), ("menu", "Edit", ("window",))]
TEXTS = [FORM, FORM, ("window",)]
ROWS = [(("window", "people"), ("text", "button"))]


def read(controls=CONTROLS, lists=ROWS, texts=TEXTS, unread=()):
    return v.reading(controls, lists, texts, unread)


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.view = v.View(read(), "contact")

    def test_the_same_screen(self):
        self.assertEqual(v.where_am_i([self.view], read()),
                         (self.view, "yes", []))

    def test_every_single_change_is_noticed(self):
        """Remove, rename, move and double each control in turn."""
        for i, (role, words, box) in enumerate(CONTROLS):
            rest = CONTROLS[:i] + CONTROLS[i + 1:]
            for name, now in (
                    ("removed", rest),
                    ("renamed", rest + [(role, words + " as", box)]),
                    ("moved", rest + [(role, words, box + ("other",))]),
                    ("doubled", CONTROLS + [CONTROLS[i]])):
                self.assertEqual(v.where_am_i([self.view], read(now))[1],
                                 "unsure", (name, words))

    def test_a_dialog_or_a_message_on_top(self):
        for now in (read(texts=TEXTS + [FORM]),
                    read(CONTROLS + [("button", "OK", ("dialog",))]),
                    read(lists=ROWS + [(FORM, ("text",))])):
            _, answer, why = v.where_am_i([self.view], now)
            self.assertEqual(answer, "unsure")
            self.assertTrue(why)

    def test_learns_what_changes(self):
        def at(count, hits):
            return read(CONTROLS + [("link", "%d hits" % hits, FORM)],
                        texts=TEXTS + [FORM] * count)
        view = v.View(at(0, 3))
        self.assertTrue(view.compare(at(4, 9))[0])
        view.learn(at(4, 9))
        self.assertEqual(view.compare(at(2, 57)), ([], []))
        self.assertTrue(view.compare(at(5, 57))[0])

    def test_not_read_is_not_gone(self):
        now = read(CONTROLS[1:], unread=[FORM])
        out, unknown = self.view.compare(now)
        self.assertEqual((out, len(unknown)), ([], 1))
        self.assertEqual(v.where_am_i([self.view], now)[1], "unsure")
        self.assertTrue(self.view.compare(read(CONTROLS[:4], unread=[FORM]))[0])
        self.assertFalse(self.view.compare(read(CONTROLS[:4],
                                                unread=[None]))[0])
        self.view.learn(now)
        self.assertEqual(self.view.visits, 1)

    def test_two_that_fit_are_unsure(self):
        twin = v.View(read())
        self.assertEqual(v.where_am_i([self.view, twin], read())[:2],
                         (None, "unsure"))
        self.assertEqual(v.where_am_i([], read())[:2], (None, "unsure"))

    def test_the_nearest_view_and_why(self):
        far = v.View(v.reading([("button", "Print", ())]))
        view, _, why = v.where_am_i([far, self.view], read(CONTROLS[1:]))
        self.assertIs(view, self.view)
        self.assertEqual(why, ["gone: button 'save'"])

    def test_saved_and_loaded(self):
        self.view.learn(read(CONTROLS[1:], lists=[], texts=TEXTS + [FORM]))
        again = v.View.load(json.loads(json.dumps(self.view.saved())))
        self.assertEqual(vars(again), vars(self.view))

    def test_many_look_alikes(self):
        """A program of views that differ in one thing each."""
        rnd = random.Random(1)
        words = ["w%d" % i for i in range(40)]
        base = [("button", w, ("window",)) for w in rnd.sample(words, 12)]
        kinds, wrong, tried = [base], 0, 0
        for i in range(59):
            one = list(base)
            one[rnd.randrange(12)] = ("button", "own%d" % i, ("window",))
            kinds.append(one)
        views = [v.View(read(k)) for k in kinds]
        for i, k in enumerate(kinds):
            got, answer, _ = v.where_am_i(views, read(k))
            self.assertIs(got, views[i])
            for j, view in enumerate(views):
                if i != j:
                    tried += 1
                    wrong += view.compare(read(k)) == ([], [])
        self.assertEqual((wrong, tried), (0, 3540))


if __name__ == "__main__":
    unittest.main()
