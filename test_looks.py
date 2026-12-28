"""Lettering that is hard to read: pixel fonts in any size, outlines, windows
where something always moves, rows of the same buttons, and letters learned
from a click. The lettering is drawn by gym/letters.py; nothing real is
touched, clicked or looked at."""

import ast
import json
import os
import shutil
import signal
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(1, os.path.join(HERE, "gym"))

try:
    import numpy as np
    from PIL import Image
    import letters
except ImportError:
    np = None

import qh_labels
import qh_looks
import qh_rows
import qh_still
import qh_target
import qh_text
import qwen_hands as q

NO_READER = np is None or qh_text.Reader(workers=1).error()


def bitmap(text, font="small"):
    """The words in the pixels of the font, True = ink."""
    glyphs = letters.pixel_font(font)
    tall = len(next(iter(glyphs.values())))
    parts = []
    for c in text:
        parts += [glyphs[c] if c != " " else np.zeros((tall, 3), bool),
                  np.zeros((tall, 1), bool)]
    return np.concatenate(parts[:-1], axis=1)


def drawn(small, size, soft=False, start=0.0):
    """That bitmap with font pixels of any size, dark on white, 0-255."""
    small = np.pad(small, 4).astype(np.float32)
    sides = []
    for n in small.shape:
        m = int(n * size) - 1
        at = (np.arange(m) + 0.5 + start) / size
        side = np.zeros((m, n), np.float32)
        if soft:
            at = np.clip(at - 0.5, 0, n - 1.001)
            low = at.astype(int)
            side[np.arange(m), low] = 1 - (at - low)
            side[np.arange(m), low + 1] = at - low
        else:
            side[np.arange(m), np.clip(at.astype(int), 0, n - 1)] = 1
        sides.append(side)
    ink = sides[0] @ small @ sides[1].T
    return (255 - 255 * ink).round().astype(np.uint8)


def finder_of(frames, reader=None):
    """A Finder that sees one picture after the other; waiting costs none."""
    now, turn = [0.0], [0]

    def grab(rect=None):
        turn[0] += 1
        a = frames[turn[0] % len(frames)]
        if rect:
            x, y, w, h = (int(v) for v in rect)
            a = a[y:y + h, x:x + w]
        return a, 1.0

    def nap(seconds):
        now[0] += seconds
    h, w = frames[0].shape[:2]
    return qh_target.Finder(grab, lambda: (0, 0, w, h), lambda: False, nap,
                            reader=reader or qh_text.Reader(workers=2),
                            clock=lambda: now[0])


@unittest.skipIf(np is None, "needs numpy and Pillow")
class FontPixelTests(unittest.TestCase):
    """The size of a font's own pixels, whatever the window's scale."""

    def test_found_in_any_scaling(self):
        for size in (1.6, 2.0, 2.57, 3.0, 4.34):
            for soft in (False, True):
                gray = drawn(bitmap("Golden Gloves"), size, soft, 0.3)
                grid = qh_looks.grid_of(gray)
                self.assertIsNotNone(grid, (size, soft))
                self.assertAlmostEqual(grid.size, size, delta=0.03 * size,
                                       msg=(size, soft))

    def test_the_same_letter_has_the_same_shape_in_every_size(self):
        shapes = set()
        for size, soft in ((2.0, False), (2.57, False), (3.4, True)):
            gray = drawn(bitmap("Buy max"), size, soft)
            grid = qh_looks.grid_of(gray)
            shapes.add(tuple(m.key for m in qh_looks.marks_of(gray, grid)))
        self.assertEqual(len(shapes), 1)

    def test_ordinary_lettering_has_none(self):
        name = next((n for n in letters.ORDINARY if n in letters.fonts()),
                    None)
        if name is None:
            self.skipTest("no ordinary font of the test set is here")
        for size in (9, 11, 14, 18):
            for text in ("Notifications", "Save as", "Buy max", "Open file"):
                mask = np.pad(letters.mask_of(text, name, size), 6)
                gray = (255 - 255 * mask).astype(np.uint8)
                self.assertIsNone(qh_looks.grid_of(gray), (size, text))

    def test_usual_sizes_belong_to_several_lines(self):
        right = [(0.01, 2.6), (0.02, 1.3)]
        sizes = qh_looks.usual_sizes([right] * 6 + [[(0.01, 5.1)]])
        self.assertEqual([round(s, 1) for s in sizes], [2.6])


@unittest.skipIf(np is None, "needs numpy and Pillow")
class PictureTests(unittest.TestCase):
    def test_letters_without_their_outline(self):
        cut = np.empty((30, 60, 3), np.uint8)
        cut[:] = (90, 140, 70)
        cut[6:24, 8:20], cut[6:24, 30:50] = (10, 10, 14), (10, 10, 14)
        cut[8:22, 10:18], cut[8:22, 32:48] = (250, 250, 250), (250, 250, 250)
        ink = qh_text.without_outline(cut)[qh_text.MARGIN:-qh_text.MARGIN,
                                           qh_text.MARGIN:-qh_text.MARGIN]
        self.assertEqual(np.argwhere(ink < 128).min(axis=0).tolist(), [8, 10])
        self.assertEqual(np.argwhere(ink < 128).max(axis=0).tolist(),
                         [21, 47])

    def test_plain_letters_have_none(self):
        cut = np.empty((30, 60, 3), np.uint8)
        cut[:] = (240, 240, 240)
        cut[8:22, 10:18] = (30, 30, 40)
        self.assertIsNone(qh_text.without_outline(cut))

    def test_what_moved_gets_a_plain_colour(self):
        def frame(at):
            a = np.zeros((120, 200, 3), np.uint8)
            a[:] = (60, 90, 40)
            a[:, at:at + 40] = (200, 160, 30)      # something slides by
            a[40:80, 60:140] = (180, 180, 200)     # a button
            a[55:65, 80:120] = (20, 20, 20)        # its words
            return a
        moving = qh_still.Moving()
        frames = [frame(20 * i) for i in range(6)]
        for i, full in enumerate(frames):
            moving.add(0.1 * i, full, [(0, 0, 200, 120)])
        self.assertTrue(moving.due(0.5))
        picture, still = moving.picture(0.5, frames[-1])
        self.assertTrue(still[40:80, 60:140].all())
        self.assertFalse(still[10, 100])
        self.assertTrue((picture[40:80, 60:140] ==
                         frames[0][40:80, 60:140]).all())
        self.assertFalse(moving.due(0.6))  # not again at once


