"""What qh_page reads from the picture of a form: which kind each control is,
what it is called, whether it is on. Drawn here with plain shapes, the words
given by hand, so that no reader of letters is needed."""

import unittest

import numpy as np

import qh_page
import qh_text


class Sheet:
    """A window to draw on. Light, or dark with the same shapes."""

    def __init__(self, width=900, height=400, dark=False):
        self.ground, self.ink = ((34, 34, 38), (235, 235, 235)) if dark else (
            (250, 250, 250), (40, 40, 45))
        self.pale = (150, 150, 155)
        self.line = (95, 95, 102) if dark else (200, 200, 205)
        self.a = np.full((height, width, 3), self.ground, np.uint8)
        self.pieces = []

    def rect(self, x, y, w, h, colour):
        self.a[y:y + h, x:x + w] = colour

    def disc(self, x, y, r, colour):
        ys, xs = np.ogrid[:self.a.shape[0], :self.a.shape[1]]
        self.a[(xs - x) ** 2 + (ys - y) ** 2 <= r * r] = colour

    def pill(self, x, y, w, h, colour):
        r = h / 2.0 - 0.5
        self.disc(x + r, y + r, r, colour)
        self.disc(x + w - 1 - r, y + r, r, colour)
        self.rect(int(x + r), y, int(w - 2 * r), h, colour)

    def frame(self, x, y, w, h, colour=None):
        colour = colour or self.line
        for box in ((x, y, w, 1), (x, y + h - 1, w, 1), (x, y, 1, h),
                    (x + w - 1, y, 1, h)):
            self.rect(*box, colour)

    def words(self, text, x, y, colour=None, h=12, read=None):
        """Strokes where the letters are, and the piece a reader would give."""
        w = 7 * len(text)
        for i, c in enumerate(text):
            if c != " ":
                self.rect(x + 7 * i, y, 2, h, colour or self.ink)
                self.rect(x + 7 * i, y + h // 2, 5, 2, colour or self.ink)
        single, at = [], x
        for word in (read or text).split():
            single.append((word, at, 7 * len(word) - 2))
            at += 7 * len(word) + 7
        self.pieces.append(qh_text.Piece(read or text, x, y, w - 2, h, 95,
                                         tuple(single), (95,) * len(single)))

    def tick(self, x, y, on, size=16):
        self.frame(x, y, size, size, self.pale)
        if on:
            self.rect(x + 4, y + 4, size - 8, size - 8, self.ink)

    def choice(self, x, y, on, r=8):
        self.disc(x + r, y + r, r, self.pale)
        self.disc(x + r, y + r, r - 1.5, self.ground)
        if on:
            self.disc(x + r, y + r, r - 4, self.ink)

    def switch(self, x, y, on, ground=None):
        self.pill(x, y, 46, 26, (53, 132, 228) if on else self.pale)
        self.disc(x + (33 if on else 13), y + 13, 10, (255, 255, 255))

    def field(self, x, y, w, h, r=6):
        """A field without a line around it: a ground of its own, with round
        corners."""
        colour = (56, 56, 59) if self.ground[0] < 99 else (232, 232, 234)
        self.rect(x + r, y, w - 2 * r, h, colour)
        self.rect(x, y + r, w, h - 2 * r, colour)
        for cx in (x + r - 0.5, x + w - r - 0.5):
            for cy in (y + r - 0.5, y + h - r - 0.5):
                self.disc(cx, cy, r, colour)

    def sign(self, x, y, plus):
        """A round button of 30 px with + or - in it."""
        self.disc(x + 15, y + 15, 14.5, self.line)
        self.rect(x + 10, y + 14, 11, 2, self.ink)
        if plus:
            self.rect(x + 14, y + 10, 2, 11, self.ink)

    def read(self):
        return qh_page.read(self.a, self.pieces, 1.0)

    def told(self, kind=None):
        return [(c.kind, c.label, c.on if c.on is not None else c.holds)
                for c in self.read().controls if kind in (None, c.kind)]


class PageTests(unittest.TestCase):
    def test_a_round_letter_between_words_is_no_circle_to_choose(self):
        for size in (10, 12, 16, 20):  # as high as the letters around it
            sheet, wide = Sheet(), 7 * 7 - 2
            sheet.words("Section", 60, 50, h=size)
            x = 60 + wide + 6
            sheet.disc(x + size / 2.0 - .5, 50 + size / 2.0 - .5, size / 2.0,
                       sheet.ink)
            sheet.disc(x + size / 2.0 - .5, 50 + size / 2.0 - .5,
                       size / 2.0 - 2, sheet.ground)
            sheet.words("Basics", x + size + 6, 50, h=size)
            words = (("Section", 60, wide), ("O", x, size),
                     ("Basics", x + size + 6, 40))
            sheet.pieces = [qh_text.Piece(
                "Section O Basics", 60, 50, x + size + 46 - 60, size, 95,
                words, (95,) * 3)]
            page = qh_page.read(sheet.a, sheet.pieces)
            self.assertEqual(([c.label for c in page.controls],
                              [p.text for p in page.texts]),
                             ([], ["Section O Basics"]), size)

    def test_boxes_in_one_row_whose_edges_were_read_as_signs(self):
        """The light look of KDE: pale boxes, close to their words. The line
        is as high as the boxes, and the gaps seem too small for one. Taken
        for one box, the first is ticked for what the last one says."""
        for signs in ("|", "[]", "O", ""):  # what stands for a box, or nothing
            for on in (None, 0, 1, 2):
                sheet = Sheet()
                sheet.a[:] = 243
                sheet.words("Call me in the:", 60, 147)
                at, words = 180, []
                for i, name in enumerate(("Morning", "Afternoon", "Evening")):
                    sheet.rect(at, 145, 14, 14, (255, 255, 255))
                    sheet.frame(at, 145, 14, 14, (191, 191, 189))
                    if on == i:
                        sheet.rect(at + 4, 149, 6, 6, sheet.ink)
                    if i and signs:
                        words.append((signs, at - 1, 10))
                    sheet.words(name, at + 20, 148, h=10)
                    words.append((name, at + 20, 7 * len(name) - 2))
                    del sheet.pieces[-1]
                    at += 20 + 7 * len(name) + 5
                sheet.pieces.append(qh_text.Piece(
                    " ".join(w[0] for w in words), 192, 145, at - 199, 16, 80,
                    tuple(words), (90,) * len(words)))
                page = qh_page.read(sheet.a, sheet.pieces)
                self.assertEqual(
                    [(c.kind, c.label, c.on) for c in page.controls],
                    [("tick", name, on == i) for i, name in enumerate(
                        ("Morning", "Afternoon", "Evening"))], (signs, on))

    def test_fields_with_the_label_above_or_at_the_left(self):
        s = Sheet()
        s.words("Full name", 40, 30)
        s.frame(40, 50, 300, 34)
        s.words("Marta", 50, 61)
        s.words("City", 40, 121)
        s.frame(140, 110, 300, 34)
        self.assertEqual(s.told(), [("text", "Full name", "Marta"),
                                    ("text", "City", "")])

    def test_fields_that_are_only_a_shade_with_round_corners(self):
        # GTK 3: the sides lie further out than where the top line ends, and
        # the dotted frame of the box to tick that has the focus is no side
        for dark in (False, True):
            for r in (4, 6, 9):
                s = Sheet(dark=dark)
                for n, name in enumerate(("From", "To", "Passenger",
                                          "E-mail")):
                    s.words(name, 95 - 7 * len(name), 32 + 46 * n)
                    s.field(105, 20 + 46 * n, 700, 36, r)
                s.words("Madrid", 114, 32)
                s.tick(109, 206, True, 20)
                s.words("Direct flights only", 135, 210)
                for y in (203, 228):
                    s.a[y, 105:805:2] = s.pale
                for x in (104, 805):
                    s.a[203:229:2, x] = s.pale
                s.field(105, 238, 700, 36, r)
                s.words("Search", 430, 250)
                page = s.read()
                with self.subTest(dark=dark, r=r):
                    self.assertEqual(
                        [(c.kind, c.label, c.holds) for c in page.controls],
                        [("text", "From", "Madrid"), ("text", "To", ""),
                         ("text", "Passenger", ""), ("text", "E-mail", ""),
                         ("tick", "Direct flights only", ""),
                         ("button", "Search", "")])
                    for n, c in enumerate(page.controls[:4]):
                        self.assertLessEqual(
                            max(abs(a - b) for a, b in zip(
                                c.box, (105, 20 + 46 * n, 700, 36))), r + 3)

    def test_the_caret_behind_the_last_letter(self):
        for dark in (False, True):
            s = Sheet(dark=dark)
            empty = s.a[4:38, 2:120].copy()
            s.words("07:15", 10, 16)
            field, end = s.a[4:38, 2:120], 8 + 4 * 7 + 5
            self.assertIsNone(qh_page.without_caret(field))
            for wide, gap in ((1, 2), (2, 1), (1, 0)):
                typed = field.copy()
                typed[6:29, end + gap:end + gap + wide] = s.ink
                clean = qh_page.without_caret(typed)
                self.assertIsNotNone(clean, (dark, wide, gap))
                self.assertTrue((clean == field[2:-2, 2:-2]).all())
            empty[6:29, 8:10] = s.ink  # nothing is written there
            self.assertIsNone(qh_page.without_caret(empty))

    def test_a_label_that_was_read_together_with_the_value(self):
        s = Sheet()
        s.words("Theme", 40, 61)
        s.frame(90, 50, 200, 34)
        s.words("Dark blue", 100, 61)
        label, value = s.pieces
        s.pieces = [label._replace(
            text="Theme | Dark blue", w=value.x + value.w - label.x,
            words=label.words + (("|", 90, 1),) + value.words,
            confs=(95, 40, 95, 95))]
        self.assertEqual(s.told(), [("text", "Theme", "Dark blue")])

    def test_a_sign_that_was_cut_off_does_not_count_any_more(self):
        """`icon` says that the first word of a piece is a picture: the word
        that is the first one afterwards is none."""
        p = qh_text.Piece(
            "fo Theme colour", 40, 61, 101, 12, 80, (
                ("fo", 40, 12), ("Theme", 61, 33), ("colour", 101, 40)),
            (30, 95, 95), True)
        (cut, _), = qh_page._cleaned([p])
        self.assertEqual((cut.text, cut.icon), ("Theme colour", False))
        left, right = qh_page._parted(p, [(97, 50, 300, 84)], 1.0)
        self.assertEqual([(q.text, q.icon) for q in (left, right)], [
            ("fo Theme", True), ("colour", False)])

    def test_boxes_to_tick_and_choices(self):
        for on in (False, True):
            s = Sheet()
            s.tick(40, 40, on)
            s.words("Insure the parcel", 66, 42)
            for i, words in enumerate(("Small", "Medium", "Large")):
                s.choice(40, 90 + 30 * i, i == 1)
                s.words(words, 66, 92 + 30 * i)
            self.assertEqual(s.told(), [
                ("tick", "Insure the parcel", on), ("choice", "Small", False),
                ("choice", "Medium", True), ("choice", "Large", False)])

    def rows(self, dark=False, on=True, held="", hidden=False):
        """A stack of rows as in the settings of many programs."""
        s = Sheet(dark=dark)
        s.words("Place", 100, 30)
        for i in range(4):
            s.frame(100, 60 + 54 * i, 600, 55)
        s.words("Server", 114, 80 if not held else 70, s.pale)
        if held and hidden:
            for i in range(8):
                s.disc(120 + 13 * i, 97, 5, s.ink)
        elif held:
            s.words(held, 114, 90)
        s.words("Hidden files", 114, 122)
        s.words("Those with a dot", 114, 142, s.pale, 9)
        s.switch(640, 128, on)
        s.words("Copies", 114, 188)
        s.words("3", 590, 188)
        s.sign(614, 180, False)
        s.sign(654, 180, True)
        s.words("How often", 114, 242)
        s.words("Weekly", 610, 242)
        for i in range(5):  # the arrow of a list
            s.rect(670 + i, 245 + i, 2, 2, s.ink)
            s.rect(679 - i, 245 + i, 2, 2, s.ink)
        return s

    def line(self, s, *words):
        """These (word, x) in one line, read as a single piece. "=O": what is
        drawn there was read as that word."""
        got = []
        for word, x in words:
            read = word.lstrip("=")
            s.words(read, x, 62, s.ink if read == word else s.ground,
                    h=12 if read == word else 0)
            got.append(s.pieces.pop()._replace(text=read, h=12))
        s.pieces.append(got[0]._replace(
            text=" ".join(p.text for p in got),
            w=got[-1].x + got[-1].w - got[0].x, confs=(95,) * len(got),
            words=tuple((p.text, p.x, p.w) for p in got)))

    def test_boxes_in_one_row_whose_words_were_read_as_one_line(self):
        for dark in (False, True):
            for seen in ((), (("=O", 193), ("=0", 331))):  # as letters
                s = Sheet(dark=dark)
                self.line(s, *sorted([("Subfolders", 62), ("Hidden", 212), (
                    "files", 261), ("Links", 350)] + list(seen),
                    key=lambda w: w[1]))
                for x, on in ((40, True), (190, False), (328, True)):
                    s.tick(x, 60, on)
                self.assertEqual(s.told(), [
                    ("tick", "Subfolders", True),
                    ("tick", "Hidden files", False),
                    ("tick", "Links", True)], (dark, seen))

    def test_letters_with_a_circle_in_them_are_no_box(self):
        """A heading: "Where do you want to go?" """
        s = Sheet()
        words = ("Where", 24, 72), ("do", 105, 27), ("you", 140, 40)
        s.rect(116, 60, 2, 19, s.ink)
        for x in (111, 125):
            s.disc(x, 72, 6.5, s.ink)
            s.disc(x, 72, 4.5, s.ground)
        for x in list(range(24, 90, 14)) + list(range(140, 175, 14)):
            s.rect(x, 62, 3, 17, s.ink)
        s.pieces.append(qh_text.Piece("Where do you", 24, 59, 156, 23, 95,
                                      words, (95,) * 3))
        self.assertEqual([p.text for p in s.read().texts], ["Where do you"])

    def test_words_with_room_between_them_stay_together(self):
        s = Sheet()
        s.tick(40, 60, False)
        self.line(s, ("I", 62), ("agree", 76), ("to", 140), ("O", 164),
                  ("conditions", 178))
        self.assertEqual(s.told(), [
            ("tick", "I agree to O conditions", False)])

    def test_rows_with_the_label_inside(self):
        for dark in (False, True):
            for on in (False, True):
                got = self.rows(dark, on).told()
                self.assertEqual(got, [
                    ("text", "Server", ""), ("switch", "Hidden files", on),
                    ("counter", "Copies", "3"), ("list", "How often",
                                                 "Weekly")], (dark, on))

    def test_what_a_row_holds_and_hides(self):
        self.assertEqual(self.rows(held="nas.example").told("text"),
                         [("text", "Server", "nas.example")])
        self.assertEqual(self.rows(held="x", hidden=True).told("text"),
                         [("text", "Server", qh_page.DOTS)])

    def test_a_counter_with_the_number_in_the_middle(self):
        for read in ("4", "A"):  # a digit alone is often read as a letter
            s = Sheet()
            s.words("Adults", 40, 60)
            s.sign(200, 50, False)
            s.words("4", 250, 60, read=read)
            s.sign(276, 50, True)
            self.assertEqual(s.told(), [("counter", "Adults", "4")])

    def test_the_sign_that_empties_a_field_is_not_what_it_holds(self):
        """A field to type in with an arrow and, when something stands in it,
        a sign at its right end that is read as a letter."""
        for held in ("notes", ""):  # "": what it holds could not be read
            s = Sheet()
            s.words("Folder", 40, 60)
            s.frame(100, 50, 500, 31)
            if held:
                s.words(held, 110, 60)
            else:
                s.rect(110, 60, 60, 11, s.ink)
            s.words("X", 555, 60, read="a")
            for i in range(5):
                s.rect(580 + i, 63 + i, 2, 2, s.ink)
                s.rect(589 - i, 63 + i, 2, 2, s.ink)
            got = s.told()
            self.assertEqual([(k, n) for k, n, _ in got],
                             [("list", "Folder")], held)
            self.assertEqual(got[0][2] or "", held)

    def test_a_row_whose_value_is_a_single_letter(self):
        s = Sheet()
        s.frame(20, 50, 700, 40)
        s.words("Size", 32, 64)
        s.words("M", 660, 64)
        for i in range(5):
            s.rect(690 + i, 67 + i, 2, 2, s.ink)
            s.rect(699 - i, 67 + i, 2, 2, s.ink)
        self.assertEqual(s.told(), [("list", "Size", "M")])

    def test_a_single_letter_is_what_a_field_holds(self):
        s = Sheet()
        s.words("Size", 40, 60)
        s.frame(100, 50, 60, 31)
        s.words("M", 108, 60)
        s.words("Initial", 200, 60)
        s.frame(280, 50, 300, 31)
        s.words("M", 290, 60)
        self.assertEqual(s.told(), [("text", "Size", "M"),
                                    ("text", "Initial", "M")])

    def test_a_hidden_password_is_not_empty_and_not_read(self):
        for dark in (False, True):
            s = Sheet(dark=dark)
            s.words("Password", 40, 30)
            s.frame(40, 50, 300, 34)
            for i in range(6):
                s.disc(56 + 11 * i, 67, 4, s.ink)
            self.assertEqual(s.told(), [("text", "Password", qh_page.DOTS)])

    def test_a_bar_across_the_window_is_no_field(self):
        s = Sheet()
        s.words("Router", 40, 10)
        s.frame(0, 40, 900, 34)
        s.words("Name", 40, 121)
        s.frame(140, 110, 300, 34)
        self.assertEqual(s.told(), [("text", "Name", "")])

    def test_a_picture_with_a_notch_is_no_box_to_tick(self):
        s = Sheet()  # a folder, as before the name of a tab
        s.frame(40, 40, 16, 16, s.ink)
        s.rect(47, 40, 9, 1, s.ground)
        s.rect(47, 43, 9, 1, s.ink)
        s.rect(55, 40, 1, 3, s.ground)
        s.rect(47, 40, 1, 3, s.ink)
        s.words("What", 62, 42)
        self.assertEqual(s.told("tick"), [])


if __name__ == "__main__":
    unittest.main()
