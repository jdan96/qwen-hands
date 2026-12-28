"""Finds a target by its words, and waits for it.

With coordinates the AI can only act on the screen it has seen, so every new
window, menu or page costs it another turn. A target named by its words can
be planned before it exists: the step waits until the words are there and
stand still, checks that they are there only once, and only then gives a
place to click. When a guess was wrong nothing is clicked, and the reason
says what is on the screen instead.

It only looks. The caller does the clicking.
"""

import collections
import time

import qh_rows
import qh_still
import qh_text

WAIT_S = 10.0       # the longest wait for the words
STILL_S = 3.0       # ...but not when the window stood still this long
LINE_AFTER_S = 0.8  # a part of a longer label counts only after this
SKIP_AFTER_S = 0.7  # an optional target is given up this early
REACT_S = 0.7       # a click may show its effect this late
QUESTION_S = 1.2    # ...or when a smaller window stands in front this long
STAND_S = 0.08      # a window that changed must stand still this long
CLOSER_AFTER_S = 0.15  # ...and this long before a closer look at its letters
STOOD_S = 0.4       # ...or, while a part of it never rests, the words must
BIG = 0.04          # share of the window that changes when a page does
CELL = 16           # changes are compared in squares of this many pixels
FRESH_S = 0.3          # so old may the picture from before typing be
WHOLE_S = 2.0          # what is around the window is looked at this often
VIEWS_KEPT = 8         # screens whose words are remembered (11 MB each)
CARET = 4           # so few changed squares are a blinking cursor
RESTLESS_S = 1.0    # what changes for so long, a video or a game, never rests
REST_S = 0.5        # ...until it has not changed for this long
TILE = 8            # it is looked at in tiles of this many squares

Target = collections.namedtuple("Target", "x y box words note")
# x, y and box (x, y, w, h) in screen pixels


class NotThere(Exception):
    """The words did not appear, or it is not clear which ones are meant."""


class Missing(NotThere):
    """No label in the window in front is these words. (Not: there are
    several, or none has a field.)"""


class NotHere(Exception):
    """From area(): the window in front is not one to look in."""


def as_words(value):
    """["Save", "Save as"] from a string or a list of strings; ValueError."""
    words = [value] if isinstance(value, str) else value
    if not isinstance(words, (list, tuple)) or not words or not all(
            isinstance(w, str) and qh_text.plain(w) for w in words):
        raise ValueError("must be the words shown there, or a list of "
                         "alternatives")
    return list(words)


def changed_cells(a, b):
    """2-D bool array: which CELL x CELL squares of two pictures differ.
    None when the pictures cannot be compared."""
    if a is None or b is None or a.shape != b.shape:
        return None
    import numpy as np
    h, w = a.shape[0] // CELL * CELL, a.shape[1] // CELL * CELL
    if not h or not w:
        return None
    # eight colours at a time: 3 ms for a whole screen, not 60
    a, b = (np.ascontiguousarray(p).reshape(len(p), -1)[:h, :w * 3].view(
        np.uint64) for p in (a, b))
    differ, each = a != b, CELL * 3 // 8
    across = differ[:, 0::each].copy()
    for i in range(1, each):
        across |= differ[:, i::each]
    return np.logical_or.reduceat(across, np.arange(0, h, CELL), axis=0)


