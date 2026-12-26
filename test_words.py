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

    def test_the_times_sign_is_read_as_x(self):
        self.assertEqual(rank("Crop to 16 × 9", "Crop to 16 x 9"), 3)
        self.assertEqual(rank("Crop to 16 × 9", "4 Crop to 16 x 9"), 2)
        for other in ("Crop to 16 x 5", "Crop to 16 x 90"):
            self.assertIsNone(rank("Crop to 16 × 9", other, conf=70))
        for sign in "×✕✖":
            self.assertEqual(rank(sign, "X"), 3)

    def test_an_icon_read_as_letters(self):
        """From real screens: (word, x, width, confidence) at a height of 10."""
        def icon(*words):
            return qh_text._leads_with_icon(words, 10)
        self.assertTrue(icon(("fo", 0, 10, 45), ("Options", 16, 33, 95)))
        self.assertTrue(icon(("#8", 0, 17, 32), ("Watch", 24, 31, 94)))
        self.assertFalse(icon(("Got", 0, 15, 94), ("it!", 20, 9, 94)))
        self.assertFalse(icon(("No", 0, 11, 70), ("thanks", 14, 30, 95)))
        self.assertFalse(icon(("15", 0, 9, 60), ("bots", 14, 18, 94)))
        self.assertFalse(icon(("Options", 0, 33, 95)))

    def test_a_label_beside_such_an_icon(self):
        p = piece("fo Options")
        self.assertEqual(qh_text.find_words([p], "Options")[0].rank, 0)
        p = p._replace(icon=True)
        self.assertEqual(qh_text.find_words([p], "Options")[0].rank, 2)
        self.assertEqual(qh_text.label_of(p), "Options")
        self.assertEqual(qh_text.label_of(piece("@ Controls")), "Controls")
        self.assertEqual(qh_text.label_of(piece("Don't save")), "Don't save")
        p = piece("fo Don't save")._replace(icon=True)
        self.assertLess(qh_text.find_words([p], "Save")[0].rank, 2)

    def test_the_icon_is_not_the_missing_letters(self):
        """"FR Subscribe" was clicked for "Unsubscribe", "nN Follow" for
        "Unfollow"."""
        for wanted, label in (("Unsubscribe", "FR Subscribe"),
                              ("Unfollow", "nN Follow")):
            p = piece(label, conf=70)._replace(icon=True)
            self.assertEqual(qh_text.find_words([p], wanted), [])
        parts = [piece("FR", x=100, conf=50), piece("Subscribe", x=124)]
        self.assertFalse([m for m in qh_text.find_words(parts, "Unsubscribe")
                          if m.rank > 1])

    def test_another_number_or_a_plural_is_another_label(self):
        for wanted, label in (("Page 11", "Page 1"), ("Page 1", "Page 11"),
                              ("Product C", "Product B"),
                              ("Download", "Downloads"),
                              ("Downloads", "Download"),
                              ("Downloads folder", "Download folder")):
            self.assertIsNone(rank(wanted, label, conf=70), (wanted, label))
        self.assertEqual(rank("Settings", "Settlngs", conf=70), 3)
        self.assertEqual(rank("Bookmarks", "Bookmorks", conf=70), 2)
        self.assertEqual(rank("I accept the terms", "accept the terms",
                              conf=80), 2)  # a thin letter gets lost
        self.assertIsNone(rank("I agree", "Agree", conf=95))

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
        self.read_s = 0      # how long the reader takes
        self.video = None    # (x, y, w, h) that is new in every picture
        self.rng = np.random.default_rng(1)
        self.f = qh_target.Finder(
            self.grab, lambda: self.window, lambda: self.stopped, self.nap,
            reader=self, clock=lambda: self.now)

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
        if self.video:
            x, y, w, h = self.video
            part = a[y:y + h, x:x + w]
            a = a.copy()
            a[y:y + h, x:x + w] = np.where(  # behind the labels
                (part == 60).all(axis=2, keepdims=True),
                self.rng.integers(90, 200, part.shape, np.uint8), part)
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
        self.now += self.read_s
        self.run_later()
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

    def test_near_a_name_that_differs_in_one_letter(self):
        """The reader is not sure of them: each could be a misread other, and
        its button is just as close."""
        self.show(*[(t, 200, y + down) for n, y in (("B", 200), ("C", 260))
                    for t, down in (("Product " + n, 0), ("Add", 24))])
        read = self.read
        self.f.reader = mock.Mock(read=lambda *a: [
            p._replace(conf=89) for p in read(*a)][::self.order])
        for self.order in (1, -1):
            for n, y in (("B", 200), ("C", 260)):
                self.f.read_from = None
                self.assertEqual(
                    self.f.find(["Add"], near=["Product " + n]).box[1], y + 24)

    def test_two_of_them(self):
        self.show(("Delete", 600, 200), ("Delete", 600, 260))
        with self.assertRaisesRegex(qh_target.NotThere, "2 times.*near="):
            self.f.find(["Delete"])

    def test_two_of_them_are_told_apart_by_what_is_beside(self):
        """It gave places on the screen, which are no points of a picture."""
        self.show(("Report", 200, 200), ("Open", 600, 200), ("Share", 700, 200),
                  ("Invoice", 200, 260), ("Open", 600, 260), ("Share", 700, 260))
        with self.assertRaises(qh_target.NotThere) as e:
            self.f.find(["Open"])
        self.assertIn("beside 'Report', beside 'Invoice'", str(e.exception))
        self.assertNotRegex(str(e.exception), r"\d,\d")
        self.assertEqual(self.f.find(["Open"], near=["Invoice"]).box[1], 260)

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

    def test_a_page_with_a_video(self):
        """It never stands still: every click by words took 10 s and failed,
        and said that the words were not there."""
        self.video = (150, 150, 600, 350)
        self.assertEqual(self.click("Next").box[:2], (700, 600))
        self.assertLess(self.now, 3)
        start = self.now  # the next step knows it already
        self.show(("Next", 700, 600), ("Page 1", 200, 100), ("Menu", 300, 580))
        self.click("Menu")
        self.assertLess(self.now - start, 1.2)
        start = self.now
        self.assertIsNone(self.f.find(["Accept cookies"], optional=True))
        self.assertLess(self.now - start, 2.5)
        with self.assertRaisesRegex(qh_target.NotThere, "not on the screen"):
            self.f.find(["Finish"])  # it could be a spinner: all of the 10 s
        self.assertGreater(self.now - start, 9)

    def test_a_slow_reader_knows_a_video_too(self):
        self.video, self.read_s = (150, 150, 600, 350), 0.6
        self.assertEqual(self.click("Next").box[:2], (700, 600))

    def test_a_page_that_loads_for_long_with_a_big_spinner(self):
        self.click("Next")
        self.show(("Loading", 460, 400), ("Page 1", 200, 100))
        self.video, start = (460, 300, 64, 64), self.now

        def loaded():
            self.video = None
            self.show(("Finish", 500, 600), ("Page 2", 200, 100))
        self.later.append((self.now + 6, loaded))
        self.click("Finish")
        self.assertGreater(self.now, start + 6)

    def test_a_list_that_grows_for_long(self):
        """It is no video: what it pushes down does not stand still."""
        def down(y):
            self.show(("Archive", 300, y), ("Page 1", 200, 100))
            if y < 500:
                self.later.append((self.now + 0.05, lambda: down(y + 5)))
        down(150)
        self.assertEqual(self.f.find(["Archive"]).box[1], 500)

    def test_the_screen_gets_another_size(self):
        self.video = (150, 150, 600, 350)
        self.click("Next")
        self.video = None
        self.picture = np.pad(self.picture, ((0, 360), (0, 640), (0, 0)))
        self.assertEqual(self.f.find(["Page 1"]).box[:2], (200, 100))

    def test_a_dimmed_page_with_a_video_is_no_new_page(self):
        self.video = (100, 50, 800, 330)  # all other texts are on it
        self.show(("Next", 700, 600), ("Page 1", 200, 100), ("One", 300, 200))
        self.click("Next")
        a = self.picture.copy()
        marks = (a[..., 0] == 1)
        a[~marks] = a[~marks] * 0.8
        self.picture = a
        with self.assertRaises(qh_target.NotThere):
            self.f.find(["Next"])

    def test_a_label_on_the_video(self):
        self.video = (150, 50, 700, 600)
        self.assertEqual(self.click("Next").box[:2], (700, 600))
        self.assertLess(self.now, 3)

    def test_the_same_next_beside_a_video_is_not_clicked_twice(self):
        self.video = (150, 150, 600, 350)
        self.click("Next")
        with self.assertRaisesRegex(qh_target.NotThere, "changed after"):
            self.f.find(["Next"])
        self.show(("Next", 700, 600), ("Page 2", 200, 100))
        self.click("Next")

    def test_a_video_that_drifts_and_one_that_ends(self):
        r, none = qh_target.Restless(), np.zeros((40, 80), bool)
        for i in range(30):  # one square, ever further to the right
            cells = none.copy()
            cells[10, i * 2] = True
            r.see(cells, i * 0.1 - 0.1, i * 0.1)
        self.assertTrue(r.mask(none.shape)[10, 58])
        self.assertFalse(r.mask(none.shape)[30, 58])
        r.see(none, 3.5, 3.6)
        r.see(none, 3.6, 3.7)
        cells = none.copy()
        cells[10, 58] = True
        r.see(cells, 3.7, 3.8)  # a menu, say
        self.assertFalse(r.mask(none.shape)[10, 58])

    def test_words_that_never_stand_still_are_not_called_missing(self):
        def jump(n):
            self.show(("Archive", 300 + 40 * (n % 2), 200))
            self.later.append((self.now + 0.01, lambda: jump(n + 1)))
        jump(0)
        with self.assertRaisesRegex(qh_target.NotThere, "did not stand still"):
            self.f.find(["Archive"], wait_s=0.5)

    def test_moving_target(self):
        """A list that still grows pushes the button down."""
        def down(y):
            self.show(("Archive", 300, y), ("Page 1", 200, 100))
            if y < 400:
                self.later.append((self.now + 0.05, lambda: down(y + 20)))
        down(200)
        self.assertEqual(self.f.find(["Archive"]).box[1], 400)


