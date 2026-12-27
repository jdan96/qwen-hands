"""Targets named by their words: which label is meant, when it may be clicked,
and what must never be clicked. Fake mode only: nothing real is touched."""

import os
import tempfile
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None

import qh_target
import qh_text
import qwen_hands as q

HERE = os.path.dirname(os.path.abspath(__file__))


def piece(text, x=100, y=100, conf=95):
    words, at = [], x
    for w in text.split():
        words.append((w, at, 8 * len(w)))
        at += 8 * len(w) + 8
    return qh_text.Piece(text, x, y, at - x - 8, 14, conf, tuple(words))


def rank(wanted, label, conf=95):
    found = qh_text.find_words([piece(label, conf=conf)], wanted)
    return found[0].rank if found else None


class WordsTests(unittest.TestCase):
    """What counts as the label the plan names."""

    def test_same_label(self):
        for wanted, label in (("Save", "Save"), ("save as", "Save As..."),
                              ("Next", "Next >"), ("Résumé", "Resume"),
                              ("Settings", "® Settings"), ("Yes", "Yes, delete"),
                              ("Save", "Save Ctrl+S"), ("Inbox", "Inbox 12"),
                              ("Country", "Country Vv"),
                              ("Porto", "Porto, 12 March"),
                              ("Downloads", "Downloads (3)")):
            self.assertGreaterEqual(rank(wanted, label) or 0, 2,
                                    (wanted, label))

    def test_other_commands(self):
        """Clicking these would do something else than the plan says."""
        for wanted, label in (("Save", "Don't save"), ("Save", "Save as"),
                              ("Delete", "Do not delete"),
                              ("Cancel", "Cancel subscription"),
                              ("Cancel", "Yes, cancel"),
                              ("Accept", "Accept all"),
                              ("Allow", "Disallow"), ("Install", "Uninstall"),
                              ("Stop", "Step"), ("Lock", "Look"),
                              ("Quit", "Quilt"), ("OK", "Book"),
                              ("Log in", "Log out"), ("10", "100")):
            self.assertLess(rank(wanted, label) or 0, 2, (wanted, label))
            self.assertLess(rank(wanted, label, conf=50) or 0, 2,
                            (wanted, label))

    def test_a_misread_label_counts_only_when_the_reader_was_unsure(self):
        self.assertEqual(rank("Username", "Usemame", conf=80), 2)
        self.assertIsNone(rank("Username", "Usemame", conf=96))

    def test_a_long_word_does_not_pay_for_a_short_one(self):
        # an icon read as a letter makes the reader unsure of the whole label
        for wanted, label in (
                ("Turn on notifications", "@ Turn off notifications"),
                ("Turn off location sharing", "@ Turn on location sharing"),
                ("Include archived messages", "1 Exclude archived messages"),
                ("Unlock the front door now", "vv Lock the front door now"),
                ("Delete reservation 4", "[I Delete reservation 5"),
                ("Invoice 2031", "Invoice 20310")):
            self.assertLess(rank(wanted, label, conf=60) or 0, 2,
                            (wanted, label))
        self.assertGreaterEqual(rank("Turn off notifications",
                                     "@ Turn off notifications", conf=60), 2)

    def test_a_misread_letter_in_a_long_word_still_counts(self):
        self.assertEqual(rank("Turn off notifications",
                              "Turn off notifirations", conf=80), 2)

    def test_letters_that_are_drawn_the_same(self):
        self.assertEqual(rank("I accept", "1accept", conf=96), 3)
        self.assertEqual(rank("Fill in", "FiII in", conf=96), 3)
        self.assertIsNone(rank("Room 12", "Room 17"))

    def test_near_is_the_same_line_or_the_one_below(self):
        rows = [piece("Delete", 400, y) for y in (100, 140, 180)]
        found = qh_text.find_words(rows, "Delete")
        m = qh_text.near(found, qh_text.find_words(
            [piece("report-2", 100, 140)], "report-2"))
        self.assertEqual(m.box[1], 140)
        # a name, and its button under it: not the button above the name
        cards = [piece("Add", 100, y) for y in (130, 190, 250)]
        m = qh_text.near(qh_text.find_words(cards, "Add"), qh_text.find_words(
            [piece("Product C", 100, 220)], "Product C"))
        self.assertEqual(m.box[1], 250)

    def test_near_takes_the_whole_label_not_a_longer_one(self):
        rows = [piece("Re: Lunch on Thursday?", 100, 60), piece("Lunch on "
                "Thursday?", 100, 100), piece("Delete", 600, 60),
                piece("Delete", 600, 100)]
        found = qh_text.find_words(rows, "Delete")

        def ys(words):
            return [m.box[1] for m in qh_text.nearest(
                found, qh_text.find_words(rows, words))]
        self.assertEqual(ys("Lunch on Thursday?"), [100])
        self.assertEqual(ys("Re: Lunch on Thursday?"), [60])

    def test_near_words_that_two_rows_have_are_not_guessed(self):
        rows = [piece("Anna Keller", 100, 60), piece("Anna Keller", 100, 100),
                piece("Delete", 600, 60), piece("Delete", 600, 100)]
        self.assertEqual(len(qh_text.nearest(
            qh_text.find_words(rows, "Delete"),
            qh_text.find_words(rows, "Anna Keller"))), 2)

    def test_near_with_much_room_between_a_name_and_its_button(self):
        """A shop on a tall window: the button of the entry before is closer
        to the name than its own."""
        cards = qh_text.find_words([piece("Add to basket", x, y) for y in (
            471, 913, 1356) for x in (1522, 1873)], "Add to basket")

        def of(x, y):
            return qh_text.near(cards, qh_text.find_words(
                [piece("Notebook", x, y)], "Notebook")).box[:2]
        self.assertEqual(of(1490, 150), (1522, 471))
        self.assertEqual(of(1490, 592), (1522, 913))
        self.assertEqual(of(1841, 1034), (1873, 1356))
        # none below: the one above is meant after all
        self.assertEqual(of(1490, 1400), (1522, 1356))


