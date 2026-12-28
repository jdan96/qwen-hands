"""Whose button is it? Tables, lists and cards with the same button in every
entry.

near="Iron Sword" means the button of that entry. The closest one need not be
it: an entry may have none (sold out, bought already), or one that was not
read, and then the closest belongs to its neighbour. Where an entry ends is
written nowhere, but the lines tell: the same comes again at even distances,
the gap above a name is wider than the one above its details, and where one
entry has its button the others have theirs.

It only compares the places of what was read. Nothing here clicks.
"""

import qh_text

EVEN = 0.8    # share of the lines that an even distance must explain
WIDER = 1.25  # so much wider than the smallest is a gap between two entries


def own(matches, anchors, pieces):
    """(the matches that belong to the anchors, None), or (those closest to
    them, whose they are). As qh_text.nearest(), which goes by the distance
    alone."""
    some = qh_text.nearest(matches, anchors)
    if len(some) != 1:
        return some, None
    best = max(a.rank for a in anchors)
    best = [a for a in anchors if a.rank == best]
    whose = None
    for m in _candidates(some[0], matches, best, anchors):
        others = [of_another(m, a, matches, pieces) for a in best]
        if not all(others):
            return [m], None
        whose = whose or others[0]
    return some, whose


def beside(matches, anchors, pieces):
    """The matches on the line of the name, the best of them."""
    best = max((a.rank for a in anchors), default=0)
    lines = [_holder(a.box, pieces) for a in anchors if a.rank == best]
    here = []
    for m in matches:
        it = _holder(m.box, pieces)
        if it and any(line and same_line(line, it) for line in lines):
            here.append(m)
    most = max((m.rank for m in here), default=0)
    return [m for m in here if m.rank == most]


def _candidates(first, matches, best, anchors):
    """The closest one, and those that come next: the closest one right below
    the name, and the closest one below it. The button of the entry above, or
    of the one beside it, is often closer than its own."""
    def over(m, a):
        return a.box[0] < m.box[0] + m.box[2] and \
            m.box[0] < a.box[0] + a.box[2]
    below = [m for m in matches if any(
        m.box[1] > a.box[1] - 0.7 * a.box[3] for a in best)]
    under = [m for m in below if any(over(m, a) for a in best)]
    out = [first]
    for some in (under, below):
        some = qh_text.nearest(some, anchors) if some else []
        if len(some) == 1 and some[0] not in out:
            out += some
    return out


def of_another(match, anchor, matches, pieces):
    """Whose button `match` is, when it is not the one of the anchor's entry:
    the label it belongs to, or the button itself when that is not clear. None
    when it is the anchor's, as far as the lines tell. matches: all buttons
    with these words; pieces: all that was read."""
    home, it = (_holder(m.box, pieces) for m in (anchor, match))
    if home is None or it is None or same_line(home, it):
        return None
    lines = _Lines(match, matches, pieces, home, it)
    for rule in RULES:
        whose = rule(lines)
        if whose is not None:
            return whose or None
    return None