@unittest.skipIf(np is None, "needs numpy")
class AreaTests(unittest.TestCase):
    """A field for many lines, below its label or right of it."""

    def field(self, box, fill=None, label=(100, 100, 80, 14)):
        a = np.full((700, 900, 3), 240, np.uint8)
        x, y, w, h = box
        a[y:y + h, x:x + w] = 120
        a[y + 1:y + h - 1, x + 1:x + w - 1] = 255
        if fill:
            for n in range(y + 10, y + h - 10, fill):
                a[n:n + 8, x + 10:x + w - 10:2] = 0
        return qh_text.field_of(a, label)

    def test_empty_ones(self):
        for box in ((100, 122, 500, 120), (100, 122, 500, 380),
                    (200, 98, 500, 200)):
            got = self.field(box)
            self.assertIsNotNone(got, box)
            self.assertTrue(all(abs(p - q) < 4 for p, q in zip(got, box)))

    def test_not_a_list_nor_one_that_is_far_away(self):
        self.assertIsNone(self.field((100, 122, 500, 200), fill=20))
        self.assertIsNone(self.field((100, 260, 500, 200)))
        self.assertIsNone(self.field((90, 60, 500, 300)))  # it is around it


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

    def test_a_click_that_finds_nothing_shows_the_screen(self):
        why = q.err_result("'Save' is not on the screen.")
        with mock.patch.object(q, "target_by_words", return_value=(None, why)):
            for tool, args in (("click", {"text": "Save"}),
                               ("type_text", {"field": "Name", "text": "A"})):
                for look, kinds in ((True, ["text", "image", "text"]),
                                    (False, ["text"])):
                    r = q.TOOL_FUNCS[tool](dict(args, look_after=look), self.ctx)
                    self.assertTrue(r["isError"])
                    self.assertEqual([c["type"] for c in r["content"]], kinds)
                    self.assertIn("'Save' is not", r["content"][0]["text"])

    def test_words_are_checked_before_anything_runs(self):
        for args in ({"text": ""}, {"text": []}, {"text": 5},
                     {"text": "A", "points": [[1, 1]]},
                     {"text": "A", "field": "B"}, {"text": "A", "wait_ms": -1}):
            self.assertTrue(self.call("click", **args)[1], args)


if __name__ == "__main__":
    unittest.main()