@unittest.skipIf(np is None, "needs numpy")
class FinderTests(unittest.TestCase):
    """A pretend screen: each label is a box whose corner pixel says which
    one it is, and the pretend reader looks for these corners."""

    def setUp(self):
        self.names = []
        self.window = (100, 50, 800, 600)
        self.show(("Next", 700, 600), ("Page 1", 200, 100))
        self.later = []      # [(when, function)]
        self.now = 0.0
        self.stopped = False
        self.f = qh_target.Finder(
            self.grab, lambda: self.window, lambda: self.stopped, self.nap,
            reader=self, clock=lambda: self.now)

    def test_typing_right_after_a_click_is_compared_with_a_new_picture(self):
        old = self.picture
        self.f.note(target=self.click("Next"))
        self.show(("Name", 300, 300))
        self.f.note(quick=True)
        self.assertIs(self.f.before, self.picture)
        self.f.find(["Name"])  # a field is clicked without a note
        seen = self.picture
        self.show(("Name", 300, 300), noise=[(300, 340, 90, 10)])
        self.f.note(quick=True)  # typed into it since: that is close enough
        self.assertTrue((self.f.before == seen).all())
        self.assertFalse((self.f.before == old).all())

    def test_after_typing_only_the_window_is_looked_at(self):
        grabs, grab = [], self.f.grab
        self.f.grab = lambda rect=None: grabs.append(rect) or grab(rect)
        self.click("Next")
        self.show(("Name", 300, 300), ("City", 300, 400))
        self.click("Name")
        self.f.note(quick=True)
        self.show(("Name", 300, 300), ("City", 300, 400), ("Zip", 300, 500))
        del grabs[:]
        t = self.f.find(["Zip"])
        self.assertEqual(t.box[:2], (300, 500))
        self.assertNotIn(None, grabs)
        self.assertTrue((self.f.newest == self.picture).all())
        self.f.note((int(t.x), int(t.y)), t)  # a click may open a menu
        del grabs[:]
        self.f.find(["City"])
        self.assertIn(None, grabs)

    def form(self, *more, city=(300, 400)):
        self.show(("Name", 300, 300), ("City",) + city, ("Zip", 300, 500),
                  *more)

    def prepared(self):
        """The form was read for its first field; the others are prepared."""
        self.f.reader = self
        self.form()
        with mock.patch.object(qh_text, "field_of", lambda full, box, scale: (
                box[0] + 60, box[1], 100, box[3])):
            self.f.find(["Name"], field=True)
            self.f.prepare([(["City"], None), (["Zip"], None)])
        self.assertEqual(len(self.f.ready), 2)
        self.f.note(quick=True)

    def test_the_next_fields_take_only_a_look_at_their_place(self):
        self.prepared()
        grabs, grab = [], self.f.grab
        self.f.grab = lambda rect=None: grabs.append(rect) or grab(rect)
        self.assertEqual(self.f.find(["City"], field=True).box,
                         (360, 400, 100, 14))
        self.f.note(quick=True)
        self.assertEqual(self.f.find(["Zip"], field=True).box[:2], (360, 500))
        self.assertEqual(len(grabs), 2)
        self.assertTrue(all(r and r[2] < 200 and r[3] < 30 for r in grabs))

    def test_a_field_that_moved_or_is_covered_is_looked_for_again(self):
        for change in (lambda: self.form(city=(300, 450)),
                       lambda: self.form(("OK", 366, 402)),
                       lambda: setattr(self, "window", (90, 50, 800, 600))):
            self.setUp()
            self.prepared()
            change()
            self.assertIsNone(self.f._ready(["City"], None))
            self.assertEqual(self.f.ready, {})

    def test_a_click_forgets_what_was_prepared(self):
        self.prepared()
        self.f.note((5, 5))
        self.assertEqual(self.f.ready, {})

    def test_a_screen_that_comes_back_is_not_read_again(self):
        first = (("Next", 700, 600), ("Page 1", 200, 100))
        self.click("Next")
        other = [(150, 150, 600, 400)]
        self.show(("Page 2", 200, 100), noise=other)
        self.click("Page 2")
        self.show(*first)
        reads, read = [], self.read
        self.f.reader = self
        self.read = lambda rgb, *a: reads.append(rgb.size) or read(rgb, *a)
        self.click("Next")
        self.assertEqual(reads, [])
        # ...but what is new on it is
        self.show(*first, ("Delete", 400, 300))
        self.click("Delete")
        self.assertTrue(reads)

    # the screen
    def show(self, *labels, ink=200, noise=()):
        a = np.full((720, 1280, 3), 30, np.uint8)
        x, y, w, h = self.window
        a[y:y + h, x:x + w] = 60
        for text, lx, ly in labels:
            if text not in self.names:
                self.names.append(text)
            n = self.names.index(text) + 1
            box = a[ly:ly + 14, lx:lx + 8 * len(text)]
            box[::2] = ink
            box[:, ::3] = ink - n
            a[ly, lx] = (1, n, 77)
        for nx, ny, nw, nh in noise:
            a[ny:ny + nh, nx:nx + nw] = 90
        self.picture = a

    def grab(self, rect=None):
        self.now += 0.03
        self.run_later()
        a = self.picture
        if rect:
            x, y, w, h = rect
            a = a[y:y + h, x:x + w]
        return a, 1.0

    def nap(self, seconds):
        self.now += max(0.02, seconds)
        self.run_later()

    def run_later(self):
        for job in [j for j in self.later if j[0] <= self.now]:
            self.later.remove(job)
            job[1]()

    def read(self, rgb, scale=1.0, stop=None):
        ys, xs = np.nonzero((rgb[..., 0] == 1) & (rgb[..., 2] == 77))
        return [piece(self.names[rgb[y, x, 1] - 1], int(x), int(y))
                for y, x in zip(ys, xs)]

    def click(self, *words, **kw):
        t = self.f.find(list(words), **kw)
        self.f.note((int(t.x), int(t.y)), t)
        return t

    # the tests
    def test_finds_a_label_and_waits_for_one(self):
        self.assertEqual(self.click("Next").box[:2], (700, 600))
        self.later.append((self.now + 1.5, lambda: self.show(
            ("Finish", 500, 600), ("Page 2", 200, 100))))
        t = self.click("Finish")
        self.assertEqual(t.box[:2], (500, 600))
        self.assertGreaterEqual(self.now, 1.5)

    def test_the_same_next_is_not_clicked_twice(self):
        self.click("Next")
        with self.assertRaisesRegex(qh_target.NotThere, "nothing changed"):
            self.f.find(["Next"])

    def test_not_while_the_old_page_says_please_wait(self):
        self.click("Next")
        self.show(("Next", 700, 630), ("Page 1", 200, 100),
                  ("Please wait", 200, 300))  # and it moved the button
        page2 = (("Next", 700, 600), ("Page 2", 200, 100))
        self.later.append((self.now + 2, lambda: self.show(*page2)))
        start = self.now
        self.click("Next")
        self.assertGreaterEqual(self.now, start + 2)

    def test_the_button_lighting_up_is_no_new_page(self):
        self.click("Next")
        self.show(("Next", 700, 600), ("Page 1", 200, 100),
                  noise=[(560, 580, 330, 14)])
        with self.assertRaises(qh_target.NotThere):
            self.f.find(["Next"])

    def test_not_a_greyed_out_one(self):
        self.click("Next")
        self.show(("Next", 700, 600), ("Page 1", 200, 100), ink=75)
        with self.assertRaisesRegex(qh_target.NotThere, "greyed out"):
            self.f.find(["Next"])

    def test_the_same_word_on_another_button(self):
        rows = [("Add", 600, 200), ("Product A", 200, 200),
                ("Add", 600, 260), ("Product B", 200, 260)]
        self.show(*rows)
        self.assertEqual(self.click("Add", near=["Product A"]).box[1], 200)
        self.assertEqual(self.click("Add", near=["Product B"]).box[1], 260)

    def test_two_of_them(self):
        self.show(("Delete", 600, 200), ("Delete", 600, 260))
        with self.assertRaisesRegex(qh_target.NotThere, "2 times.*near="):
            self.f.find(["Delete"])

    def test_the_new_one_of_two(self):
        self.show(("Edit", 200, 100), ("Delete", 600, 200))
        self.click("Edit")
        self.show(("Edit", 200, 100), ("Delete", 600, 200),
                  ("Delete", 220, 130), ("Rename", 220, 160))
        t = self.click("Delete")
        self.assertEqual(t.box[1], 130)
        self.assertIn("2 times", t.note)

    def test_wrong_guess(self):
        self.show(("Don't save", 300, 300), ("Back", 500, 300))
        start = self.now
        with self.assertRaisesRegex(qh_target.NotThere, "Don't save"):
            self.f.find(["Save"])
        self.assertLess(self.now - start, 4)  # it does not wait 10 s

    def test_alternatives_and_optional(self):
        self.assertEqual(self.click("Continue", "Next").words, "Next")
        start = self.now
        self.assertIsNone(self.f.find(["Accept cookies"], optional=True))
        self.assertLess(self.now - start, 1.5)

    def test_a_part_is_enough_to_be_seen(self):
        self.show(("Your code is AB12", 300, 300))
        with self.assertRaises(qh_target.NotThere):
            self.f.find(["code"])
        self.assertTrue(self.f.find(["code"], seen_only=True))

    def test_only_in_the_window_in_front(self):
        self.show(("Next", 1000, 300))
        with self.assertRaises(qh_target.NotThere):
            self.f.find(["Next"])

    def test_a_menu_that_reaches_beyond_the_window(self):
        self.window = (100, 50, 400, 300)
        self.show(("File", 400, 60))
        self.click("File")
        self.show(("File", 400, 60), ("Quit", 560, 100),
                  noise=[(400, 80, 240, 90)])
        self.show(("File", 400, 60), ("Quit", 560, 100),
                  noise=[(400, 76, 150, 90), (400, 120, 240, 40),
                         (600, 76, 40, 60)])
        self.assertEqual(self.f.find(["Quit"]).box[:2], (560, 100))

    def test_stop(self):
        self.later.append((self.now + 0.5, lambda: setattr(
            self, "stopped", True)))
        self.assertIsNone(self.f.find(["Finish"]))
        self.assertLess(self.now, 1.0)

    def test_moving_target(self):
        """A list that still grows pushes the button down."""
        def down(y):
            self.show(("Archive", 300, y), ("Page 1", 200, 100))
            if y < 400:
                self.later.append((self.now + 0.05, lambda: down(y + 20)))
        down(200)
        self.assertEqual(self.f.find(["Archive"]).box[1], 400)


