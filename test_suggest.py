"""The lists that text fields open: a small form that behaves as Qt, GTK 3,
GTK 4 and web pages do, on a clock of its own. So each moment at which a list
may come up between two clicks can be tried, and none needs luck."""

import re
import types
import unittest

import numpy as np

import qh_suggest
import qh_text
from test_page import Sheet

CITIES = ("Lisbon (LIS)", "London (LHR)", "Madrid Barajas (MAD)",
          "Madrid Torrejon (TOJ)", "Oslo (OSL)")
FRAME_S = 1 / 60.0


def write(a, text, x, y, ink):
    """Letters that `read` can tell again: a stroke, and its number in bits."""
    for i, c in enumerate(text):
        if c != " ":
            a[y:y + 12, x + 8 * i] = ink
            for bit in range(8):
                if ord(c) >> bit & 1:
                    a[y + 2 + bit, x + 8 * i + 2:x + 8 * i + 6] = ink


def read(rgb, scale=1.0, stopped=None):
    """The qh_text.Pieces of a picture in which `write` has written."""
    dark = np.pad((rgb.max(axis=2) < 100), 1)
    if dark.shape[0] < 14:
        return []
    run = np.ones((dark.shape[0] - 13, dark.shape[1]), bool)
    for i in range(1, 13):
        run &= dark[i:i + run.shape[0]]
    run &= ~dark[:run.shape[0]]
    run &= ~dark[13:13 + run.shape[0]]
    lines = {}
    for y, x in zip(*np.nonzero(run)):
        code = sum(1 << bit for bit in range(8)
                   if x + 3 < dark.shape[1] and dark[y + 3 + bit, x + 3])
        if 32 < code < 127:
            lines.setdefault(int(y), []).append((int(x) - 1, chr(code)))
    out = []
    for y, some in sorted(lines.items()):
        words, last = [], None
        for x, c in some:
            if last is None or x - last > 40:
                words.append([])
            elif x - last > 8:
                words[-1].append((x - 8, " "))
            words[-1].append((x, c))
            last = x
        for w in words:
            x0, x1 = w[0][0], w[-1][0] + 6
            out.append(qh_text.Piece(
                "".join(c for _, c in w), x0, y, x1 - x0, 12, 95,
                (("".join(c for _, c in w), x0, x1 - x0),), (95,)))
    return out