class Restless:
    """The parts of the screen that move all the time by themselves: a video,
    a game, an animated page. To wait until they stand still is to wait for
    ever, and what moves there is not what an action did."""

    def __init__(self):
        self.since = self.until = None  # per tile: moving from, seen at

    def see(self, cells, was, now):
        """Learn from the squares that changed between the pictures taken at
        `was` and `now`. Reading can take long: what moves in each picture
        did not rest in between."""
        import numpy as np
        if cells is None:
            return
        h, w = (-(-n // TILE) for n in cells.shape)
        full = np.zeros((h * TILE, w * TILE), bool)
        full[:cells.shape[0], :cells.shape[1]] = cells
        moved = full.reshape(h, TILE, w, TILE).any(axis=(1, 3))
        if self.since is None or self.since.shape != moved.shape:
            self.since = np.full((h, w), np.inf)
            self.until = np.full((h, w), -np.inf)
        rested = was - self.until > REST_S
        self.since[rested] = np.inf
        # what moves on into the next tile is still the same thing
        wide = np.pad(self.since, 1, constant_values=np.inf)
        around = np.min([wide[1 + a:h + 1 + a, 1 + b:w + 1 + b]
                         for a in (-1, 0, 1) for b in (-1, 0, 1)], axis=0)
        self.since[moved] = np.minimum(around, now)[moved]
        self.until[moved] = now

    def mask(self, shape):
        """2-D bool array of `shape`: the squares in restless tiles."""
        import numpy as np
        if self.since is None or self.since.shape != tuple(
                -(-n // TILE) for n in shape):  # the screen's size changed
            return np.zeros(shape, bool)
        tiles = self.until - self.since >= RESTLESS_S
        return tiles.repeat(TILE, 0).repeat(TILE, 1)[:shape[0], :shape[1]]


def _middle_in(cells, box):
    """Is the middle of a box (picture pixels) in one of these squares?"""
    y, x = (min(max(int(box[i] + box[i + 2] / 2) // CELL, 0),
                cells.shape[1 - i] - 1) for i in (1, 0))
    return bool(cells[y, x])


def grown_from(cells, seeds):
    """The changed squares connected to one of the seed squares."""
    got = cells & seeds
    while True:
        more = got.copy()
        more[1:] |= got[:-1]
        more[:-1] |= got[1:]
        more[:, 1:] |= got[:, :-1]
        more[:, :-1] |= got[:, 1:]
        more &= cells
        if (more == got).all():
            return got
        got = more


def list_of(pieces, limit=700):
    """The labels in view, for the AI: short ones, in reading order."""
    out, size = [], 0
    for p in pieces:
        text = qh_text.label_of(p)
        if len(text) < 2 or len(text) > 48 or p.conf < 55 or text in out:
            continue
        size += len(text) + 3
        if size > limit:
            out.append("...")
            break
        out.append(text)
    return " | ".join(out)


class Finder:
    """grab(rect=None) -> (picture of the screen, or of that rectangle in
    screen pixels, as a numpy array; picture pixels per screen pixel);
    area() -> screen rectangle of the window in front, None for the whole
    screen, or NotHere; stopped() -> bool; nap(seconds): wait for a change."""

    def __init__(self, grab, area, stopped, nap, reader=None,
                 clock=time.monotonic):
        self.grab, self.area = grab, area
        self.stopped, self.nap, self.clock = stopped, nap, clock
        self.reader = reader or qh_text.Reader()
        self.pieces = []       # what was read last...
        self.read_from = None  # ...from (picture, places)
        self.compared = []     # [(picture, picture, their changed squares)]
        self.newest, self.looked = None, -1e9  # last picture in find(), when
        self.whole = -1e9, 1.0  # when the last whole picture was, its scale
        self.ready = {}  # fields found ahead of their turn, see prepare()
        self.just = None  # the picture in which such a button still stood
        self.views = []        # [(picture, places, pieces)] seen, last first
        self.unhide = None     # closes a list that a field has opened
        self.careful = False   # such lists open on a timer here
        self.close = None      # (labels, picture, places, pieces), _closer()
        self.stood = None      # pieces that stood still, for an _at_rest() one
        self.lesson = None     # what before_lesson() kept for learn()
        self.tidy = None       # the screen after one was closed for a click
        self.leaving = None    # the field that was typed in right before it
        self.lost = None       # the field whose text is not in it
        self.moves = False     # does something always move in this window?
        self.restless = Restless()
        self.covered = []      # [x, y, w, h] on the screen that grab() blanks
        self.forget()

    def forget(self):
        self.before = None    # the screen just before the last action
        self.blank = []       # ...and what was covered then
        self.acted = 0.0      # when that was
        self.acted_before = 0.0  # and the one before it
        self.at = None        # where the last click went
        self.last = None      # (plain words, box) of the last click by words
        self.acted_in = None  # the window of the last action: its place
        self.quick = False    # an action that opens nothing (typing)
        self.old = []         # the texts that were in view then
        self.still = 0.0      # since when the window has not changed
        self.entered = None   # the field that was typed in last: qh_suggest

    def note(self, at=None, target=None, quick=False, seen=None):
        """Call this just before an action. What is new after it is the
        likelier target, and tells whether the action did anything. `seen`:
        the picture of now, when the caller has just taken one."""
        just, self.just = self.just, None
        if seen is not None:
            self.before = seen
        elif target is not None and just is not None:
            self.before = just  # a prepared one: that was not read again
        elif target is not None and self.read_from:
            self.before = self.read_from[0]  # find() has just looked
        elif quick and (self.ready or
                        self.clock() - self.looked < FRESH_S):
            self.before = self.newest  # typing is not compared that closely
        else:
            self.before = self.grab()[0]
        self.blank = self.covered
        if not quick:
            self.looked = -1e9  # what this does is not in that picture
            self.ready = {}
        self.acted_before = self.acted
        self.at, self.quick, self.acted = at, quick, self.clock()
        self.last, self.old = None, []
        self.acted_in = self.read_from and self.read_from[1][0]
        if target is not None:
            self.last = qh_text.plain(target.words), target.box
            self.old = [p for p in self.stood or self.pieces
                        if len(qh_text.plain(p.text)) > 2 and p.conf > 60 and
                        qh_text.plain(p.text) != self.last[0]]

    def _question(self, place):
        """Has a smaller window come up since the last action? What is waited
        for does not come before that has its answer."""
        def size(p):
            return (p[2] - p[0]) * (p[3] - p[1])
        import qh_fill
        return bool(self.acted_in) and size(place) < 0.6 * size(
            self.acted_in) and not qh_fill.says_loading(self.pieces)

    def _look(self, rect):
        """(picture of the screen, scale). After typing only the window can
        be new, and its part alone comes much sooner (4 ms for a dialog, 49
        for a whole screen): the rest stays as in the last whole picture. A
        click can open a menu beyond the window, so all is looked at then."""
        if self.quick and rect and self.newest is not None and \
                self.clock() - self.whole[0] < WHOLE_S:
            height, width = self.newest.shape[:2]
            scale = self.whole[1]
            x, y = (max(0, int(v)) for v in rect[:2])
            w = min(int(width / scale), int(rect[0] + rect[2])) - x
            h = min(int(height / scale), int(rect[1] + rect[3])) - y
            if w > 0 and h > 0 and scale == int(scale):
                part, _ = self.grab([x, y, w, h])
                x, y, w, h = (int(v * scale) for v in (x, y, w, h))
                if part.shape == (h, w, 3):
                    full = self.newest.copy()
                    full[y:y + h, x:x + w] = part
                    return full, scale
        full, scale = self.grab()
        self.whole = self.clock(), scale
        return full, scale

    def _changed(self, a, b):
        """changed_cells of two pictures, remembered for a moment."""
        for x, y, cells in self.compared:
            if x is a and y is b:
                return cells
        cells = changed_cells(a, b)
        self.compared = self.compared[-2:] + [(a, b, cells)]
        return cells

    def _calm(self, a, b):
        """_changed, without what moves all the time by itself."""
        cells = self._changed(a, b)
        return None if cells is None else \
            cells & ~self.restless.mask(cells.shape)

    def _blanked(self, full, scale):
        """2-D bool array: the squares of windows that grab() left blank
        before the last action, or now. A difference there is not what the
        action did."""
        import numpy as np
        cells = np.zeros([n // CELL for n in full.shape[:2]], bool)
        for x, y, w, h in self.blank + self.covered:
            x0, y0, x1, y1 = (max(0, int(v * scale)) // CELL
                              for v in (x, y, x + w, y + h))
            cells[y0:y1 + 1, x0:x1 + 1] = True
        return cells

    def _in_restless(self, full, box):
        """Does the middle of a box (picture pixels) lie in such a part?"""
        return _middle_in(self.restless.mask(
            (full.shape[0] // CELL, full.shape[1] // CELL)), box)

    # -- where to look -----------------------------------------------------

    def _places(self, full, scale, rect=False):
        """Rectangles (x0, y0, x1, y1) of the picture to read: the window in
        front, and a menu or list that the last click opened beyond it."""
        height, width = full.shape[:2]
        if rect is False:
            rect = self.area()
        if rect is None:
            return [(0, 0, width, height)]
        x0, y0 = int(rect[0] * scale), int(rect[1] * scale)
        x1 = min(width, int(round((rect[0] + rect[2]) * scale)))
        y1 = min(height, int(round((rect[1] + rect[3]) * scale)))
        x0, y0 = max(0, x0), max(0, y0)
        places, was = [(x0, y0, x1, y1)], self.acted_in
        if self.at is None or (x1 - x0) * (y1 - y0) > 0.93 * width * height:
            return places
        if was and (abs(was[2] - was[0] - x1 + x0) > CELL or
                    abs(was[3] - was[1] - y1 + y0) > CELL):
            return places  # another window: what moved is the one before
        cells = self._changed(self.before, full)
        if cells is None or not cells.any():
            return places
        import numpy as np
        seeds = np.zeros_like(cells)
        cx, cy = (int(v * scale) // CELL for v in self.at)
        seeds[max(0, cy - 3):cy + 4, max(0, cx - 6):cx + 7] = True
        popup = grown_from(cells, seeds)
        if popup.any():
            ys = np.flatnonzero(popup.any(axis=1))
            xs = np.flatnonzero(popup.any(axis=0))
            box = (int(xs[0]) * CELL, int(ys[0]) * CELL,
                   (int(xs[-1]) + 1) * CELL, (int(ys[-1]) + 1) * CELL)
            if box[0] < x0 - CELL or box[1] < y0 - CELL or \
                    box[2] > x1 + CELL or box[3] > y1 + CELL:
                places.append(box)
        return places

    def _known_view(self, full, places):
        """When a screen seen before comes back, go on from what was read on
        it then: _read() reads only what is different now, so that a new
        dialog or a second button is seen as ever. True when it looks just as
        it did then: it has arrived, and need not be watched to stand still."""
        if self.read_from and self.read_from[1] == places:
            cells = self._changed(self.read_from[0], full)
            if cells is not None and _share(cells, places)[1] < BIG:
                return False  # still the one that was read last
        few = full[8::64, 8::64].astype(int)
        for view in self.views:
            if view[1] != places or view[0].shape != full.shape or \
                    (abs(view[0][8::64, 8::64] - few) > 24).any(
                        axis=2).mean() > 3 * BIG:
                continue
            count, share = _share(changed_cells(view[0], full), places)
            if share < BIG:
                self.read_from, self.pieces = view[:2], view[2]
                return count <= CARET
        return False

    def _keep_view(self):
        picture, places = self.read_from
        few = picture[8::64, 8::64].astype(int)
        # the newest of those that look alike is enough
        self.views = [(picture, places, self.pieces)] + [
            v for v in self.views if v[1] != places or
            v[0].shape != picture.shape or
            (abs(v[0][8::64, 8::64] - few) > 24).any(axis=2).mean() > BIG
        ][:VIEWS_KEPT - 1]

    def _read(self, full, scale, places):
        """Read the places, or only what changed in them since last time."""
        if self.read_from and self.read_from[1] == places and \
                self.read_from[0].shape == full.shape:
            old, pieces = self.read_from[0], self.pieces
            for place in places:
                box = _changed_box(self._changed(old, full), place)
                if box is None:
                    continue
                x0, y0, x1, y1 = place
                if (box[2] - box[0]) * (box[3] - box[1]) > \
                        0.6 * (x1 - x0) * (y1 - y0):
                    box = place
                else:
                    box = _with_whole(box, pieces, place)
                pieces = [p for p in pieces if not _inside(p, box)] + \
                    self._read_box(full, scale, box)
        else:
            pieces = []
            for n, place in enumerate(places):
                pieces += [p for p in self._read_box(full, scale, place)
                           if not n or not any(
                               q.text == p.text and abs(q.x - p.x) < 6 and
                               abs(q.y - p.y) < 6 for q in pieces)]
        self.pieces, self.read_from = pieces, (full, places)

    def _read_box(self, full, scale, box):
        x0, y0, x1, y1 = box
        if x1 - x0 < 8 or y1 - y0 < 8:
            return []
        return [p._replace(x=p.x + x0, y=p.y + y0, words=tuple(
            (t, x + x0, w) for t, x, w in p.words))
            for p in self.reader.read(full[y0:y1, x0:x1], scale,
                                      self.stopped)]

    def _closer(self, full, scale, places, words, near):
        """The pieces after a closer look for these words in lettering that
        is hard to read; None when they are not there. Once per screen."""
        look = getattr(self.reader, "again", None)
        if look is None:
            return None
        labels, seen = tuple(words) + tuple(near or ()), self.close
        if seen and seen[0] == labels and seen[2] == places and (
                seen[1] is full or seen[1].shape == full.shape and _share(
                    self._changed(seen[1], full), places)[0] <= CARET):
            return seen[3]
        out = []
        for x0, y0, x1, y1 in places:
            got = look(full[y0:y1, x0:x1], labels, scale, self.stopped)
            out += [p._replace(x=p.x + x0, y=p.y + y0, words=tuple(
                (t, x + x0, w) for t, x, w in p.words)) for p in got or ()]
        self.close = labels, full, places, out
        return out

    def before_lesson(self, at, words, near=None):
        """What is at this point of the screen says one of `words` (lists),
        and one of `near` is on its row: keep how it looks, just before it is
        clicked there."""
        try:
            rect = self.area()
        except NotHere:
            rect = None
        full, scale = self.grab()
        places = self._places(full, scale, rect)
        if self.moves:  # show what stands still, as when it was looked for
            moving = qh_still.Moving()
            moving.add(self.clock(), full, places)
            while not moving.due(self.clock()) and not self.stopped():
                self.nap(0.07)
                full = self.grab()[0]
                moving.add(self.clock(), full, places)
            full = moving.picture(self.clock(), full)[0]
        self.lesson = full, scale, places, at, words, near

    def learn(self):
        """After that click: learn what their letters look like, so that they
        are found by their words from now on. What to tell the AI."""
        full, scale, places, at, words, near = self.lesson
        self.lesson, look = None, self.reader.teach
        if self.reader.error():
            return self.reader.error()
        x, y = at[0] * scale, at[1] * scale
        x0, y0, x1, y1 = next((p for p in places
                               if p[0] <= x <= p[2] and p[1] <= y <= p[3]),
                              (0, 0) + full.shape[1::-1])
        sure = near_too = False
        for word in words:
            sure, near_too = look(full[y0:y1, x0:x1], x - x0, y - y0, word,
                                  near and near[0], scale, self.stopped)
            if sure:
                break
        # what was read before was read without knowing them
        self.read_from, self.close, self.views = None, None, []
        no = "what stands there could not be learned as %r" % words[0]
        if not sure and not near_too:
            return no
        return "%r is found by its words from now on%s" % (
            words[0] if sure else near[0], "; " + no if not sure else
            "; %r beside it could not be learned" % near[0]
            if near_too is False else "")

    # -- which words -------------------------------------------------------

    def _choose(self, full, scale, words, near, field, least, at=None):
        """(match, field box, note) or (None, None, why not). `least`: the
        lowest rank of a match that is good enough."""
        found, best, every = [], -1, []
        for word in words:  # the first alternative that fits best
            fits = [m for m in qh_text.find_words(self.pieces, word)
                    if m.rank >= least]
            every.append([m for m in fits if m.rank >= 2])
            if fits and fits[0].rank > best:
                found, best = fits, fits[0].rank
        if not found:
            return None, None, None
        found = _apart([m for m in found if m.rank == best])
        if near:
            anchors = [a for w in near
                       for a in qh_text.find_words(self.pieces, w)]
            # "Product C", not also what could be a misread "Product C"
            anchors = [a for a in anchors
                       if a.rank == max(b.rank for b in anchors)]
            if not anchors:
                return None, None, "%r is there, but not %r" % (
                    words[0], near[0])
            # one on the line of the name with something beside it is meant
            # sooner than one that stands alone somewhere else; when several
            # alternatives are on that line, the first that fits best
            here = [qh_rows.beside(fits, anchors, self.pieces)
                    for fits in every]
            found = _apart(max(here, key=lambda some: some[0].rank
                               if some else -1)) or found
            some, whose = qh_rows.own(found, anchors, self.pieces)
            if whose:
                x, y = _middle(some[0].box, scale)
                return None, None, "there is no %r next to %r: the closest "\
                    "one, at %d,%d, %s. If it is the right one: "\
                    "points=[[%d,%d]]" % (
                        words[0], near[0], x, y,
                        "seems to belong to something else"
                        if whose == some[0].piece else
                        "belongs to %r" % whose[:40], x, y)
            if len(some) > 1:
                return None, None, "%r is there next to %d of them: %s. "\
                    "Give near= words that only one has, or use points" % (
                        near[0], len(some), ", ".join("%d,%d" % _middle(
                            m.box, scale) for m in some[:6]))
            found = some or found
        boxes = {}
        if field:
            for m in found:
                boxes[m] = qh_text.field_of(full, m.box, scale, self.pieces)
            with_field = [m for m in found if boxes[m]]
            if not with_field:
                return None, None, ("%r is there, but no field next to it was "
                                    "recognised" % words[0])
            found = with_field
        note = None
        if len(found) > 1:
            total = len(found)
            for better in ([m for m in found if at and
                            abs(_middle(m.box, scale)[0] - at[0]) < 40 and
                            abs(_middle(m.box, scale)[1] - at[1]) < 12],
                           self._new_ones(full, found, scale),
                           [m for m in found if not field and
                            qh_text.in_button(full, m.box, scale)]):
                if len(better) == 1:
                    found = better
                    break
            if len(found) > 1:
                return None, None, "%r is there %d times: %s. Say which with "\
                    "near=(words next to it), or use points" % (
                        words[0], total, ", ".join(
                            self._beside(m) for m in found[:6]))
            note = "%r was there %d times; took the one %s" % (
                words[0], total, self._beside(found[0]))
        m = found[0]
        if m.rank < 3 and note is None:
            note = "%r matched %r" % (words[0], m.piece[:60])
        return m, boxes.get(m), note

    def _beside(self, m):
        """Where a match is, in words that near= can use: the closest label
        on its line, else above it, that is there only once. (Not its place:
        points are in pixels of the picture the AI has, not of the screen.)"""
        x, y, w, h = m.box
        texts = collections.Counter(qh_text.plain(p.text) for p in self.pieces)

        def far(p):
            gap = max(0, x - p.x - p.w, p.x - x - w)
            level = min(y + h, p.y + p.h) - max(y, p.y) > 0.4 * min(h, p.h)
            return gap if level else 1000 * h + gap + 3 * (y - p.y)
        near = [p for p in self.pieces if p.y < y + h and p.conf > 60 and
                p.text != m.piece and len(qh_text.plain(p.text)) > 1 and
                texts[qh_text.plain(p.text)] == 1]
        return "beside %r" % qh_text.label_of(min(near, key=far))[:40] \
            if near else "%r" % m.piece[:40]

    def _new_ones(self, full, found, scale):
        """Those that were not there before the last action."""
        if self.before is None or self.before.shape != full.shape:
            return []
        new, blank = [], self._blanked(full, scale)
        for m in found:
            if _middle_in(blank, m.box):
                continue
            x, y, w, h = (int(v) for v in m.box)
            a = full[y:y + h, x:x + w]
            b = self.before[y:y + h, x:x + w]
            if (a != b).any(axis=2).mean() > 0.1:
                new.append(m)
        return new

    def _since_action(self, full, scale, places):
        """(squares, share of the window) that changed since the last action,
        without the button that was clicked: it looks pressed or lit now, and
        that alone is not what the click was for. (None, 1) when there is
        nothing to compare."""
        cells = self._calm(self.before, full)
        if cells is None:
            return None, 1.0
        cells &= ~self._blanked(full, scale)
        if self.at is not None:
            import numpy as np
            x, y, w, h = self.last[1] if self.last else (
                self.at[0] - 50, self.at[1] - 10, 100, 20)
            x0, y0 = int((x - 8) * scale) // CELL, int((y - 8) * scale) // CELL
            x1 = int((x + w + 8) * scale) // CELL + 1
            y1 = int((y + h + 8) * scale) // CELL + 1
            seeds = np.zeros_like(cells)
            seeds[max(0, y0):y1, max(0, x0):x1] = True
            button = grown_from(cells, seeds)
            rows = np.flatnonzero(button.any(axis=1))
            if len(rows) and (rows[-1] - rows[0]) * CELL <= \
                    max(64, 4 * h) * scale:  # else a page changed around it
                cells = cells & ~button
        return _share(cells, places)

    def _again(self, full, match, scale, places):
        """The same words as those clicked last: True when they may be
        clicked now, or why not. "Next" on the page that is about to go is
        not the "Next" of the next page. Only what a page says tells them
        apart: a spinner or "Please wait" may come up on the old one, and
        push the button away."""
        x, y = self.last[1][:2]

        def there(left, top):
            return abs(left / scale - x) <= 12 and abs(top / scale - y) <= 12
        if not there(*match.box[:2]) and any(
                qh_text.plain(p.text) == self.last[0] and there(p.x, p.y)
                for p in self.pieces):
            return True  # another button: the one clicked is still there
        name = "%r" % match.piece[:40]
        box = [int(v) for v in match.box]
        if _contrast(full, box) < 0.65 * _contrast(self.before, box):
            return name + " is greyed out"
        now = {qh_text.plain(p.text) for p in self.pieces}
        blank = self._blanked(full, scale)
        old = [p for p in self.old  # letters "read" in a video come and go
               if not self._in_restless(full, (p.x, p.y, p.w, p.h)) and
               not _middle_in(blank, (p.x, p.y, p.w, p.h))]
        if any(qh_text.plain(p.text) not in now for p in old):
            return True
        count, share = self._since_action(full, scale, places)
        if share >= BIG and (old or not self.old) and not any(
                (full[p.y:p.y + p.h, p.x:p.x + p.w] !=
                 self.before[p.y:p.y + p.h, p.x:p.x + p.w]).any()
                for p in old):
            return True  # a picture changed; the page was not just dimmed
        return ("nothing" if count <= CARET else "too little") + \
            " changed after the click on %s, so it was not clicked again " \
            "(count=2 clicks twice)" % name

    def _too_early(self, full, match, scale, places):
        """True when the last action may still change the window and these
        words were already there before it: they may be about to go."""
        if self.before is None or self.quick or \
                self.clock() - self.acted >= REACT_S or \
                self._new_ones(full, [match], scale) or \
                self._toggled(full, scale):
            return False
        return self._since_action(full, scale, places)[1] < BIG

    def _toggled(self, full, scale):
        """Did the last click only tick a box or pick a radio button? Those
        are beside their words."""
        if not self.last or self.before.shape != full.shape:
            return False
        x, y, w, h = (int(v * scale) for v in self.last[1])
        a, b = (p[max(0, y - 4):y + h + 4, max(0, x - int(34 * scale)):
                  max(1, x - int(4 * scale))] for p in (full, self.before))
        c, d = (p[y:y + h, x:x + w] for p in (full, self.before))
        beside = (abs(a.astype(int) - b) > 24).any(axis=2).mean()
        words = (abs(c.astype(int) - d) > 24).any(axis=2).mean()
        return beside > 0.03 and words < 0.12

    # -- waiting -----------------------------------------------------------

    def find(self, words, near=None, field=False, wait_s=None,
             optional=False, seen_only=False, at=None):
        """The Target for `words` (a list of alternatives), once it is there
        and stands still. None when stopped, or when an optional one is not
        there; NotThere with a reason for the AI otherwise.

        To click, the words must be the whole label: "Save" is not "Don't
        save", and "Cancel" not "Cancel subscription". The start of a label
        is enough for a field ("E-mail" for "E-mail address"), and any part
        of a line when it only has to be seen. `at`: where it was last time,
        when it is there more than once."""
        if not field and self.ready and at is None and not seen_only:
            target = self._ready(words, near, False)
            if target:
                return target
        if field:
            ready = dict(self.ready)
            target = self._ready(words, near) if ready else None
            if not target and self.entered and self.unhide and self.unhide():
                self.ready = ready  # it may only have been covered
                target = self._ready(words, near)
            if target:
                return target
        # still: since when nothing changed but what never rests; quiet: since
        # when nothing did; stood: since when the words are where they are
        start = self.still = quiet = stood = self.clock()
        limit = WAIT_S if wait_s is None else wait_s
        patience = STILL_S if wait_s is None else wait_s
        if optional:
            patience = min(patience, SKIP_AFTER_S)
        seen, why, last, moving = None, None, None, qh_still.Moving()
        self.stood, self.moves = None, False
        while not self.stopped():
            m, why, soon, now = None, None, False, self.clock()
            try:
                # first where the window is: it may take pictures until a new
                # one has come up, and one from before that is worth nothing
                rect = self.area()
                full, scale = self._look(rect)
                now = self.clock()
                if seen is not None:
                    self.restless.see(
                        self._changed(seen[0], full), seen[2], now)
                self.newest, self.looked = full, now
                places = self._places(full, scale, rect)
            except NotHere as e:
                seen, why, self.pieces, self.read_from = None, str(e), [], None
            else:
                if seen is None:
                    # only a small thing changed since the last action: the
                    # rest of the window stands still
                    cells = self._calm(self.before, full)
                    if cells is not None and _share(cells, places)[1] < BIG:
                        self.still = now - STAND_S
                        if _share(self._changed(self.before, full),
                                  places)[1] < BIG:
                            quiet = self.still
                else:  # more changed than a blinking cursor?
                    if seen[1] != places or _share(
                            self._calm(seen[0], full), places)[0] > CARET:
                        self.still = now
                    if self.still == now or _share(
                            self._changed(seen[0], full), places)[0] > CARET:
                        quiet = now
                seen = (full, places, now)
                if self._known_view(full, places):
                    self.still = min(self.still, now - STAND_S)
                    quiet = min(quiet, self.still)
                self._read(full, scale, places)
                if self.stopped():
                    break
                late = now - self.still >= LINE_AFTER_S
                m, box, why = self._choose(
                    full, scale, words, near, field, 2 if not late else
                    0 if seen_only else 1 if field else 2, at)
                if m is None and now - self.still >= CLOSER_AFTER_S:
                    more = self._closer(full, scale, places, words, near)
                    if more:
                        self.pieces, more = more, self.pieces
                        m, box, why = self._choose(
                            full, scale, words, near, field, 2, at)
                        self.pieces = more
                moving.add(now, full, places)
                shaky = now - self.still < STAND_S
                if (shaky or m is None and now - quiet < STAND_S) and \
                        moving.due(now):
                    # something always moves here: go by what does not
                    target, instead = self._at_rest(
                        moving, full, scale, words, near, field, at)
                    if target:
                        return target
                    m, why = None, instead if shaky else why or instead
            if m is None and self.entered and self.unhide and \
                    self.unhide(words):
                continue
            if m is None or last is None or last[0] != m.piece or any(
                    abs(a - b) > 3 for a, b in zip(last[1], m.box)):
                stood = now
            last = m and (m.piece, m.box)
            if m is not None:
                again = True
                if self.last and self.last[0] == qh_text.plain(m.piece):
                    again = self._again(full, m, scale, places)
                if again is not True:
                    why = again
                elif (now - self.still < STAND_S or
                      now - quiet < STAND_S and now - stood < STOOD_S) and not (
                        # typing moves nothing: it is where it was before
                        self.quick and self.before is not None and
                        self.before.shape == full.shape and
                        not self._new_ones(full, [m], scale)) or \
                        self._too_early(full, m, scale, places):
                    soon = True
                elif self._stands(full, box or m.box, scale) or \
                        now - stood >= STOOD_S and \
                        self._in_restless(full, m.box):  # words on a video
                    self._keep_view()
                    x, y, w, h = (v / scale for v in (box or m.box))
                    return Target(x + w / 2, y + h / 2, (x, y, w, h),
                                  m.piece, why)
                else:
                    soon = True
                if soon:
                    why = "%r is there, but it did not stand still" % m.piece[:60]
            now = self.clock()
            if seen and now - self.still >= QUESTION_S and \
                    self._question(seen[1][0]):
                patience = min(patience, QUESTION_S)
            # words that are missing may come when a spinner ends
            if now - start >= limit or not soon and \
                    now - (self.still if optional else quiet) >= patience:
                break
            self.nap(0.03 if soon else 0.1)
        if self.stopped() or (optional and not why):
            return None
        kind, why = NotThere if why else Missing, why or self._missing(words)
        if getattr(self.reader, "unclear", False) and not field and \
                not seen_only and "points=" not in why:
            why += ". The letters here are hard to read: if you see it, add "\
                "points=[[x, y]] to its words; that clicks there, and shows "\
                "how they look"
        raise kind(why)

    def _at_rest(self, moving, full, scale, words, near, field, at):
        """(Target or None, why there is none), going by what stands still in
        a window where something always moves."""
        self.moves = True
        picture, still = moving.picture(self.clock(), full)
        places = moving.places
        # what came up just now is blank in this picture: none of what is
        # read in it may be taken for what is on the screen
        kept = self.pieces, self.read_from, self.close, self.before
        self.read_from = self.close = None
        if self.before is not None and self.before.shape == full.shape:
            # what moves does not tell whether the last action did anything
            self.before = self.before.copy()
            self.before[~still] = picture[~still]
        try:
            self._read(picture, scale, places)
            self.pieces = qh_text.without_scraps(picture, self.pieces)
            m, box, why = self._choose(picture, scale, words, near, field, 2,
                                       at)
            if m is None and not self.stopped():
                more = self._closer(picture, scale, places, words, near)
                if more:
                    more = qh_text.without_scraps(picture, more)
                    self.pieces, more = more, self.pieces
                    m, box, why = self._choose(picture, scale, words, near,
                                               field, 2, at)
                    self.pieces = more
            if m is None:
                return None, why
            if self.last and self.last[0] == qh_text.plain(m.piece):
                again = self._again(picture, m, scale, places)
                if again is not True:
                    return None, again
            if self._too_early(picture, m, scale, places):
                moving.due_s = self.acted + REACT_S - moving.began
                return None, None
            if not self._stands(picture, box or m.box, scale, still):
                return None, None
            self.stood = self.pieces
            x, y, w, h = (v / scale for v in (box or m.box))
            return Target(x + w / 2, y + h / 2, (x, y, w, h), m.piece,
                          why), None
        finally:
            self.pieces, self.read_from, self.close, self.before = kept

    def count(self, words):
        """How often one of these labels is on the screen now."""
        self.see()
        return self.counted(words)

    def says(self, rect, words):
        """Are just these words on this piece of the screen?"""
        full, scale = self.grab(rect)
        pieces = self.reader.read(full, scale, self.stopped)
        return any(m.rank >= 2 for m in qh_text.find_words(pieces, words))

    def counted(self, words):
        """The same in what was read last."""
        return max(len(qh_text.find_words(self.pieces, w)) for w in words)

    def shot(self):
        """(picture, scale, places) of now, with its pieces read; NotHere."""
        rect = self.area()
        full, scale = self._look(rect)
        self.newest, self.looked = full, self.clock()
        places = self._places(full, scale, rect)
        self._read(full, scale, places)
        return full, scale, places

    def see(self):
        """Read the window in front as it is now; its pieces."""
        rect = self.area()  # first: it says which windows to leave out
        full, scale = self.grab(None)
        self._read(full, scale, self._places(full, scale, rect))
        return self.pieces

    def prepare(self, fields, button=None):
        """Find the coming fields of this form in the picture that has just
        been read: [(words, near)], and the button that is clicked after
        them. Typing moves nothing, so each needs only a look at its own
        place later. Stops at the first that is not certain: that one is
        looked for when its turn comes."""
        self.ready = {}
        if not self.read_from:
            return
        (full, places), scale = self.read_from, self.whole[1]
        for i, (words, near) in enumerate(fields + [button] * bool(button)):
            field = i < len(fields)
            m, box, note = self._choose(full, scale, words, near, field, 2)
            if m is None or note or field and not box:
                break
            box = box or m.box
            x0, y0 = min(m.box[0], box[0]), min(m.box[1], box[1])
            x1 = max(m.box[0] + m.box[2], box[0] + box[2])
            y1 = max(m.box[1] + m.box[3], box[1] + box[3])
            self.ready[_key(words, near) + (field,)] = (
                Target((box[0] + box[2] / 2) / scale,
                       (box[1] + box[3] / 2) / scale,
                       tuple(v / scale for v in box), m.piece, None),
                full, (x0, y0, x1 - x0, y1 - y0), places[0], scale)

    def _ready(self, words, near, field=True):
        """The prepared Target, if the label and its field still look as they
        did, in the same window; else None, and nothing prepared counts."""
        got = self.ready.pop(_key(words, near) + (field,), None)
        if got:
            target, full, box, place, scale = got
            try:
                rect = self.area()
            except NotHere:
                rect = None
            if rect and (int(rect[0] * scale), int(rect[1] * scale)) == \
                    place[:2]:
                if field and self._stands(full, box, scale):
                    return target
                if not field:  # what the click does is compared with all
                    now, _ = self._look(rect)
                    self.newest, self.looked = now, self.clock()
                    x, y, w, h = box
                    a, b = (p[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2]
                            for p in (full, now))
                    if a.shape == b.shape and (abs(
                            a.astype(int) - b) > 40).any(axis=2).mean() < .02:
                        self.just = now
                        return target
        self.ready = {}
        return None

    def _stands(self, full, box, scale, still=None):
        """True when the words are at the same place in a new picture. still:
        the pixels that count, when something moves behind them."""
        x, y, w, h = box
        rect = [max(0, int(x / scale) - 2), max(0, int(y / scale) - 2),
                int(w / scale) + 4, int(h / scale) + 4]
        again, _ = self.grab(rect)
        x0, y0 = int(round(rect[0] * scale)), int(round(rect[1] * scale))
        a = full[y0:y0 + again.shape[0], x0:x0 + again.shape[1]]
        if a.shape != again.shape:
            again = again[:a.shape[0], :a.shape[1]]
        off = (abs(a.astype(int) - again) > 40).any(axis=2)
        if still is not None:
            off = off[still[y0:y0 + off.shape[0], x0:x0 + off.shape[1]]]
        return bool(off.size) and off.mean() < 0.02

    def _missing(self, words):
        similar = []
        for word in words:
            want = qh_text.plain(word)
            for p in self.pieces:
                got = qh_text.plain(p.text)
                if qh_text.label_of(p) not in similar and got and len(got) < 60 and (
                        want in got or want[:4] == got[:4] or
                        qh_text.misread(want, got, 2) <= 2):
                    similar.append(qh_text.label_of(p))
        text = "%s is not on the screen" % " or ".join(
            "%r" % w for w in words)
        if not similar:
            text += " (if it is further down, scroll first)"
        else:
            text += " as a whole label; similar: " + ", ".join(
                "%r" % t[:60] for t in similar[:5])
        seen = list_of(self.pieces)
        return text + (". In view: " + seen if seen else "")


def _key(words, near):
    return tuple(words), tuple(near or ())


def _share(cells, places):
    """(how many of the squares inside the places are set, their share)."""
    total = size = 0
    for x0, y0, x1, y1 in places:
        part = cells[y0 // CELL:max(y0 // CELL + 1, y1 // CELL),
                     x0 // CELL:max(x0 // CELL + 1, x1 // CELL)]
        total, size = total + int(part.sum()), size + part.size
    return total, total / float(max(1, size))


def _contrast(picture, box):
    """How far the ink inside a box stands out, in levels."""
    import numpy as np
    x, y, w, h = box
    part = picture[max(0, y):y + h, max(0, x):x + w]
    if not part.size:
        return 0.0
    light = part.mean(axis=2)
    return float(np.percentile(light, 98) - np.percentile(light, 2))


def _middle(box, scale):
    return (int((box[0] + box[2] / 2) / scale),
            int((box[1] + box[3] / 2) / scale))


def _apart(matches):
    """Without those that lie on top of another one."""
    out = []
    for m in matches:
        x, y = m.box[0] + m.box[2] / 2, m.box[1] + m.box[3] / 2
        if not any(o.box[0] - 2 <= x <= o.box[0] + o.box[2] + 2 and
                   o.box[1] - 2 <= y <= o.box[1] + o.box[3] + 2 for o in out):
            out.append(m)
    return out


def _changed_box(cells, place):
    """Rectangle of whole squares around what changed inside `place`; None
    when nothing did."""
    import numpy as np
    x0, y0, x1, y1 = place
    c, r = x0 // CELL, y0 // CELL
    part = cells[r:-(-y1 // CELL), c:-(-x1 // CELL)]
    ys, xs = np.flatnonzero(part.any(axis=1)), np.flatnonzero(part.any(axis=0))
    if not len(ys):
        return None
    return (max(x0, (c + int(xs[0])) * CELL), max(y0, (r + int(ys[0])) * CELL),
            min(x1, (c + int(xs[-1]) + 1) * CELL),
            min(y1, (r + int(ys[-1]) + 1) * CELL))


def _inside(piece, box):
    """Do the piece and the box touch?"""
    return piece.x < box[2] and piece.x + piece.w > box[0] and \
        piece.y < box[3] and piece.y + piece.h > box[1]


def _with_whole(box, pieces, place):
    """The box with a margin, grown until it cuts no piece of text in two.
    The margin counts: a letter at the very edge of a picture is not read,
    and "travel" became "trave"."""
    def wide(x0, y0, x1, y1):
        return (max(place[0], x0 - 10), max(place[1], y0 - 6),
                min(place[2], x1 + 10), min(place[3], y1 + 6))
    out, left = wide(*box), list(pieces)
    while True:
        cut = [p for p in left if _inside(p, out)]
        if not cut:
            return out
        left = [p for p in left if p not in cut]
        for p in cut:
            around = wide(p.x, p.y, p.x + p.w, p.y + p.h)
            out = (min(out[0], around[0]), min(out[1], around[1]),
                   max(out[2], around[2]), max(out[3], around[3]))


# -- where a window is ------------------------------------------------------

SIDE_STEP = 4      # levels between the two pixels at a window's side
SIDE_SURE = 0.45   # share of each side that must be seen...
SIDE_SMALL = 0.85  # ...of a small window: text and icons look like its sides


def window_places(picture, w, h, loose=0):
    """[(score, x, y)]: where a w x h window's four straight sides are in a
    picture of the screen (picture pixels), best first, each place once.
    `loose`: the size may be this many pixels off (fractional scales)."""
    import numpy as np
    H, W = picture.shape[:2]
    w, h = int(round(w)), int(round(h))
    if w > W or h > H or w < 40 or h < 40:
        return []
    every = 4  # along a side every 4th pixel is enough

    def steps(a, b):
        return (np.maximum(a, b) - np.minimum(a, b)).max(axis=-1) >= SIDE_STEP

    def shares(edge, length):
        """[first pixel // 4, across]: how much of a side that starts there
        is an edge. The picture's own border counts as one: a window can end
        there unseen."""
        n = max(1, (length - 2 * cut) // every)
        total = np.zeros((edge.shape[0] + 1, edge.shape[1] + 2), np.float32)
        total[1:, 1:-1] = edge
        total[1:, 0] = total[1:, -1] = 1
        np.cumsum(total, axis=0, out=total)
        return (total[n:] - total[:-n]) / n

    def both(share, size):
        """The same for the two sides that are `size` apart."""
        first, second = share[:, :share.shape[1] - size], share[:, size:]
        for off in range(1, loose + 1):
            wide = np.pad(share, ((0, 0), (off, off)))
            second = np.maximum(second, np.maximum(
                wide[:, size:size + second.shape[1]],
                wide[:, size + 2 * off:size + 2 * off + second.shape[1]]))
        return np.minimum(first, second)

    cut = min(24, w // 5, h // 5)  # corners may be round
    rows, cols = picture[::every], picture[:, ::every].swapaxes(0, 1)
    sides = both(shares(steps(rows[:, 1:], rows[:, :-1]), h), w)  # [r, x]
    ends = both(shares(steps(cols[:, 1:], cols[:, :-1]), w), h)   # [c, y]
    low = 0.6 * SIDE_SURE
    xs = np.flatnonzero(sides.max(axis=0) >= low)
    ys = np.flatnonzero(ends.max(axis=0) >= low)
    if not len(xs) or not len(ys):
        return []
    ri = np.minimum((ys + cut + every - 1) // every, sides.shape[0] - 1)
    ci = np.minimum((xs + cut + every - 1) // every, ends.shape[0] - 1)
    score = np.minimum(sides[ri][:, xs], ends[ci][:, ys].T)  # [y, x]

    def goes_on(x, y):
        """Do both sides run on past a corner? Then the "end" there is a line
        inside the window: the edge of a field in a dialog."""
        def edge(line, at, lo, hi):
            lo, hi = max(0, lo), min(line.shape[0], hi)
            if hi - lo < 8 or not 0 < at < line.shape[1]:
                return False
            return steps(line[lo:hi, at], line[lo:hi, at - 1]).mean() > 0.8
        turned = picture.swapaxes(0, 1)
        return any(edge(line, a, lo, lo + 12) and edge(line, a + size, lo,
                                                       lo + 12)
                   for line, a, size, b, long in (
                       (picture, x, w, y, h), (turned, y, h, x, w))
                   for lo in (b - 14, b + long + 2))
    found = []
    while len(found) < 8:
        b, a = np.unravel_index(int(score.argmax()), score.shape)
        s, x, y = float(score[b, a]), int(xs[a]), int(ys[b])
        if s < low:
            break
        if not goes_on(x, y):
            found.append((round(s, 3), x, y))
        score[np.ix_(abs(ys - y) <= 3, abs(xs - x) <= 3)] = 0
    return found


def sides_at(picture, places, w, h):
    """True when a w x h window's four sides are still at each of the places
    where window_places() found them: a look at a few lines instead of the
    whole picture."""
    H, W = picture.shape[:2]
    w, h = int(round(w)), int(round(h))
    cut = min(24, w // 5, h // 5)
    sure = SIDE_SURE if min(w, h) >= 400 else SIDE_SMALL

    def seen(lines, at, lo, hi):
        if at <= 0 or at >= lines.shape[1]:
            return at in (0, lines.shape[1])  # it ends with the picture
        a = lines[max(0, lo):hi:4, at].astype(int)
        b = lines[max(0, lo):hi:4, at - 1]
        return len(a) and (abs(a - b).max(axis=-1) >=
                           SIDE_STEP).mean() >= sure
    turned = picture.swapaxes(0, 1)
    return bool(places) and all(
        x >= 0 and y >= 0 and x + w <= W and y + h <= H and
        all(seen(picture, v, y + cut, y + h - cut) for v in (x, x + w)) and
        all(seen(turned, v, x + cut, x + w - cut) for v in (y, y + h))
        for x, y in places)


def window_place(picture, w, h, loose=0, order=(0, 1), known=None):
    """(x, y) of the window in front, or None when that is not clear. order =
    (n, of): it is the n-th, from the left, of so many windows of this size;
    the others may be out of view, the one in front is not. `known`: a list
    that gets the places this was told from, for sides_at()."""
    found = window_places(picture, w, h, loose)
    if not found or found[0][0] < (SIDE_SURE if min(w, h) >= 400
                                   else SIDE_SMALL):
        return None
    best, (n, of) = found[0][0], order
    good = [f[1:] for f in found
            if f[0] >= (0.88 if best >= 0.9 else 0.7) * best]
    if known is not None:
        known[:] = good
    if len(good) == of:
        return sorted(good)[n]
    if len(good) > 1:
        return None
    x, y = good[0]
    height, width = picture.shape[:2]
    # could this be another one, with ours in view beside it but not seen?
    if n and (x + 2 * w <= width or y + 2 * h <= height) or \
            n < of - 1 and (x >= w or y >= h):
        return None
    return x, y


def sides_stand(a, b, place, w, h):
    """True when a window's sides look the same in two pictures: it does not
    slide."""
    x, y, w, h = place[0], place[1], int(round(w)), int(round(h))
    if a.shape != b.shape:
        return False
    for x0, y0, x1, y1 in ((x - 3, y, x + 3, y + h),
                           (x + w - 3, y, x + w + 3, y + h),
                           (x, y - 3, x + w, y + 3),
                           (x, y + h - 3, x + w, y + h + 3)):
        x0, y0 = max(0, x0), max(0, y0)
        p, q = a[y0:y1, x0:x1].astype(int), b[y0:y1, x0:x1]
        if p.size and (abs(p - q) > 24).any(axis=2).mean() > 0.1:
            return False
    return True