class RereadTests(unittest.TestCase):
    """Only what changed is read again. It must not cut a label: a letter at
    the very edge of a picture is lost, and "travel" was read as "trave"."""

    def test_room_around_a_label_that_changed_in_part(self):
        p = piece("I accept the terms of travel", 1746, 254)
        box = qh_target._with_whole((1728, 192, 1800, 256), [p],
                                    (1610, 62, 3180, 1780))
        self.assertLess(box[0], p.x - 3)
        self.assertGreater(box[2], p.x + p.w + 3)
        self.assertGreater(box[3], p.y + p.h + 3)

    def test_never_beyond_the_window_and_no_more_than_needed(self):
        row = [piece("Name", 100, 100), piece("Far", 700, 100)]
        box = qh_target._with_whole((90, 96, 120, 112), row,
                                    (95, 90, 900, 400))
        self.assertEqual(box[0], 95)
        self.assertLess(box[2], 700)


class PointerTests(unittest.TestCase):
    def test_the_same_place_again_is_a_move(self):
        """The user moves the mouse in between; the kernel passes on only
        values that differ from the last ones of this device."""
        import types
        at, last = [0, 0], {}

        class Device:
            def write(self, kind, code, value):
                if last.get(code) != value:
                    last[code] = at[code] = value

            def syn(self):
                if last:
                    seen.append(tuple(at))
        seen = []
        pointer = q.Pointer({"fake": None, "screen": (
            types.SimpleNamespace(x=0, y=0, layout=(99, 99)))})
        pointer.ui, pointer.axes = Device(), (99, 99)
        pointer.evdev = types.SimpleNamespace(ecodes=types.SimpleNamespace(
            EV_ABS=3, ABS_X=0, ABS_Y=1))
        for place in ((40, 30), (0, 0)):
            pointer.move(*place)
            del seen[:]
            pointer.move(*place)
            self.assertEqual(seen[-1], place)
            self.assertGreater(len(set(seen)), 1)