class _Lines:
    """The lines around a name (home) and a button on another line (it). Each
    rule says whose button it is: "" the name's, None when it cannot tell."""

    def __init__(self, match, matches, pieces, home, it):
        self.match, self.matches, self.pieces = match, matches, pieces
        self.home, self.it, self.tall = home, it, home.h
        self.font = _Font(pieces)
        self.room = max(2, 0.2 * home.h)  # px: lines are as exact as this
        self.x, self.y = match.box[:2]
        self.down = self.y - home.y
        self.only = len(matches) == 1
        self.others = [p for p in pieces if p is not home and p is not it]
        buttons = [_holder(m.box, pieces) for m in matches]
        self.labels = [p for p in self.others
                       if not any(p is b for b in buttons)]
        self.beside = [p for p in self.others if same_line(p, home)]
        self.column = self.column_of(home)
        self.above = [p for p in self.column
                      if p.y <= self.y + 0.7 * self.tall]
        self.between = [p for p in self.above if p.y > home.y]

    def near(self, a, b):
        return abs(a - b) <= max(3, 0.35 * self.tall)

    def lined(self, p, q):
        """Do these two start at the same x, with or without an icon?"""
        return any(self.near(a, b) for a in _starts(p) for b in _starts(q))

    def column_of(self, q):
        """The lines above and below that start where this one does; or that
        are centred like it, when nearly all of them are."""
        lines = [p for p in self.labels if not same_line(p, q) and
                 0.5 * self.tall <= p.h <= 1.7 * self.tall]
        lined = [p for p in lines if self.lined(p, q)]
        here = [p for p in lines if _over(p, q)]
        centred = [p for p in here if self.near(_center(p), _center(q))]
        if len(centred) > max(len(lined), 0.8 * len(here)):
            lined = centred
        return sorted(lined, key=lambda p: p.y)

    def alike(self, label, box=None):
        """How many labels have such a button where this one has it (or the
        one at `box`)."""
        x, y, w, _ = box or self.match.box
        down, start, center = y - label.y, x - _starts(label)[1], \
            x + w / 2 - _center(label)
        return sum(self.near(m.box[1] - p.y, down) and (
            self.near(m.box[0] - _starts(p)[1], start) or
            self.near(m.box[0] + m.box[2] / 2 - _center(p), center))
            for m in self.matches for p in self.pieces)

    def last(self):
        """The last line that starts below the name, down to the button."""
        return self.between[-1].text if self.between else self.match.piece

    def cells(self, line):
        """What stands beside a line, but for these buttons."""
        return [p for p in self.labels if p is not line and same_line(p, line)]

    def level(self, p):
        """Are its letters as large as those of the name?"""
        return self.font.level(p, self.home)

    def like(self, p):
        """Is this a line of the same kind as the name's? The rows below a
        heading are not: they have more beside them (other buttons, which
        come again on other lines, do not count: an entry may have none)."""
        return self.level(p) and (bool(self.cells(self.home)) or all(
            self.button(c) for c in self.cells(p)))

    def name(self, p):
        """Can this be the name of another entry?"""
        return self.like(p) and self.unique(p)

    def unique(self, p):
        """What is written several times is no name: a value, an answer,
        another button."""
        return sum(q.text == p.text for q in self.pieces) < 2

    def button(self, piece):
        """Is this one of the other buttons? They say the same on most lines
        that have the button asked for; values in a table do not."""
        words = [q.text for q in self.labels if self.near(q.x, piece.x)]
        return max(map(words.count, words)) >= max(2, sum(
            self.near(m.box[0], self.x) for m in self.matches) / 2)

    def kin(self, line):
        """Is this for sure another entry: the same columns, or all lines at
        even distances?"""
        here, there = self.cells(self.home), self.cells(line)
        if here or there:
            return any(self.under(a, b) for a in here for b in there)
        return self.like(line) and self.all_even(same_line(line, self.it))

    def all_even(self, unread=False):
        """Are the lines of the name's column all as far apart? unread: some
        may be missing."""
        ys = sorted([self.home.y] + [p.y for p in self.column])
        steps = [b - a for a, b in zip(ys, ys[1:])]
        if len(steps) < 2:
            return False
        least = min(steps)
        times = [round(d / least) if unread else 1 for d in steps]
        return all(abs(d - n * least) <= self.room
                   for d, n in zip(steps, times)) and \
            2 * times.count(1) >= len(times)

    def under(self, a, b):
        return min(abs(a.x - b.x), abs(a.x + a.w - b.x - b.w),
                   abs(a.x + a.w / 2 - b.x - b.w / 2)) <= 0.3 * self.tall or \
            self.lined(a, b)

    # -- the rules, in this order ------------------------------------------

    def misread(self):
        """The same button closer to the name, if only it was read right."""
        x, y, w, h = self.match.box
        limit, word = len(self.match.piece) / 3, qh_text.seen_as(
            self.match.piece)
        for p in self.others:
            if min(abs(p.x - x), abs(p.x + p.w / 2 - x - w / 2)) <= 0.3 * h \
                    and abs(_middle(p) - _middle(self.home)) + 0.5 * h < \
                    abs(_middle(self.it) - _middle(self.home)) and \
                    p.conf < qh_text.SURE and 0 < qh_text.misread(
                        word, qh_text.seen_as(p.text), limit) <= limit:
                return p.text
        return None

    def rows(self):
        """Another button stands on both lines, one below the other: then
        these are two entries, whatever was read of their names. (One sign
        may be a separator, or an icon.)"""
        here, there = ([(qh_text.seen_as(c.text), c) for c in self.cells(p)]
                       for p in (self.home, self.it))
        if not any(a == b and len(a) > 1 and self.under(p, q)
                   for a, p in here for b, q in there):
            return None
        return next((p.text for p in self.column if same_line(p, self.it)),
                    self.match.piece)

    def row(self):
        """On the line of another name, in a table or a list; or on one whose
        name was not read, with the columns of this table."""
        names = [p for p in self.column if same_line(p, self.it)]
        for p in names:
            if self.unique(p) and self.kin(p) and (
                    self.cells(self.home) or len(self.column) > 2 or
                    any(q.y > p.y for q in self.column)) and \
                    not self.set_off():
                return p.text
        return None if names or self.over(self.home) or self.set_off() \
            else next((
                b.text for a in self.cells(self.home)
                for b in self.cells(self.it)
                if self.under(a, b) and not self.button(b) and
                self.font.level(a, b)), None)

    def set_off(self):
        """Is it below the last line, the only one, and further from it than
        the lines are from each other? So are the buttons of a dialog."""
        ys = sorted([self.home.y] + [q.y for q in self.column
                                     if not same_line(q, self.it)])
        steps = sorted(b - a for a, b in zip(ys, ys[1:]))
        return self.only and self.y > ys[-1] and (
            not steps or self.y - ys[-1] > steps[len(steps) // 2] + self.room)

    def usual(self):
        """The others stand on the line of a name; this one does not stand on
        the line of this one."""
        beside = sum(any(same_line(p, m) for p in self.column
                         if self.name(p))
                     for m in (_holder(m.box, self.pieces)
                               for m in self.matches
                               if self.near(m.box[0], self.x)) if m)
        return self.last() if beside >= max(2, self.alike(self.home)) \
            else None

    def alone(self):
        """The only one with these words is the one that is meant, unless it
        is in another entry of a list for sure."""
        if not self.only:
            return None
        card = self.card_above()
        if card not in (None, self.home):
            return card.text
        same = [p for p in self.column if self.name(p)]
        on = [p for p in reversed(same) if p.y <= self.y + 0.7 * self.tall]
        step, one, lines = self.step()
        if one and lines > 1 and on and self.recurs(step, lines) and not \
                -0.7 * self.tall <= self.down < step - 0.7 * self.tall and \
                self.column[-1].y - self.column[0].y > 1.9 * step:
            return on[0].text
        if self.down > 0:  # below the name: only when the list goes on
            on = [p for p in on if p.y > self.home.y and any(
                q.y > max(p.y, self.y + 0.7 * self.tall) for q in same)]
        return next((p.text for p in on if self.kin(p) or self.parts(p)), "")

    def parts(self, line):
        """Is something smaller or set further in between this line and the
        name's? Then both are names, each with its details."""
        top, end = sorted((self.home, line), key=lambda p: p.y)
        return self.level(line) and any(
            top.y < p.y < end.y and not same_line(p, top) and
            not same_line(p, end) and (
                (p in self.column or self.lined(p, top)) and
                self.font.smaller(p, top) or
                max(3, 0.35 * self.tall) < p.x - _starts(top)[1] <
                4 * self.tall and not self.near(
                    p.x + p.w / 2, top.x + top.w / 2))
            for p in self.labels)

    def card_above(self):
        """The one of the names side by side that it stands right under."""
        if self.down <= 0:
            return None
        return next((p for p in [self.home] + self.beside
                     if self.level(p) and _words(p.text) and (
                         self.near(self.x + self.match.box[2] / 2, _center(p))
                         or -0.35 * self.tall <= self.x - _starts(p)[1] <=
                         1.2 * self.tall)), None)

    def over(self, p):
        """Is the button right below this label, or partly?"""
        return _over(self.it, p)

    def card(self):
        """Cards side by side: it is under another name on this line. (Under
        a price it is still the button of this line.)"""
        if self.over(self.home):
            return None
        under = next((p for p in self.beside if self.over(p)), None)
        if under and not self.unique(under):
            return None
        if under and _words(under.text) and \
                under.text.replace(" ", "").isalpha():
            return under.text
        under = max((p for p in self.beside + [self.home]
                     if p.x <= self.x + 0.7 * self.tall),
                    key=lambda p: p.x, default=self.home)
        if under is self.home:
            return None
        rows = sum(abs(m.box[0] - self.x) <= self.tall for m in self.matches)
        if self.alike(under) > rows or _words(under.text) > (rows > 1):
            return under.text
        return None

    def order(self):
        """A name is read before its button, unless more have it above."""
        if self.down >= -0.7 * self.tall:
            return None
        if self.above:
            return self.above[-1].text
        across = self.x - _starts(self.home)[1]
        below = [self.alike(p, m.box) for m in self.matches
                 for p in self.pieces if m.box[1] > p.y + 0.7 * self.tall and
                 self.near(m.box[0] - _starts(p)[1], across)]
        return self.match.piece if max(below, default=0) >= self.alike(
            self.home) else ""

    def step(self):
        """(after how many pixels the next entry begins or None, is that sure,
        how many lines an entry has)."""
        columns = [[p.y for p in self.column_of(q)] + [q.y]
                   for q in [self.home] + self.beside]
        buttons = sorted(m.box[1] for m in self.matches
                         if self.near(m.box[0], self.x))
        step, one = spacing(columns, buttons, 1.2 * self.tall, self.room)
        if step is None:
            step = grid(columns[:1] + [buttons], 1.2 * self.tall, self.room)
        if step is None:
            return None, False, 0
        ys = sorted(set(columns[0]))
        return step, one, max(sum(y <= v < y + 0.9 * step for v in ys)
                              for y in ys)

    def recurs(self, step, lines):
        """Is there a line like the name one or two steps from it?"""
        return any(abs(abs(p.y - self.home.y) - k * step) <= self.room
                   for p in self.column for k in (1, 2)
                   if (self.level(p) if lines > 1 else self.name(p)))

    def even(self):
        """At even distances, it is the name's before the next one begins."""
        step, one, lines = self.step()
        if step and not self.recurs(step, lines):
            return None
        if step and self.down >= step - 0.7 * self.tall:
            names = [p for p in self.between if self.name(p)]
            return names[-1].text if names and (
                lines > 1 or same_line(names[-1], self.it)) else None
        return "" if one or not self.between else None

    def headed(self):
        """Is the first line below the name as far from it as the first line
        below each heading is? Then it does not begin an entry. Between the
        sections the gap is wider still."""
        lines = sorted([self.home] + self.column, key=lambda p: p.y)
        down = self.between[0].y - self.home.y
        if max(b.y - a.y for a, b in zip(lines, lines[1:])) <= WIDER * down:
            return False
        after = [abs(c.y - b.y - down) <= self.room
                 for a, b, c in zip([None] + lines, lines, lines[1:])
                 if b is not self.home and (
                     a is None or b.y - a.y > WIDER * down)]
        return 2 * sum(after) > len(after)

    def gaps(self):
        """A line further from the one above it than others are, or one that
        is like the name's, begins an entry of its own."""
        if not self.between:
            return ""
        ys = sorted([self.home.y] + [p.y for p in self.column])
        steps = [b - a for a, b in zip(ys, ys[1:])]
        last, after = self.between[-1], next(
            (p for p in self.column if p.y > self.y + 0.7 * self.tall), None)
        if after and self.name(last) and not same_line(last, self.it) and \
                after.y - last.y <= min(steps) + self.room:
            return last.text  # between the two there is no room for a line
        alone = max(steps) <= WIDER * min(steps)  # nothing to compare with
        for p in self.between[not alone and self.headed():]:
            gap = p.y - max(y for y in ys if y < p.y)
            if self.name(p) and (
                    gap > WIDER * min(steps) or self.parts(p) or
                    # as far apart as they are, there is room for a button
                    alone and gap > self.y - p.y + 0.7 * self.tall):
                return p.text
        return ""


RULES = [_Lines.misread, _Lines.rows, _Lines.row, _Lines.alone, _Lines.card,
         _Lines.order, _Lines.even, _Lines.usual, _Lines.gaps]


def grid(columns, least, room):
    """The even distance at which all these lines lie, when some of the places
    are empty (not read, or no button there); None when there is none."""
    ys = [y - column[0] for column in map(sorted, columns) if column
          for y in column]
    if len(ys) < 4:
        return None
    for step in sorted({abs(a - b) for a in ys for b in ys}, reverse=True):
        places = {round(y / step) for y in ys} if step > least else ()
        if len(places) > 2 and all(
                abs(y - step * round(y / step)) <= room for y in ys) and \
                len(places) >= 0.6 * (max(places) - min(places) + 1):
            return step
    return None


def spacing(columns, buttons, least, room):
    """(after how many pixels the same comes again, is that one entry?),
    (None, False) when they are not evenly spaced. columns: lists of the y of
    lines that start at the same x; buttons: the y of the same button in one
    column; least: no entry is lower than this; room: how exact places are."""
    columns = [sorted(set(c)) for c in columns]
    if max(map(len, columns)) < 3:
        return None, False

    def fit(step):
        """(share of the lines that have another one a step below, share of
        the lines that belong to such a pair)"""
        due, hit, paired = 0, 0, set()
        for n, ys in enumerate(columns):
            for y in ys:
                if y + step <= ys[-1] + room:
                    due += 1
                    to = next((v for v in ys if abs(v - y - step) <= room),
                              None)
                    if to is not None:
                        hit += 1
                        paired |= {(n, y), (n, to)}
        if hit < 2:
            return 0, 0
        return hit / due, len(paired) / sum(
            len(ys) for ys in columns if ys[-1] - ys[0] >= step - room)
    fits = {step: fit(step) for step in {
        b - a for ys in columns for i, a in enumerate(ys)
        for b in ys[i + 1:i + 9] if b - a > least}}
    best = max((a * b for a, b in fits.values()), default=0)
    if best < EVEN:
        return None, False
    step = min(s for s, (a, b) in fits.items() if a * b >= best - 0.08)
    apart = [b - a for a, b in zip(buttons, buttons[1:])]
    # lines that were not read make two or three steps look better than one
    for n in range(7, 1, -1):
        part = step / n
        if part <= least:
            continue
        a, b = fit(part)
        at = [(y - columns[0][0]) / part for ys in columns for y in ys]
        whole = [round(k) for k in at if abs(k - round(k)) <= 0.1]
        if a >= 0.5 and (b > 0.8 or len(whole) == len(at)) and (
                len({k % n for k in whole}) == n or
                any(round(d / part) % n and
                    abs(d / part - round(d / part)) <= 0.1 for d in apart)):
            step = part
            break
    # two of these buttons within a step: entries of different height that
    # take turns, and the step is that of a whole turn
    return step, best > 0.9 and min(apart, default=step) > 0.9 * step


def same_line(a, b):
    """Are these two pieces beside each other?"""
    return min(a.y + a.h, b.y + b.h) - max(a.y, b.y) > 0.4 * min(a.h, b.h)


def _holder(box, pieces):
    """The piece that these words are in, or most of them. Where a word was
    read can be a few pixels off the ink of its line."""
    return max((p for p in pieces if _shared(p, box) > 0),
               key=lambda p: _shared(p, box), default=None)


def _shared(piece, box):
    x, y, w, h = box
    return max(0, min(piece.x + piece.w, x + w) - max(piece.x, x)) * \
        max(0, min(piece.y + piece.h, y + h) - max(piece.y, y))


def _starts(piece):
    """Where it begins: with an icon beside the words, and without."""
    return piece.x, next((x for word, x, _ in piece.words
                          if not qh_text._icon(word)), piece.x)


def _over(p, q):
    """Is one of these right above the other, or partly?"""
    return p.x < q.x + q.w and q.x < p.x + p.w


def _center(piece):
    return piece.x + piece.w / 2


class _Font:
    """How large letters are. A piece has the box of its ink: "moss" is lower
    than "Moss", which is lower than "Mossy", and by how much is up to the
    font. The right proportions are those that make most lines of a window
    the same few sizes."""
    TRIES = ((0.72, 0.65, 0.78),  # how high small letters are, of capitals
             (0, 0.07, 0.14),     # how much higher than those "d" and "l" are
             (0.24, 0.18, 0.3),   # how deep "g" hangs
             (1, 0.5),            # "p", as a part of that
             (0.2, 0.1, 0))       # brackets and commas

    def __init__(self, pieces):
        kinds = {}
        for text, h in {(p.text, p.h) for p in pieces}:  # each once
            key = h, self.kind(text)
            kinds[key] = kinds.get(key, 0) + 1
        kinds = list(kinds.items())
        self.best = [values[0] for values in self.TRIES]
        most = self.alike(kinds)
        for i, values in 2 * list(enumerate(self.TRIES)):
            for value in values:
                last, self.best[i] = self.best[i], value
                same = self.alike(kinds)
                if same > 1.02 * most:
                    most = same
                else:
                    self.best[i] = last

    def alike(self, kinds):
        """How many of these are of the same size."""
        sizes = [(h / self.factor(kind), n) for (h, kind), n in kinds]
        return sum(n * m * max(0, 1.5 - abs(a - b))
                   for i, (a, n) in enumerate(sizes)
                   for b, m in sizes[i + 1:])

    @staticmethod
    def kind(text):
        """(the highest letter in it, what hangs below the line)."""
        return 2 if any(c in "bdfhkl" for c in text) else \
            1 if any(c.isupper() or c.isdigit() or c in "it"
                     for c in text) else 0, \
            1 if any(c in "gjy" for c in text) else \
            2 if any(c in "pq" for c in text) else \
            3 if any(c in ",;()|/" for c in text) else 0

    def factor(self, kind):
        """The height of the ink, of capitals 1 high."""
        small, more, deep, tail, mark = self.best
        return (small, 1, 1 + more)[kind[0]] + \
            (0, deep, deep * tail, mark)[kind[1]]

    def size(self, piece):
        return piece.h / self.factor(self.kind(piece.text))

    def level(self, a, b):
        """Can these two be of the same size? The ink is exact to a pixel."""
        x, y = self.size(a), self.size(b)
        return abs(x - y) <= max(1.3, 0.09 * max(x, y))

    def smaller(self, a, b):
        return self.size(a) < 0.88 * self.size(b)


def _words(text):
    """How many words: a name has some, a price or a number has none."""
    return sum(w.isalpha() and len(w) > 2 for w in text.split())


def _middle(piece):
    return piece.y + piece.h / 2