class Form:
    """From, To, Passenger, and the button Search. toolkit: "qt" opens its
    list with the text, and the next click only closes it; "gtk3" too, but on
    a timer; "gtk4" gives that click on, and the list stays; "web" gives it on
    and closes the list, unless the click is on it. layout: how the next field
    lies to a list of one row. busy: so long the program needs for each of the
    first letters."""

    GAPS = {"below": 10, "touching": 28, "over": 0, "beside": 10}

    def __init__(self, toolkit, layout="below", delay=0.0, unseen=0.015,
                 dark=False, busy=0.0):
        self.toolkit, self.delay, self.unseen = toolkit, delay, unseen
        self.now, self.dark, self.busy = 0.0, dark, busy
        y, self.place = 60, {}
        for name in ("From", "To", "Passenger", "Search"):
            self.place[name] = 110, y, 360, 30
            y += 30 + self.GAPS[layout]
        if layout == "beside":
            self.place["To"] = (540, 60, 300, 30)
        self.button = self.place.pop("Search")
        self.text = {name: "" for name in self.place}
        self.focus, self.whole, self.pressed = None, False, 0
        self.secret = ()  # fields that show dots
        self.left = {}    # {field: what it holds once it was left}
        self.open = {}   # {field: when its list opened}
        self.due = None  # (when, field)
        self.sent, self.free = [], 0.0  # what it has still to look at
        self.drawn = None, None

    def rows(self, name):
        text = self.text[name].lower()
        return [c for c in CITIES if text and text in c.lower()] \
            if name != "Passenger" else []

    def list_box(self, name):
        x, y, w, h = self.place[name]
        return x, y + h, w, 24 * len(self.rows(name)) + 4

    def wait(self, seconds):
        self.now += seconds
        while True:
            due = self.due[0] if self.due else 1e9
            then = max(self.free, self.sent[0][0]) + self.sent[0][1] \
                if self.sent else 1e9
            if min(due, then) > self.now:
                return
            if due <= then:
                name, self.due = self.due[1], None
                if self.rows(name):
                    self.open = {**self.open, name: due}
            else:
                self.free = then
                self.sent.pop(0)[2](then)

    def send(self, what, cost=0.001):
        self.sent.append((self.now, cost, what))
        self.wait(0.0)

    def key(self, letter):
        def work(when):
            name = self.focus
            if name is None:
                return
            self.text[name] = letter if self.whole else \
                self.text[name] + letter
            self.whole = False
            self.open.pop(name, None)
            self.due = (when + self.delay, name)
        self.wait(0.002)
        self.send(work, self.busy if self.focus == "From" else 0.001)

    def select_all(self):
        def work(when):
            self.whole = True
        self.send(work)

    def escape(self):
        self.wait(0.002)
        self.send(lambda when: self.open.pop(self.focus, None))

    def click(self, x, y):
        self.send(lambda when: self.clicked(x, y))

    def clicked(self, x, y):
        def inside(box):
            return box[0] <= x < box[0] + box[2] and \
                box[1] <= y < box[1] + box[3]
        for name in list(self.open):
            if inside(self.list_box(name)):
                row = (y - self.list_box(name)[1] - 2) // 24
                self.text[name] = self.rows(name)[
                    min(max(0, row), len(self.rows(name)) - 1)]
                self.open.pop(name)
                return
            if self.toolkit != "gtk4":
                self.open.pop(name)
            if self.toolkit in ("qt", "gtk3"):
                return
        name = next((n for n, box in self.place.items() if inside(box)), None)
        if name != self.focus and self.due and self.toolkit != "web":
            self.due = None
        if name != self.focus and self.focus in self.left:
            self.text[self.focus] = self.left[self.focus]
        self.focus, self.whole = name, False
        self.pressed += inside(self.button)

    def picture(self):
        seen = [n for n, when in self.open.items()
                if self.now - when >= self.unseen]
        state = tuple(self.text.items()), self.focus, tuple(seen)
        if state != self.drawn[0]:
            self.drawn = state, self.draw(seen)
        return self.drawn[1].copy()

    def draw(self, lists):
        sheet = Sheet(900, 300, self.dark)
        ground = (56, 56, 60) if self.dark else (255, 255, 255)
        a = sheet.a

        def box(place, colour):
            sheet.rect(*place, ground)
            sheet.frame(*place, colour)
        for name, place in self.place.items():
            box(place, (60, 120, 220) if name == self.focus else sheet.line)
            write(a, name, place[0] - 90, place[1] + 9, 0)
            if self.dark:  # read() wants dark letters
                sheet.rect(place[0] + 4, place[1] + 4, place[2] - 8,
                           place[3] - 8, (190, 190, 190))
            if name in self.secret:  # as many dots as there is room for
                for i in range(min(len(self.text[name]),
                                   (place[2] - 16) // 11)):
                    sheet.disc(place[0] + 12 + 11 * i, place[1] + 15, 4, 0)
            else:
                write(a, self.text[name], place[0] + 8, place[1] + 9, 0)
        box(self.button, sheet.line)
        write(a, "Search", self.button[0] + 150, self.button[1] + 9, 0)
        for name in lists:
            place = x, y, w, h = self.list_box(name)
            for i in range(10):  # its shadow
                a[y + h + i, x:x + w] = a[y + h + i, x:x + w] * (
                    0.5 + 0.05 * i)
            box(place, sheet.line)
            for i, row in enumerate(self.rows(name)):
                if self.dark:
                    sheet.rect(x + 4, y + 5 + 24 * i, w - 8, 18,
                               (190, 190, 190))
                write(a, row, x + 8, y + 8 + 24 * i, 0)
        return a


class Hands:
    """What qh_suggest needs of qh_target.Finder and of qwen_hands, on this
    form. slow: so long each picture takes more, on a busy computer."""

    def __init__(self, form, slow=0.0):
        self.form, self.slow = form, slow
        self.ctx = {"_out": 0, "pointer": self}
        self.entered, self.careful, self.pieces = None, False, ()
        self.tidy = self.leaving = None
        self.reader, self.read, self.pictures = self, read, 0
        self.closed = 0

    # as the Finder

    def grab(self, rect=None):
        t = self.form.now + self.slow
        self.form.wait((int(t / FRAME_S) + 1) * FRAME_S - self.form.now)
        a = self.form.picture()
        self.pictures += 1
        if rect is not None:
            x, y, w, h = rect
            a = a[y:y + h, x:x + w]
        return a, 1.0

    def clock(self):
        return self.form.now

    def nap(self, seconds):
        self.form.wait(max(0.0, seconds) + 0.02)  # as the real one does

    def stopped(self):
        return False

    def area(self):
        return None

    # as qwen_hands

    def move(self, x, y):
        pass

    def click_at(self, ctx, points, check=None):
        self.form.wait(0.06)  # the glide
        failure = check and check(ctx)
        if failure:
            return failure
        self.form.wait(0.002)
        ctx["_out"] += 1
        self.form.click(*points[0])

    def tool_press(self, args, ctx):
        ctx["_out"] += 1
        self.closed += 1
        self.form.escape()
        return {}

    def select_all(self, ctx):
        ctx["_out"] += 1
        self.form.wait(0.012)
        self.form.select_all()

    def tool_type_text(self, args, ctx):
        entered = qh_suggest.valid(self, ctx)
        for c in args["text"]:
            ctx["_out"] += 1
            self.form.key(c)
        if entered:
            qh_suggest.typed(self, ctx, args["text"])
        return {}

    # as a plan

    def click(self, box, is_field):
        """None, or what stood in the way."""
        x, y, w, h = box
        for _ in range(4):
            said = []

            def check(ctx):
                said.append(qh_suggest.cleared(self, ctx, self, box,
                                               is_field))
                return said[-1]
            if not self.click_at(self.ctx, [(x + w // 2, y + h // 2)], check):
                return None
            if said[-1] != "again":
                break
        return said[-1]

    def fill(self, name, text):
        if self.again:  # as Finder.find() does
            qh_suggest.unhide(self, self.ctx, self)
        was = self.grab()[0] if self.entered is None or self.again \
            else self.entered.was
        failure = self.click(self.form.place[name], True)
        if failure:
            return failure
        self.select_all(self.ctx)
        qh_suggest.enter(self, self.ctx, self.form.place[name], was, 1.0,
                         name)
        self.tool_type_text({"text": text}, self.ctx)
    again = False  # a new look before each field?


class TextTests(unittest.TestCase):

    def test_the_end_of_the_text_must_be_there(self):
        for text, held, there in (
                ("Madrid", "Madrid", 1), ("Madrid", "Mad]", 0),
                ("Madrid", "Madri", 0), ("Madrid", "Madrid|", 1),
                ("Oslo", "Osl", 0), ("Ana Costa", "Ana Costq", 1),
                ("Ana Costa", "Ana", 0), ("Main Street 2", "Street", 0),
                ("Main Street 2", "Street 2", 1), ("12345", "1234", 0),
                ("ana@example.com", "ana@example.corn", 1),
                ("Lisbon", "Lisbon (LIS)", 1), ("Madrid", "", 0)):
            with self.subTest(text=text, held=held):
                self.assertEqual(bool(qh_suggest._ends(text, held)),
                                 bool(there))

    def test_a_program_that_is_still_at_it(self):
        for text, held, busy in (
                ("Madrid", "Mad]", 1), ("Madrid", "M", 1), ("Madrid", "", 0),
                ("Flat 3, 12 Long Street", "12 Long", 1),
                ("2027-3-1", "01/03/2027", 0)):
            with self.subTest(text=text, held=held):
                self.assertEqual(bool(qh_suggest._begun(text, held)),
                                 bool(busy))

    def test_password_dots(self):
        for held, dots in (("00000", 1), ("\u2022\u2022\u2022", 1), ("M", 0),
                           ("Madrid", 0), ("", 0)):
            with self.subTest(held=held):
                self.assertEqual(qh_suggest._dots(held), bool(dots))


class WidthTests(unittest.TestCase):
    """Once a text of a program was read, the width of the next one tells
    that it is all there: that takes a tenth of the time."""

    def held(self, f, text, seen=None, was=None, unit=10.0, block=False):
        """What _written() says of a field that shows `seen`."""
        def draw(words):
            a, x = np.full((26, 300, 3), 255, np.uint8), 6.0
            for c in words:
                wide = unit * qh_suggest._letters(c)
                if c != " ":
                    a[6:20, int(x):int(x + wide - 2)] = 20
                x += wide
            if block and words:
                a[4:22, 6:int(x)] = (60, 120, 220)
            return a
        seen = text if seen is None else seen
        f.reads = 0

        def read(picture, scale, stopped=None):
            f.reads += 1
            return [qh_text.Piece(seen, 0, 0, 9, 9, 90, (), ())]
        f.reader, f.stopped = types.SimpleNamespace(read=read), lambda: False
        field = types.SimpleNamespace(text=text, box=(0, 0, 300, 30),
                                      scale=1.0)
        return qh_suggest._written(f, draw(was or ""), draw(seen), field)[0]

    def test_a_text_as_wide_as_it_must_be_is_not_read(self):
        f = types.SimpleNamespace()
        for text, reads in (("Marta Ruiz", 1), ("600 111 222", 0),
                            ("Leon", 0), ("Mimi Will", 0)):
            with self.subTest(text=text):
                self.assertEqual((self.held(f, text), f.reads), (text, reads))

    def test_any_other_is(self):
        f = types.SimpleNamespace()
        self.held(f, "Marta Ruiz")
        for text, seen, more in (
                ("Bristol", "Brist", {}), ("Bristol", "Bristol (UK)", {}),
                ("2026-10-03", "3 Oct", {}),
                ("Lisbon", "Madrid", {"was": "Madrid"}),   # nothing new
                ("Lisbon", "Madrid", {"block": True}),     # only selected
                ("Leon", "Leon", {"unit": 13.0})):         # another font
            with self.subTest(text=text, seen=seen):
                self.assertEqual((self.held(f, text, seen, **more), f.reads),
                                 (seen, 1))


class RaceTests(unittest.TestCase):
    """Whenever a list comes up: each value ends in its own field, and the
    button is pressed once."""

    def run_plan(self, form, slow, again=False):
        hands = Hands(form, slow)
        hands.again = again
        for name, text in (("From", "Madrid"), ("To", "Lisbon"),
                           ("Passenger", "Ana Costa")):
            failure = hands.fill(name, text)
            if failure:
                return failure, hands
        failure = hands.click(form.button, False)
        form.wait(1.0)
        self.assertNotIn("_notes", hands.ctx)
        return failure, hands

    def all_right(self, toolkit, delays, layouts=("below", "beside"),
                  slows=(0.0, 0.05), **more):
        for layout in layouts:
            for i, delay in enumerate(delays):
                for slow in slows:
                    form = Form(toolkit, layout, delay / 1000.0, **more)
                    failure, _ = self.run_plan(form, slow, i % 2)
                    with self.subTest(toolkit=toolkit, layout=layout,
                                      slow=slow, delay=delay):
                        self.assertIsNone(failure)
                        self.assertEqual(form.text, {
                            "From": "Madrid", "To": "Lisbon",
                            "Passenger": "Ana Costa"})
                        self.assertEqual(form.pressed, 1)

    def test_a_list_that_comes_with_the_text(self):
        for toolkit in ("qt", "gtk3", "gtk4", "web"):
            self.all_right(toolkit, (0, 15), Form.GAPS)

    def test_a_list_on_a_timer(self):
        for toolkit in ("gtk3", "gtk4"):
            self.all_right(toolkit, range(60, 131, 10))
            self.all_right(toolkit, (100,), unseen=0.06)

    def test_a_web_page_that_asks_somebody_first(self):
        self.all_right("web", range(40, 401, 40), ("below", "touching"))

    def test_a_program_that_is_still_busy(self):
        for toolkit in ("qt", "gtk3", "gtk4", "web"):
            self.all_right(toolkit, (0, 100), ("below", "touching"), (0.0,),
                           busy=0.05)

    def soon(self, hands, form):
        """The next click comes without a wait for the text."""
        typed = form.now
        self.assertIsNone(hands.click(form.place["From"], True))
        self.assertLess(form.now - typed, 0.15)

    def test_one_picture_is_enough_when_the_text_is_there(self):
        """The pointer was on its way longer than the text needs to show."""
        form = Form("web", "below")
        hands = Hands(form)
        for name, text in (("Passenger", "Ana Costa"), ("From", "Rome")):
            self.assertIsNone(hands.fill(name, text))
            form.wait(0.02)
            pictures, typed = hands.pictures, form.now
            self.assertIsNone(hands.click(form.place["To"], True))
            self.assertEqual(hands.pictures - pictures, 1)
            self.assertLess(form.now - typed, 0.06 + FRAME_S + 0.003)

    def test_the_pointer_is_a_little_faster_where_that_saves_a_wait(self):
        hands = Hands(Form("web", "below"))
        self.assertEqual(qh_suggest.in_time(hands, hands.ctx, 0.06), 0.06)
        self.assertIsNone(hands.fill("From", "Rome"))
        for since, glide, takes in ((0.015, 0.06, 0.047), (0.0, 0.06, 0.06),
                                    (0.05, 0.06, 0.06), (0.015, 0.2, 0.2),
                                    (0.015, 0, 0)):
            hands.entered.at = hands.form.now - since
            self.assertAlmostEqual(qh_suggest.in_time(
                hands, hands.ctx, glide), takes)

    def test_a_text_that_ends_like_the_one_before_it(self):
        form = Form("web", "below")
        hands = Hands(form)
        self.assertIsNone(hands.fill("Passenger", "06:00"))
        self.soon(hands, form)
        hands.again = True  # it sees the old text now
        self.assertIsNone(hands.fill("Passenger", "07:00"))
        self.soon(hands, form)

    def test_a_password_that_is_longer_than_its_field(self):
        form = Form("web", "below")
        x, y, _, h = form.place["Passenger"]
        form.place["Passenger"], form.secret = (x, y, 130, h), ("Passenger",)
        hands = Hands(form)
        self.assertIsNone(hands.fill("Passenger", "correct horse"))
        self.soon(hands, form)

    def test_the_end_of_a_text_is_not_its_beginning(self):
        for text, held, want in (
                ("111 222", "\u00a9 222", True), ("111 222", "111 22", False),
                ("222 222", "222", False), ("Madrid", "Mad", False),
                ("Madrid", "rid", True), ("Madrid", "id", False),
                ("111 222", "", False), ("Lisbon", "Madrid", False)):
            self.assertEqual(qh_suggest._last(text, held), want, (text, held))

    def test_a_field_that_does_not_keep_its_text_is_told(self):
        for old, left, told in (("", "", 1), ("Oslo", "", 1),
                                ("Oslo", "Oslo", 1),
                                ("", "Madrid Barajas (MAD)", 0),
                                ("Oslo", "MADRID", 0)):
            for toolkit in ("web", "gtk4"):
                form = Form(toolkit, "below")
                form.text["From"], form.left = old, {"From": left}
                hands = Hands(form)
                for name, text in (("From", "Madrid"), ("To", "Lisbon"),
                                   ("Passenger", "Ana Costa")):
                    self.assertIsNone(hands.fill(name, text))
                with self.subTest(old=old, left=left, toolkit=toolkit):
                    notes = hands.ctx.get("_notes", ())
                    self.assertEqual(len(notes), told)
                    self.assertEqual("'From'" in "".join(notes), bool(told))

    def test_another_page_with_a_field_at_the_same_place(self):
        """Its field holds the new text where the last one held the old: that
        is no text gone astray, and the old one must not be typed there."""
        for how in ("click", "by itself"):
            form = Form("web", "below")
            hands = Hands(form)
            typed = []
            old = hands.tool_type_text
            hands.tool_type_text = lambda args, ctx: (
                typed.append(args["text"]), old(args, ctx))[1]
            self.assertIsNone(hands.fill("Passenger", "correct horse"))
            if how == "click":  # Next, a tab
                hands.click(form.button, False)
            form.wait(0.5)
            place = form.place.pop("Passenger")
            form.place = {"Name for guests": place}
            form.text, form.focus = {"Name for guests": ""}, None
            hands.again = True
            with self.subTest(how=how):
                self.assertIsNone(hands.fill("Name for guests", "Visit"))
                self.assertIsNone(hands.click(form.button, False))
                self.assertEqual(typed, ["correct horse", "Visit"])

    def test_a_page_that_has_moved_up_by_one_field(self):
        form = Form("web", "below")
        hands = Hands(form)
        typed = []
        old = hands.tool_type_text
        hands.tool_type_text = lambda args, ctx: (
            typed.append(args["text"]), old(args, ctx))[1]
        self.assertIsNone(hands.fill("To", "Porto"))
        self.assertIsNone(hands.fill("Passenger", "Ana Costa"))
        form.place = {name: (x, y - 40, w, h) for name, (x, y, w, h)
                      in form.place.items()}
        x, y, w, h = form.button
        form.button = x, y - 40, w, h
        self.assertIsNone(hands.click(form.button, False))
        form.wait(1.0)
        self.assertEqual((typed, form.pressed), (["Porto", "Ana Costa"], 1))

    def test_a_page_that_goes_on_by_itself(self):
        """Where the field was there may be a button now: no click there."""
        form = Form("web", "below")
        hands = Hands(form)
        self.assertIsNone(hands.fill("Passenger", "Ana Costa"))
        form.wait(0.02)
        form.focus = None
        form.place, form.text = {"Delete": form.place["Passenger"]}, {
            "Delete": ""}
        clicked, old = [], form.clicked
        form.clicked = lambda x, y: (clicked.append((x, y)), old(x, y))
        self.assertIsNone(hands.click(form.button, False))
        form.wait(1.0)
        self.assertEqual(clicked, [(290, 195)])

    def test_in_the_dark(self):
        for toolkit in ("qt", "gtk4"):
            self.all_right(toolkit, (0, 100), slows=(0.0,), dark=True)


if __name__ == "__main__":
    unittest.main()