@unittest.skipIf(np is None, "needs numpy")
class WindowPlaceTests(unittest.TestCase):
    def screen(self, *windows):
        y, x = np.mgrid[0:720, 0:1280]
        a = np.stack([y // 9, x // 12, (x + y) // 20], 2).astype(np.uint8)
        for wx, wy, w, h in windows:
            a[wy:wy + h, wx:wx + w] = 210
        return a

    def test_exact_place(self):
        a = self.screen((317, 43, 700, 600))
        self.assertEqual(qh_target.window_place(a, 700, 600), (317, 43))
        self.assertIsNone(qh_target.window_place(a, 640, 500))

    def test_the_place_it_had_before(self):
        a, known = self.screen((317, 43, 700, 600)), []
        qh_target.window_place(a, 700, 600, known=known)
        self.assertEqual(known, [(317, 43)])
        self.assertTrue(qh_target.sides_at(a, known, 700, 600))
        for moved in ((318, 43, 700, 600), (317, 90, 700, 600),
                      (317, 43, 700, 580), (0, 0, 1280, 720)):
            self.assertFalse(qh_target.sides_at(
                self.screen(moved), known, 700, 600), moved)
        self.assertFalse(qh_target.sides_at(self.screen(), known, 700, 600))
        self.assertFalse(qh_target.sides_at(a, [], 700, 600))
        self.assertFalse(qh_target.sides_at(a, [(900, 43)], 700, 600))
        whole = self.screen((0, 0, 700, 720))
        self.assertTrue(qh_target.sides_at(whole, [(0, 0)], 700, 720))

    def test_a_field_is_not_the_bottom_of_a_dialog(self):
        """A note covers the top of the dialog, and one of its fields ends as
        far from the top of the screen as the dialog is tall."""
        a = self.screen((700, 50, 420, 300))
        a[280:300, 706:1114] = 90    # the field
        self.assertEqual(qh_target.window_place(a, 420, 300), (700, 50))
        a[44:158, 740:1270] = 28     # the note
        self.assertIn(qh_target.window_place(a, 420, 300), (None, (700, 50)))

    def test_two_of_the_same_size(self):
        a = self.screen((10, 40, 600, 600), (640, 40, 600, 600))
        self.assertIsNone(qh_target.window_place(a, 600, 600))
        self.assertEqual(qh_target.window_place(a, 600, 600, order=(1, 2)),
                         (640, 40))
        # the other one is out of view: only this one can be in front
        a = self.screen((400, 40, 700, 600))
        self.assertEqual(qh_target.window_place(a, 700, 600, order=(1, 2)),
                         (400, 40))
        # one was not seen, and ours would fit beside it: not clear
        a = self.screen((10, 40, 600, 600))
        self.assertIsNone(qh_target.window_place(a, 600, 600, order=(1, 2)))

    def test_sliding(self):
        a, b = self.screen((317, 43, 700, 600)), self.screen((290, 43, 700, 600))
        self.assertTrue(qh_target.sides_stand(a, a.copy(), (317, 43), 700, 600))
        self.assertFalse(qh_target.sides_stand(a, b, (317, 43), 700, 600))


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.ctx = q.make_context(os.path.join(tmp.name, "log"))

    def call(self, tool, **args):
        r = q.handle({"id": 1, "method": "tools/call", "params": {
            "name": tool, "arguments": args}}, self.ctx)["result"]
        return " ".join(c.get("text", "") for c in r["content"]), \
            bool(r.get("isError"))

    def front(self, **win):
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(q, "focused_window",
                          lambda ctx, fresh=False: dict(win)).start()

    def test_another_apps_window_is_not_looked_in(self):
        self.front(id=5, pid=50, app_id="chat", title="Call")
        self.ctx["_words_app"] = (40, "shop")
        with self.assertRaisesRegex(qh_target.NotHere, "another app"):
            q.front_rect(self.ctx)
        self.front(id=5, pid=50, app_id="xdg-desktop-portal-gtk", title="Open")
        self.assertIsNone(q.front_rect(self.ctx))  # the file chooser may
        self.front(id=6, pid=40, app_id="shop", title="Sure?")
        self.assertIsNone(q.front_rect(self.ctx))

    def test_a_window_that_comes_up_during_the_glide_gets_no_click(self):
        self.front(id=9, title="Update")
        self.ctx["_front"] = (5, (40, "shop"))
        r = q.click_at(self.ctx, [(50, 50)], check=q.still_in_front)
        self.assertIn("nothing was clicked", r["content"][0]["text"])
        with open(self.ctx["fake"].path, encoding="utf-8") as f:
            self.assertNotIn('"button"', f.read())

    def test_words_are_checked_before_anything_runs(self):
        for args in ({"text": ""}, {"text": []}, {"text": 5},
                     {"text": "A", "points": [[1, 1]]},
                     {"text": "A", "field": "B"}, {"text": "A", "wait_ms": -1}):
            self.assertTrue(self.call("click", **args)[1], args)


if __name__ == "__main__":
    unittest.main()