class WaitTests(unittest.TestCase):
    """Waiting for words in a window where something moves. The time is
    pretended, and so is the reader: each label is a box whose corner pixel
    says which one it is."""

    PLACE = (0, 0, 900, 700)
    HARD = ("OK",)  # only a closer look reads this one

    def setUp(self):
        self.now, self.names, self.timer = 0.0, [], 0
        self.show = lambda t: self.screen(())
        self.f = qh_target.Finder(
            self.grab, lambda: self.PLACE, lambda: False, self.nap,
            reader=self, clock=lambda: self.now)

    def screen(self, labels, turned=None, size=110, at=(600, 60)):
        """[(text, x, y)] and, with `turned`, something that moves under
        them: a wheel at the side, or as large as a sky."""
        a = np.full((700, 900, 3), 60, np.uint8)
        if turned is not None:
            x, y = at
            seen = a[y:y + size, x:x + size]
            seen[:] = np.random.default_rng(int(turned * 1000)).integers(
                70, 160, seen.shape)
        for text, x, y in labels:
            if text not in self.names:
                self.names.append(text)
            n = self.names.index(text) + 1
            box = a[y:y + 14, x:x + 8 * len(text)]
            box[np.random.default_rng(n).random(box.shape[:2]) < 0.5] = 230
            a[y, x] = (1, 20 * n, 77)  # another label differs clearly
        return a

    def grab(self, rect=None):
        self.now += 0.01
        a = self.show(self.now)
        if rect:
            x, y, w, h = rect
            a = a[y:y + h, x:x + w]
        return a.copy(), 1.0

    def nap(self, seconds):
        self.now += seconds

    def read(self, rgb, scale=1.0, stop=None, hard=False):
        ys, xs = np.nonzero((rgb[..., 0] == 1) & (rgb[..., 2] == 77))
        out = []
        for y, x in zip(ys, xs):
            text = self.names[rgb[y, x, 1] // 20 - 1]
            if hard or text not in self.HARD:
                out.append(qh_text.Piece(
                    text, int(x), int(y), 8 * len(text), 14, 95,
                    ((text, int(x), 8 * len(text)),)))
        return out

    def again(self, rgb, labels, scale=1.0, stop=None):
        """The closer look: nothing more to see in ordinary lettering."""
        return self.read(rgb, hard=True) if set(labels) & set(
            self.HARD) else None

    def click(self, *words, **kw):
        t = self.f.find(list(words), **kw)
        self.f.note((int(t.x), int(t.y)), t)
        return t

    # the tests
    def test_words_on_a_page_that_came_up_in_two_steps(self):
        for one, two in ((0.1, 0.3), (0.1, 0.4), (0.2, 0.5), (0.1, 0.6),
                         (0.3, 0.7)):
            for word in "Booked", "OK":
                with self.subTest(one=one, two=two, word=word):
                    self.setUp()
                    self.show = lambda t: self.screen(
                        [("Book it", 40, 300)] if t < one else
                        [("Loading", 40, 300)] if t < two else
                        [(word, 40, 300), ("Code", 40, 350)])
                    self.f.see()
                    self.f.note((60, 305))
                    self.f.find([word])
                    self.assertLess(self.now, two + 0.6)

    def test_a_small_word_where_the_moving_thing_has_gone(self):
        for until in (0.3, 0.35, 0.4, 0.45, 0.5, 0.8):
            with self.subTest(until=until):
                self.setUp()
                self.show = lambda t: self.screen(
                    [("Order", 40, 60)] + [("OK", 624, 84)] * (t >= until),
                    t if t < until else None, 60)
                self.f.see()
                self.f.note((60, 305))
                self.f.find(["OK"])
                self.assertLess(self.now, until + 0.6)

    def test_a_page_that_loads_for_long(self):
        for size in 60, 110, 300:
            for until in 1, 2, 4, 6, 9:
                with self.subTest(size=size, until=until):
                    self.setUp()
                    self.show = lambda t: self.screen(
                        [("Please wait", 40, 300)], t, size) if t < until \
                        else self.screen([("Booked", 40, 300)])
                    self.f.see()
                    self.f.note((60, 205))
                    self.f.find(["Booked"], seen_only=True)
                    self.assertLess(self.now, until + 0.6)

    def test_no_label_of_a_page_that_is_about_to_go(self):
        """Not even when what moves is large, or is behind the label."""
        for size, at in ((60, (600, 60)), (110, (600, 60)), (300, (500, 60)),
                         (300, (20, 200))):
            for until in 0.3, 0.4, 0.5, 0.6:
                with self.subTest(size=size, at=at, until=until):
                    self.setUp()
                    self.show = lambda t: self.screen(
                        [("Continue", 40, 60), ("Details", 40, 300)] if
                        t < until else
                        [("Pay now", 40, 60), ("Details", 500, 450)],
                        t, size, at)
                    self.f.see()
                    self.f.note((60, 65))
                    self.assertEqual(self.f.find(["Details"]).box[:2],
                                     (500, 450))

    def test_a_label_beside_what_always_moves(self):
        for size, at in ((110, (600, 60)), (300, (500, 60)),
                         (300, (20, 200))):
            with self.subTest(size=size, at=at):
                self.setUp()
                self.show = lambda t: self.screen(
                    [("Continue", 40, 60), ("Details", 40, 300)], t, size, at)
                self.assertEqual(self.click("Details").box[:2], (40, 300))
                self.assertLess(self.now, 0.6)
                self.assertEqual(self.click("Continue").box[:2], (40, 60))

    def test_the_same_button_is_not_clicked_twice(self):
        """What changes all the time is no sign that the click did it."""
        self.show = lambda t: self.screen(
            [("Next", 40, 60), ("Page 1", 40, 300),
             ("0:%02d" % (t * 20 % 5), 620, 80)], t)
        self.click("Next")
        with self.assertRaisesRegex(qh_target.NotThere, "changed after"):
            self.f.find(["Next"])

    def test_the_next_step_sees_what_had_just_come_up(self):
        """It was blank in the picture that the first step went by."""
        for since in 0.05, 0.1, 0.15, 0.2, 0.25:
            with self.subTest(since=since):
                self.setUp()
                self.show = lambda t: self.screen(
                    [("Next", 40, 60)] + [("Booked", 40, 300)] * (t > since),
                    t)
                self.click("Next")
                stopped = self.now
                self.show = lambda t: self.screen(
                    [("Next", 40, 60), ("Booked", 40, 300)], stopped)
                self.f.find(["Booked"])
                self.assertLess(self.now, stopped + 1.2)


class LetterTests(unittest.TestCase):
    """Which letter a shape is, from all readings of a window."""

    class Engine:
        words = {"red", "use", "sell", "shield", "stone", "key", "bone"}

        def valid(self, word):
            return word.lower() in self.words

        def letters(self, gray):
            return []

    def line(self, text, x=0):
        """A Line whose letters each have a shape of their own."""
        marks, at = [], x
        for c in text:
            if c != " ":
                marks.append(qh_looks.Mark(at, at + 6, shape(c)))
            at += 8 if c != " " else 6
        return qh_text.Line([(text, x, at - x, 95)], 2.0, marks, [])

    def lettering(self, votes):
        out = qh_looks.Lettering()
        out.votes = {shape(c): dict(v) for c, v in votes.items()}
        return out

    def votes(self, text, **others):
        votes = {c: {c: 3.0} for c in text if c != " "}
        votes.update(others)
        return votes

    def test_the_words_of_the_window_settle_a_letter(self):
        # every e was read as an a more often than as an e
        text = "Red Use Sell Shield Stone Key Bone"
        lettering = self.lettering(self.votes(
            text, e={"a": 3.0, "e": 1.5}))
        lines = [self.line(w) for w in text.split()]
        self.assertEqual(lettering.letter(shape("e")), "a")
        lettering.settle(lines, self.Engine())
        self.assertEqual(lettering.letter(shape("e")), "e")
        run = qh_looks.words_of(lines[1].marks)[0]
        self.assertTrue(qh_looks.can_be("Use", run, lettering, self.Engine()))
        self.assertFalse(qh_looks.can_be("Usa", run, lettering,
                                         self.Engine()))

    def test_one_shape_cannot_be_two_letters(self):
        lettering = self.lettering(self.votes("Bots"))
        run = self.line("Boots").marks
        self.assertTrue(qh_looks.can_be("Boots", run, lettering,
                                        self.Engine()))
        self.assertFalse(qh_looks.can_be("Boats", run, lettering,
                                         self.Engine()))

    def test_a_digit_must_be_sure(self):
        lettering = self.lettering(self.votes("Level", x={"8": 2.0,
                                                          "3": 1.8}))
        run = self.line("Levelx").marks
        self.assertTrue(qh_looks.can_be("Level8", run, lettering,
                                        self.Engine()))
        self.assertFalse(qh_looks.can_be("Level3", run, lettering,
                                         self.Engine()))

    def test_a_click_teaches_letters(self):
        text = "Red Use Sell"
        lettering = self.lettering(self.votes(text, U={"l": 2.0}))
        lines = [self.line(w) for w in text.split()]
        self.assertFalse(qh_looks.can_be(
            "Use", lines[1].marks, lettering, self.Engine()))
        self.assertTrue(lettering.teach(["Use"], [lines[1].marks], lines,
                                        self.Engine()))
        self.assertTrue(qh_looks.can_be(
            "Use", lines[1].marks, lettering, self.Engine()))

    def test_a_wrong_name_teaches_nothing(self):
        text = "Red Use Sell Shield Stone Key Bone"
        lettering = self.lettering(self.votes(text))
        lines = [self.line(w) for w in text.split()]
        for wrong in ("Usa", "Buy", "Uss"):
            self.assertFalse(lettering.teach([wrong], [lines[1].marks], lines,
                                             self.Engine()), wrong)
        self.assertEqual(lettering.taught, {})

    def test_kept_for_the_next_time(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = os.path.join(folder, "looks", "game.json")
        lettering = self.lettering(self.votes("Red", e={"a": 9.0, "e": 3.0}))
        lettering.taught = {shape("d"): "d"}
        lettering.save(path)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        again = qh_looks.Lettering.load(path)
        self.assertEqual(again.taught, lettering.taught)
        self.assertEqual(again.shares(shape("e")), lettering.shares(
            shape("e")))
        with open(path, "w") as f:
            json.dump({"votes": {"no shape": {"a": 1}}}, f)
        self.assertEqual(qh_looks.Lettering.load(path).votes, {})


def shape(letter):
    """A made-up shape for each letter: its code in bits."""
    bits = [int(b) for b in format(ord(letter), "08b")]
    rows = np.array([[1, 1, 1, 1]] + [bits[:4], bits[4:]] +
                    [[1, 0, 0, 1]], bool)
    return "4x4:" + np.packbits(rows).tobytes().hex()


@unittest.skipIf(NO_READER, "no text can be read here")
class HardLetteringTests(unittest.TestCase):
    """The whole way, on pictures of made-up programs."""

    def ask(self, screen, frames=None, count=99):
        find = finder_of(frames or [screen.picture()])
        right = there = 0
        for words, near, box in screen.asks[:count]:
            try:
                t = find.find([words], near and [near], wait_s=1.2)
            except qh_target.NotThere:
                there += box is not None
                continue
            self.assertIsNotNone(box, (words, near, t))
            self.assertTrue(
                box[0] - 12 <= t.x <= box[0] + box[2] + 12 and
                box[1] - 8 <= t.y <= box[1] + box[3] + 8, (words, near, t))
            there += 1
            right += 1
        return right, there

    def test_a_shop_in_a_pixel_font(self):
        right, there = self.ask(letters.screen("shop", "small", "night", 3))
        self.assertGreaterEqual(right, 0.95 * there)

    def test_between_whole_sizes_with_little_contrast(self):
        right, there = self.ask(letters.screen("bag", "small", "pale", 2))
        self.assertGreaterEqual(right, 0.9 * there)

    def test_a_window_where_something_always_moves(self):
        how = "settings", "small", "lively", 4
        right, there = self.ask(letters.screen(*how), [
            letters.screen(*how, frame=n).picture() for n in range(8)], 20)
        self.assertGreaterEqual(right, 0.9 * there)

    def test_a_click_at_a_place_teaches_its_words(self):
        """Letters no reader knows: a cipher of the font."""
        font = letters.pixel_font("small")
        glyphs = dict(font, **{a: font[b] for a, b in zip("aeiou", "eioua")})
        with mock.patch.object(letters, "pixel_font", lambda name: glyphs):
            screen = letters.screen("shop", "small", "wood", 1)
        full = screen.picture()
        find = finder_of([full])
        box = next(b for w, n, b in screen.asks if w == "Buy max" and b)
        find.before_lesson((box[0] + box[2] / 2, box[1] + box[3] / 2),
                           ["Buy max"])
        self.assertIn("'Buy max' is found by its words", find.learn())
        rows = [(n, b) for w, n, b in screen.asks
                if w == "Buy max" and n and b]
        self.assertGreater(len(rows), 3)
        pieces = find.see()
        self.assertGreaterEqual(sum(p.text == "Buy max" for p in pieces),
                                len(rows))


@unittest.skipIf(NO_READER, "no text can be read here")
class WholeLabelTests(unittest.TestCase):
    """Labels whose letters touch: known again by their picture."""

    def window(self):
        """"On" is one shape here, which is read as "0"."""
        screen = letters.screen("settings", "terminus", "smooth", 4)
        ons = [b for w, n, b in screen.asks if w == "On" and n and b]
        return screen.picture(), ons

    def lesson(self, find, box, words):
        find.before_lesson((box[0] + box[2] / 2, box[1] + box[3] / 2),
                           [words])
        return find.learn()

    def test_one_click_shows_all_of_them(self):
        full, ons = self.window()
        find = finder_of([full])
        self.assertGreater(len(ons), 5)
        with self.assertRaises(qh_target.NotThere):
            find.find(["On"], ["Music"], wait_s=0.5)
        self.assertIn("'On' is found by its words",
                      self.lesson(find, ons[0], "On"))
        rows = [n for w, n, b in letters.screen(
            "settings", "terminus", "smooth", 4).asks if w == "On" and b]
        for near, box in zip(rows, ons):
            if near == "Vertical sync":
                continue  # read as "sunc", which is another lesson
            t = find.find(["On"], [near], wait_s=0.5)
            self.assertLess(abs(t.x - box[0] - box[2] / 2), 12, near)
            self.assertLess(abs(t.y - box[1] - box[3] / 2), 8, near)

    def test_it_is_kept_for_the_next_time(self):
        full, ons = self.window()
        with tempfile.TemporaryDirectory() as folder:
            find = finder_of([full])
            find.reader.program, find.reader.store = "a", folder
            self.lesson(find, ons[0], "On")
            again = finder_of([full])
            again.reader.program, again.reader.store = "a", folder
            self.assertTrue(again.find(["On"], ["Music"], wait_s=0.5))
            other = finder_of([full])  # not in another program
            other.reader.program, other.reader.store = "b", folder
            with self.assertRaises(qh_target.NotThere):
                other.find(["On"], ["Music"], wait_s=0.5)

    def test_not_when_the_wrong_thing_was_clicked(self):
        """What was read there says something else, or is too short."""
        screen = letters.screen("settings", "terminus", "smooth", 4)
        full, there = screen.picture(), {}
        for words, _, box in screen.asks:
            if box:
                there.setdefault(words, box)
        find = finder_of([full])
        find.see()
        for clicked, said in (("Music", "Subtitles"), ("Save", "Cancel"),
                              ("On", "Chat filter"), ("Cancel", "Save"),
                              ("Reset all", "Off")):
            self.assertIn("could not be learned",
                          self.lesson(find, there[clicked], said))

    def test_a_name_with_a_count_that_changes(self):
        """The name is learned, not the line: "(3/50)" is "(4/50)" next."""
        def screen(count):
            page = np.full((200, 700, 3), 235, np.uint8)
            for y, name in ((30, "Moat BLD"), (90, "Moat ELD")):
                for x, words in ((20, "%s %s" % (name, count)), (560, "Buy")):
                    ink = np.kron(bitmap(words), np.ones((2, 2))) > 0
                    h, w = ink.shape
                    page[y:y + h, x:x + w][ink] = 60
            return page
        first, then = screen("(3/50)"), screen("(4/50)")
        reader = finder_of([first]).reader
        read = [(p.text, p.y) for p in reader.read(first)]
        lines = reader._marked(first, ("Moat BLD",), 1.0, None, (60, 40))
        row = [line for line in lines if line[0][1] < 60]
        self.assertTrue(reader._show(first, lines, row[:1], "Moat BLD", 1.0,
                                     60), read)
        ink = [(box, reader._ink(then, box, 1.0)) for box, _, _ in
               reader._marked(then, ("Moat BLD",), 1.0, None, (60, 40))]
        seen = [box[1] for box, line in ink
                if reader.lettering.label(line, ["Moat BLD"])]
        self.assertEqual(len(seen), 1)
        self.assertLess(seen[0], 60)

    def test_the_name_beside_it_only_when_that_is_what_was_read(self):
        """The clicked label has a point that says which line it is. The one
        beside it has none: a line of its width that was read as something
        else, or not at all, is not it."""
        line = np.kron(np.pad(bitmap("Bone Key"), 3), np.ones((2, 2))
                       ).astype(np.float32)
        for text, sure, clicked, learned in (
                ("Bone Key", 95, None, True), ("Bore Kev", 70, None, True),
                ("iJJ J", 30, None, False), ("iJJ J", 30, 40, True),
                ("Iron Lamp", 95, 40, False), ("Iron Lamp", 95, None, False)):
            read = [(text, 6, line.shape[1] - 12, sure)]
            look = qh_labels.where("Bone Key", line, read, 1.2, lambda a, b:
                                  qh_text.misread(qh_text.seen_as(a),
                                                  qh_text.seen_as(b), 99),
                                  clicked)
            self.assertEqual(look is not None, learned, (text, clicked))

    def test_a_lesson_where_something_always_moves(self):
        """Letters are learned from what stands still, not from one moment
        of the background behind them."""
        chance, frames = np.random.default_rng(1), []
        ink = np.kron(bitmap("Bone Key"), np.ones((2, 2))) > 0
        for _ in range(8):
            sky = np.kron(chance.integers(0, 255, (10, 16, 3)),
                          np.ones((40, 40, 1))).astype(np.uint8)
            sky[200:200 + len(ink), 300:300 + len(ink[0])][ink] = 250
            frames.append(sky)

        def apart(a, b):
            return (abs(a.astype(int) - b) > 8).any(axis=2).mean()
        find = finder_of(frames)
        with self.assertRaises(qh_target.NotThere):
            find.find(["Nothing"], wait_s=1.2)
        seen = []
        for _ in range(2):
            find.before_lesson((310, 205), ["Bone Key"])
            seen.append(find.lesson[0])
        self.assertGreater(apart(*frames[:2]), 0.9)
        self.assertLess(apart(*seen), 0.05)

    def test_what_the_ai_is_told(self):
        full, _ = self.window()
        find = finder_of([full])
        for got, told in (
                ([True, None], "'Buy' is found by its words from now on"),
                ([True, True], "'Buy' is found by its words from now on"),
                ([True, False], "'Buy' is found by its words from now on; "
                 "'Moat BLD' beside it could not be learned"),
                ([None, True], "'Moat BLD' is found by its words from now on; "
                 "what stands there could not be learned as 'Buy'"),
                ([False, False],
                 "what stands there could not be learned as 'Buy'")):
            find.before_lesson((300, 300), ["Buy"], ["Moat BLD"])
            with mock.patch.object(find.reader, "teach", return_value=got):
                self.assertEqual(find.learn(), told)

    def test_not_the_name_of_another_entry(self):
        """The button in the row of one entry was clicked, but named with the
        next one, which can be read where it is."""
        screen = letters.screen("bag", "small", "night", 2)
        rows = {}
        for words, near, box in screen.asks:
            if near and box:
                rows.setdefault(near, (words, box))
        full = screen.picture()
        find = finder_of([full])
        find.see()
        for name, other, learned in (
                ("Old Sword", "Ice Sword", False),
                ("Cold Ring", "Gold Ring", False),
                ("Gold Ring", "Cold Ring", False),
                ("Iron Shield", "Iron Shield", True)):
            words, box = rows[name]
            got = find.reader.teach(full, box[0] + box[2] / 2,
                                    box[1] + box[3] / 2, words, other)
            self.assertEqual(bool(got[1]), learned, (name, other))

    def test_one_other_letter_is_another_label(self):
        def line(words):
            ink = np.kron(np.pad(bitmap(words), 3), np.ones((2, 2)))
            return ink.astype(np.float32)
        known = qh_looks.Lettering()
        known.show("Gold Ring", qh_labels.look_of(line("Gold Ring")))
        for words in ("Gold Ring", "x Gold Ring 12", "7 Gold Ring"):
            label, x0, x1 = known.label(line(words), ["gold ring"])
            self.assertEqual(label, "Gold Ring")
            self.assertEqual(x1 - x0, 2 * bitmap("Gold Ring").shape[1])
        for words in ("Cold Ring", "Gold King", "Gold Rings", "Bold Ring",
                      "Gold Rinq", "x Cold Ring 12"):
            self.assertIsNone(known.label(line(words), ["Gold Ring"]), words)


class NamesTests(unittest.TestCase):
    def test_no_name_is_defined_twice(self):
        """A second constant of the same name silently changed how letters are
        read, far away from it."""
        for module in (qh_labels, qh_looks, qh_rows, qh_still, qh_target,
                       qh_text):
            with open(module.__file__, encoding="utf-8") as f:
                body = ast.parse(f.read()).body
            names = [n.name for n in body
                     if isinstance(n, (ast.FunctionDef, ast.ClassDef))] + [
                n.id for a in body if isinstance(a, ast.Assign)
                for t in a.targets for n in ast.walk(t)
                if isinstance(n, ast.Name)]
            twice = {n for n in names if names.count(n) > 1}
            self.assertFalse(twice, module.__name__)


class MisreadingTests(unittest.TestCase):
    def test_letters_that_look_alike_only_in_the_other_size(self):
        def same(wanted, read):
            return qh_text.misreading(wanted.split(), read.split(),
                                      [80] * len(read.split())) is not None
        for wanted, read in (("Feather Boots", "Leather Boots"),
                             ("Critical Chance", "Critical Change"),
                             ("Header", "Reader"), ("Heading", "Reading"),
                             ("Filling", "Tilling")):
            self.assertFalse(same(wanted, read), (wanted, read))
        for wanted, read in (("Counter", "Gounter"), ("Notifications",
                             "Notificatlons"), ("Morning", "Morninq"),
                             ("Leather", "Ieather"), ("Station", "Slation")):
            self.assertTrue(same(wanted, read), (wanted, read))


class PartOfALabelTests(unittest.TestCase):
    """The first word of a label is no label: "Reset" is not "Reset all"."""

    def button(self):
        """A picture of a button in a pixel font with a wide space."""
        how = "settings", "block", "lively", 41
        x, y, w, h = next(box for words, _, box in letters.screen(*how).asks
                          if words == "Reset all")
        return letters.screen(*how).picture()[y - 30:y + h + 30,
                                              x - 30:x + w + 30]

    def labels(self, reader, words):
        rgb = self.button()
        pieces = reader.again(rgb, (words,)) or reader.read(rgb)
        return [m.piece for m in qh_text.find_words(pieces, words)
                if m.rank >= 2]

    def test_a_short_word_of_unknown_size_belongs_to_the_one_before(self):
        reader = qh_text.Reader(workers=2)
        self.assertEqual(self.labels(reader, "Reset"), [])
        # "ALL" is too short to tell the size of the font's pixels by itself
        reader.lettering.no_sizes = [3.0]
        self.assertEqual(self.labels(reader, "Reset"), [])
        self.assertEqual(len(self.labels(reader, "Reset all")), 1)

    def test_a_scrap_does_not_vote_out_the_size_that_the_lines_have(self):
        how = "settings", "block", "lively", 41
        frames = [letters.screen(*how, frame=n).picture() for n in range(6)]
        high, wide = frames[0].shape[:2]
        reader = qh_text.Reader(workers=2)
        for start in range(4):
            moving = qh_still.Moving()
            for k in range(3):
                moving.add(k * 0.1, frames[start + k], [(0, 0, wide, high)])
            reader.again(moving.picture(0.3, frames[start + 2])[0], ("Reset",))
        self.assertEqual(reader.lettering.no_sizes, [])

    def test_plus_one_is_part_of_a_name(self):
        for text, asked, rank in (
                ("Iron Sword +1", "Iron Sword", 1), ("Potion +10", "Potion", 1),
                ("Iron Sword +1", "Iron Sword +1", 3), ("Inbox 1", "Inbox", 2),
                ("Buy \u00d710", "Buy", 1), ("Sound \u00d7", "Sound", 2),
                ("+ New", "New", 3), ("New +", "New", 3),
                ("Save Ctrl+S", "Save", 2), ("Inbox 12", "Inbox", 2)):
            found = qh_text.find_words([piece(text, 60, 100)], asked)
            self.assertEqual([m.rank for m in found][:1], [rank],
                             (text, asked))
        found = qh_text.find_words([piece("Iron Sword", 60, 100)],
                                   "Iron Sword +1")
        self.assertEqual([m for m in found if m.rank >= 2], [])


class FirstLookTests(unittest.TestCase):
    """The search for the pixels of a font takes longer than reading a line:
    ordinary windows do without it."""

    def read(self, *how, **more):
        """(what was read, how many lines were searched, the reader)."""
        reader, plain, searched = qh_text.Reader(workers=2), \
            qh_looks.grid_of, []

        def grid_of(gray, about=None):
            searched.append(gray.shape)
            return plain(gray, about)
        for name, value in more.items():
            setattr(reader.lettering, name, value)
        with mock.patch.object(qh_looks, "grid_of", grid_of):
            pieces = reader.read(letters.screen(*how).picture())
        return [(p.text, p.x, p.y) for p in pieces], len(searched), reader

    def test_an_ordinary_window(self):
        font = next(f for f in letters.ORDINARY if f in letters.fonts())
        texts, searched, reader = self.read("settings", font, "paper", 20)
        self.assertGreater(len(texts), 20)
        self.assertLessEqual(searched, 6)
        self.assertFalse(reader.lettering.drawn)

    def test_the_side_of_a_frame_is_no_letter(self):
        a = np.full((60, 200, 3), 250, np.uint8)
        a[10:32, 20:21] = 40   # left of an icon, 22 px high
        a[14:24, 80:82] = 40   # an "I", as in "B I U"
        self.assertEqual([b[0] // 10 for b in qh_text.find_pieces(a)], [7])

    def test_a_thin_letter_alone_is_not_the_side_of_a_frame(self):
        # else 'Slot' would be the whole label where 'Slot I' stands
        for font, size, text in (("small", 24, "Slot I"),
                                 ("small", 28, "Slot 1"),
                                 ("cantarell", 18, "Slot 1"),
                                 ("wide7", 28, "Slot l")):
            if font not in letters.fonts():
                continue
            ink = letters.mask_of(text, font, size)
            a = np.full((ink.shape[0] + 40, ink.shape[1] + 60, 3), 250.0)
            a[20:-20, 30:-30] -= 210 * ink[..., None]
            end = 30 + int(np.flatnonzero((ink > 0.4).any(axis=0))[-1])
            boxes = qh_text.find_pieces(a.astype(np.uint8))
            self.assertGreaterEqual(max(b[2] for b in boxes), end - 1,
                                    (font, size, text))

    def test_a_browser_after_a_page_with_a_pixel_font(self):
        ordinary = next(f for f in letters.ORDINARY if f in letters.fonts())
        reader = qh_text.Reader(workers=2)
        for kind, font, style, drawn in (
                ("settings", "small", "night", True),
                ("settings", ordinary, "paper", False),
                ("bag", "small", "night", True)):
            reader.read(letters.screen(kind, font, style, 3).picture())
            self.assertEqual(reader.lettering.drawn, drawn, (kind, font))

    def test_a_pixel_font_that_the_sample_misses(self):
        how = "bag", "small", "night", 3
        known, searched, _ = self.read(*how, drawn=True)
        self.assertGreater(searched, 10)
        found, _, reader = self.read(*how)
        self.assertEqual(found, known)
        self.assertTrue(reader.lettering.drawn)
        with mock.patch.object(qh_text, "is_drawn", lambda *_: False):
            missed, _, reader = self.read(*how)
        self.assertEqual(missed, known)
        self.assertTrue(reader.lettering.drawn)
        # one line, and it is the one that tells
        rgb = letters.screen(*how).picture()
        x, y, w, h = next(b for words, _, b in letters.screen(*how).asks
                          if words == "Gold Ring" and b)
        with mock.patch.object(qh_text, "is_drawn", lambda *_: False), \
                mock.patch.object(qh_text, "SURE", 101):
            reader = qh_text.Reader(workers=2)
            self.assertEqual(len(reader.read(
                rgb[y - 6:y + h + 6, x - 6:x + w + 6])), 1)


class SizesTests(unittest.TestCase):
    def test_a_size_that_is_the_best_of_no_line(self):
        # each has a better one of its own: this looped without end
        lines = [[(0.1, size), (0.2, 10.0)] for size in (2.0, 3.0, 4.5, 7.0)]

        def late(*_):
            raise TimeoutError("it does not end")
        before = signal.signal(signal.SIGALRM, late)
        signal.setitimer(signal.ITIMER_REAL, 2)
        try:
            self.assertEqual(qh_looks.usual_sizes(lines), [])
            self.assertEqual(qh_looks.usual_sizes(
                lines + [[(0.1, 5.0)]] * 4), [5.0])
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, before)


class ScrapTests(unittest.TestCase):
    """What stood still of a moving background hangs on the letters."""

    def test_a_line_is_as_high_as_its_letters(self):
        a = np.full((120, 300, 3), (86, 112, 82), np.uint8)
        a[40:56, 50:200] = np.where(np.random.default_rng(1).random(
            (16, 150, 1)) < 0.5, 250, (86, 112, 82))  # the letters
        a[20:40, 60:85] = a[56:90, 90:120] = (120, 96, 70)  # scraps
        found = qh_text.Piece("Subtitles", 50, 20, 150, 70, 90,
                              (("Subtitles", 50, 150),), (90,))
        clean = found._replace(text="Music", y=40, h=16)
        out = qh_text.without_scraps(a, [found, clean])
        self.assertEqual([(p.y, p.h) for p in out], [(40, 16)] * 2)
        self.assertEqual([p.text for p in out], ["Subtitles", "Music"])
        # a scrap before the only word: the click goes to the letters
        a[42:54, 10:40] = (120, 96, 70)
        out = qh_text.without_scraps(a, [found._replace(
            x=10, w=190, words=(("Subtitles", 10, 60),))])[0]
        self.assertEqual((out.x, out.w, out.words[0][1:]),
                         (50, 150, (50, 150)))


class LetteringTests(unittest.TestCase):
    def test_a_letter_that_only_the_shape_by_itself_shows(self):
        """Read as "a" in the words, but as "e" alone, and "e" makes words:
        settle() chose a letter that nobody voted for."""
        known, key = qh_looks.Lettering(), "3x3:ff80"
        known.votes[key] = {"a": 2.0}
        known.settled[key] = {"e": 1.0, "a": 0.4}
        self.assertEqual(known.letter(key), "e")


class RowTests(unittest.TestCase):
    """A button belongs to the name in its entry, not to the closest name."""

    def rows(self, buttons, details=True):
        out = []
        for i, (name, has) in enumerate(buttons):
            y = 100 + 78 * i
            out.append(piece(name, 60, y))
            if details and i % 2:  # some of the small print was not read
                out.append(piece("Gives 5 more", 60, y + 26, h=11))
            out += [piece("Buy", 700, y)] * has + [piece("On", 940, y)]
        return out

    def asked(self, pieces, words, near):
        """((x, y), None) or (None, whose it is)."""
        pieces = sorted(pieces, key=lambda p: (p.y, p.x))
        found = [m for m in qh_text.find_words(pieces, words) if m.rank >= 2]
        some, whose = qh_rows.own(
            found, qh_text.find_words(pieces, near), pieces)
        self.assertEqual(len(some), 1)
        return (None, whose) if whose else (some[0].box[:2], None)

    def test_the_other_button_stands_on_both_lines(self):
        """The name of the next entry was not read, and a scrap of something
        else makes the asked one twice as high."""
        pieces = [piece("Ice Shop", 60, 100, h=30)]
        for i in range(4):
            pieces += [piece("Buy", 700, 103 + 78 * i)] * (i > 0) + [
                piece("On", 940, 103 + 78 * i),
                piece("Inf", 1010, 103 + 78 * i)]
        self.assertEqual(self.asked(pieces, "Buy", "Ice Shop"),
                         (None, "Buy"))
        # an entry of two lines, with one button on each
        pieces = [q for i in range(4) for q in (
            piece("Name %s" % "ABCD"[i], 60, 100 + 78 * i),
            piece("On", 940, 100 + 78 * i), piece("Buy", 700, 126 + 78 * i))]
        self.assertEqual(self.asked(pieces, "Buy", "Name B"),
                         ((700, 204), None))
        pieces += [piece("+", 600, y + 78 * i) for i in range(4)
                   for y in (100, 126)]
        self.assertEqual(self.asked(pieces, "Buy", "Name B"),
                         ((700, 204), None))

    def test_one_on_the_line_of_the_name_goes_first(self):
        """It was read with a scrap beside it, the ones of the other entries
        were not."""
        pieces = [piece(name, 60, 100 + 60 * i) for i, name in enumerate(
            ("Iron Sword", "Iron Shield", "Cold Ring", "Old Map"))] + [
            piece("Drop h |" if i == 1 else "Drop", 700, 100 + 60 * i)
            for i in range(4)]
        found = qh_text.find_words(pieces, "Drop")
        self.assertEqual({m.rank for m in found}, {2, 3})
        beside = qh_rows.beside(found, qh_text.find_words(
            pieces, "Iron Shield"), pieces)
        self.assertEqual([m.box[1] for m in beside], [160])
        self.assertEqual(qh_rows.beside(found, qh_text.find_words(
            pieces, "Lunch"), pieces), [])

    def test_of_two_buttons_in_a_row_the_first_alternative(self):
        """Not the one that is closer to the name."""
        finder = finder_of([np.full((400, 640, 3), 240, np.uint8)])
        finder.pieces = [piece(words, x, 100 + 60 * i) for i, name in
                         enumerate(("Iron Sword", "Old Map", "Cold Ring"))
                         for words, x in ((name, 60), ("Buy 1", 300),
                                          ("Buy max", 420))]
        for words, want in ((["Buy max", "Buy 1"], "Buy max"),
                            (["Buy 1", "Buy max"], "Buy 1"),
                            (["Buy all", "Buy max", "Buy 1"], "Buy max")):
            m, _, _ = finder._choose(None, 1.0, words, ["Old Map"], None, 2)
            self.assertEqual((m.piece, m.box[1]), (want, 160))

    def test_not_the_button_of_the_next_entry(self):
        pieces = self.rows([("Ice Shop", 1), ("Hit Speed", 1),
                            ("Lucky Charm", 0), ("More Coins", 1),
                            ("Hit Damage", 1)])
        self.assertEqual(self.asked(pieces, "Buy", "Lucky Charm"),
                         (None, "More Coins"))
        self.assertEqual(self.asked(pieces, "Buy", "Hit Speed"),
                         ((700, 178), None))

    def test_not_the_next_row_when_its_own_button_was_misread(self):
        pieces = [piece("Red Potion", 60, 100),
                  piece("Bvy", 700, 118, conf=60),
                  piece("Iron Sword", 60, 200), piece("Buy", 700, 218)]
        self.assertEqual(self.asked(pieces, "Buy", "Red Potion"),
                         (None, "Bvy"))

    def test_the_only_button_left_in_a_list(self):
        """All others are sold out: it is not theirs."""
        names = ["Ice Shop", "Hit Speed", "Lucky Charm", "More Coins",
                 "Hit Damage"]
        pieces = self.rows([(n, n == "More Coins") for n in names])
        for name in names:
            at, whose = self.asked(pieces, "Buy", name)
            self.assertEqual(at, (700, 334) if name == "More Coins" else None,
                             (name, whose))

    def test_a_button_below_the_name_and_its_details(self):
        """Every entry: name, one or two lines of small print, button."""
        out, y, at = [], 100, {}
        for name, lines, has in (
                ("Ice Shop", 1, 1), ("Hit Speed", 2, 0), ("Lucky Charm", 1, 1),
                ("More Coins", 2, 1)):
            out.append(piece(name, 60, y, h=18))
            for k in range(lines):
                out.append(piece("Gives %d more" % (y + k), 60,
                                 y + 26 * (k + 1), h=12))
            y += 26 * (lines + 1)
            if has:
                out.append(piece("Buy", 90, y))
                at[name] = (90, y)
            y += 60
        for name in ("Ice Shop", "Hit Speed", "Lucky Charm", "More Coins"):
            self.assertEqual(self.asked(out, "Buy", name)[0], at.get(name),
                             name)

    def test_cards_side_by_side(self):
        """Two rows of three cards; one is sold out."""
        out, at = [], {}
        names = ["Ice Shop", "Hit Speed", "Lucky Charm", "More Coins",
                 "Hit Damage", "Red Potion"]
        for i, name in enumerate(names):
            x, y = 60 + 260 * (i % 3), 100 + 160 * (i // 3)
            out += [piece(name, x, y), piece("%d gold" % (i + 7), x, y + 28)]
            if name != "Hit Speed":
                out.append(piece("Buy", x + 8, y + 64))
                at[name] = (x + 8, y + 64)
        for name in names:
            self.assertEqual(self.asked(out, "Buy", name)[0], at.get(name),
                             name)

    # ordinary windows: what is named is there and is the right one

    def test_a_dialog(self):
        """The buttons are below the text, whatever line it is named by."""
        for gap in (22, 28):
            text = ["Save changes?", "Do you want to save the changes",
                    "Your changes will be lost if you",
                    "close without saving them"]
            out = [line(t, 60, 100 + gap * i) for i, t in enumerate(text)]
            y = 100 + gap * 5
            out += [line("Discard", 60, y), line("Cancel", 170, y),
                    line("Save", 280, y)]
            for near in text:
                for words, x in (("Discard", 60), ("Cancel", 170),
                                 ("Save", 280)):
                    if (words, near) != ("Save", text[0]):
                        self.assertEqual(self.asked(out, words, near),
                                         ((x, y), None), (words, near, gap))

    def test_a_form_with_sections(self):
        """Each section ends with its button; the heading names it."""
        out, y, at = [], 60, {}
        for head, labels in (
                ("Shipping address", ["Street", "City", "Postcode"]),
                ("Contact details", ["Phone", "E-mail"]),
                ("Payment method", ["Card number", "Valid until", "Company"])):
            out.append(line(head, 60, y, size=22))
            for k, label in enumerate(labels):
                out.append(line(label, 60, y + 40 + 30 * k))
            y += 40 + 30 * len(labels)
            out.append(line("Change", 60, y))
            at[head] = (60, y)
            y += 64
        for head, place in at.items():
            self.assertEqual(self.asked(out, "Change", head), (place, None))

    def test_a_section_without_the_button(self):
        out = [line("Shipping address", 60, 60, size=22),
               line("Street", 60, 100),
               line("City", 60, 130), line("Change", 60, 160),
               line("Contact details", 60, 224, size=22),
               line("Phone", 60, 264),
               line("E-mail", 60, 294),
               line("Payment method", 60, 358, size=22),
               line("Card number", 60, 398), line("Change", 60, 428)]
        self.assertEqual(self.asked(out, "Change", "Contact details")[1],
                         "Payment method")

    def test_settings(self):
        """A button in one of the rows, named by the heading or by the row."""
        out = [line("Sound", 60, 60, size=23)]
        for k, (label, value) in enumerate((
                ("Volume", "Medium"), ("Folder", "Music"), ("Keep for", "Off"),
                ("Text size", "Medium"))):
            out += [line(label, 60, 110 + 34 * k),
                    line(value, 320, 110 + 34 * k)]
        out.append(line("Browse", 540, 144))
        for near in ("Sound", "Folder"):
            self.assertEqual(self.asked(out, "Browse", near),
                             ((540, 144), None))

    def test_a_toolbar(self):
        """Above the text, named by a line of the text."""
        out = [line(w, 60 + 90 * k, 40) for k, w in enumerate(
            ("Save", "Undo", "Print"))]
        out += [line(t, 60, 110 + 26 * k) for k, t in enumerate(
            ("First name", "Last name", "Street", "City", "Country"))]
        self.assertEqual(self.asked(out, "Print", "First name"),
                         ((240, 40), None))

    def test_a_font_with_its_own_proportions(self):
        """As read from a pixel font: "g" hangs lower than "p", brackets not
        at all. The fifth entry has no button."""
        out, at = [], {}
        for i, (name, high, detail) in enumerate((
                ("Critical Chance (16/50)", 14, "Gives +24 per Level"),
                ("Ice Marketing (8/50)", 18, "Gives +54 per Level"),
                ("Lucky Charm (6/50)", 18, "Gives +62 per Level"),
                ("Trade Boost (15/50)", 14, "Gives +86 per Level"),
                ("Blowing Power (11/50)", 18, "Adds 76 more each time."),
                ("Faster Pickup (24/50)", 16, "Costs 61 points."),
                ("More Coins (33/50)", 14, "Adds 65 more each time."))):
            y = 80 + 78 * i
            out += [piece(name, 61, y, h=high),
                    piece(detail, 61, y + 27, h=11),
                    piece("%d.3 t" % (17 * i + 12), 559, y),
                    piece("On", 962, y, h=12)]
            if i != 4:
                at[name] = (732, y)
                out.append(piece("Buy", *at[name], h=15))
        for p in [p for p in out if p.text.endswith("/50)")]:
            self.assertEqual(self.asked(out, "Buy", p.text)[0],
                             at.get(p.text), p.text)

    def test_words_that_start_left_of_their_line(self):
        """An icon was read 3 pixels left of the ink of its line."""
        out = []
        for i, (name, has) in enumerate((
                ("Ice Shop", 1), ("Hit Speed", 1), ("Lucky Charm", 0),
                ("More Coins", 1), ("Hit Damage", 1))):
            p = piece("| " + name, 42, 80 + 78 * i)
            out.append(p._replace(x=45, w=p.w - 3))
            out += [piece("Buy", 732, 80 + 78 * i)] * has
        self.assertEqual(self.asked(out, "Buy", "Lucky Charm"),
                         (None, "| More Coins"))

    def test_price_plans(self):
        """Centred cards; the closest button is that of a neighbour."""
        out, at = [], {}
        for i, (name, lines, has) in enumerate((
                ("Pro", 4, 1), ("Professional", 1, 1), ("Team", 3, 0),
                ("Student", 2, 1))):
            texts = [name, "%d EUR" % (9 * i + 7)] + [
                "Feature %d%d" % (i, k) for k in range(lines)]
            y = 60
            for t in texts:
                out.append(line(t, 120 + 300 * i - 4 * len(t), y))
                y += 30
            if has:
                at[name] = (120 + 300 * i - 44, y + 12)
                out.append(line("Get started", *at[name]))
        for name in ("Pro", "Professional", "Team", "Student"):
            self.assertEqual(self.asked(out, "Get started", name)[0],
                             at.get(name), name)

    def test_headings_of_columns(self):
        """The first one below the heading, past what is said more often."""
        rows = [("Monday", "Tuesday", "Friday"), ("Full", "10:00", "Full"),
                ("Full", "10:00", "Closed"), ("10:00", "Full", "Full")]
        out = [line(t, 60 + 150 * i, 60 + 40 * k)
               for k, row in enumerate(rows) for i, t in enumerate(row)]
        for name, at in (("Monday", (60, 180)), ("Tuesday", (210, 100)),
                         ("Friday", None)):
            self.assertEqual(self.asked(out, "10:00", name)[0], at, name)

    def test_questions_and_answers(self):
        """All lines are as far apart; some questions have an explanation."""
        out, y, at = [], 60, {}
        for question, more in (
                ("Do you smoke", 0), ("May we call you", 1),
                ("Is this your first visit", 0), ("Do you want news", 1)):
            out.append(line(question, 60, y))
            if more:
                y += 30
                out.append(line("Because of %d" % y, 60, y))
            y += 30
            at[question] = y
            out += [line("Yes", 60, y), line("No", 170, y)]
            y += 30
        for question, y in at.items():
            for answer, x in (("Yes", 60), ("No", 170)):
                self.assertEqual(self.asked(out, answer, question),
                                 ((x, y), None), (question, answer))

    def test_the_buttons_below_a_list_of_facts(self):
        out = [line("Properties", 60, 60, size=22)]
        for k, (label, value) in enumerate((
                ("Name:", "Holiday"), ("Size:", "12 MB"),
                ("Owner:", "Anna"), ("Kind:", "Folder"))):
            out += [line(label, 60, 110 + 28 * k),
                    line(value, 260, 110 + 28 * k)]
        out += [line("Open", 60, 250), line("Rename", 160, 250),
                line("Share", 300, 250)]
        for near in ("Properties", "Name:", "Owner:", "Kind:", "Anna"):
            for words, x in (("Open", 60), ("Rename", 160), ("Share", 300)):
                if (words, near) != ("Open", "Anna"):
                    self.assertEqual(self.asked(out, words, near),
                                     ((x, 250), None), (words, near))


def line(text, x, y, size=17):
    """A piece as it is read: its box is that of the ink."""
    high = 0.8 if any(c.isupper() or c.isdigit() or c in "bdfhklt"
                      for c in text) else 0.6
    tail = 0.2 if any(c in "gjpqy," for c in text) else 0
    return piece(text, x, y + round((0.8 - high) * size),
                 h=round((high + tail) * size))


def piece(text, x=100, y=100, conf=95, h=14):
    words, at = [], x
    for w in text.split():
        words.append((w, at, 8 * len(w)))
        at += 8 * len(w) + 8
    return qh_text.Piece(text, x, y, at - x - 8, h, conf, tuple(words))


class ClickTests(unittest.TestCase):
    """click(text=..., points=[[x, y]]) clicks the point and learns."""

    def setUp(self):
        self.fake = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.fake)

    def click(self, learned="'Buy max' is found by its words from now on",
              **args):
        ctx = {"map": mock.Mock(check=lambda x, y: (int(x), int(y))),
               "pointer": mock.Mock(glide=mock.Mock()), "fake": self.fake}
        lessons = mock.Mock(learn=mock.Mock(return_value=learned))
        with mock.patch.object(q, "finder", lambda c: lessons), \
                mock.patch.object(q, "click_at", return_value=None) as at, \
                mock.patch.object(q, "moved_since", return_value=None), \
                mock.patch.object(q, "note_spots"), \
                mock.patch.object(q, "note_focus"):
            result = q.tool_click(dict(args, look_after=False), ctx)
        return result, at, lessons, ctx

    def test_words_and_a_point(self):
        result, at, lessons, ctx = self.click(
            text="Buy max", near="Fire Hit Damage", points=[[40, 60]])
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(at.call_args[0][1], [(40, 60)])
        lessons.before_lesson.assert_called_once_with(
            (40, 60), ["Buy max"], ["Fire Hit Damage"])
        self.assertIn("from now on", ctx["_notes"][0])

    def test_words_name_one_point(self):
        result, at, _, _ = self.click(text="Buy", points=[[1, 2], [3, 4]])
        self.assertTrue(result["isError"])
        at.assert_not_called()

    def test_a_point_alone_teaches_nothing(self):
        _, at, lessons, ctx = self.click(points=[[40, 60]])
        at.assert_called_once()
        lessons.learn.assert_not_called()
        self.assertNotIn("_notes", ctx)


if __name__ == "__main__":
    unittest.main()
