"""Which controls a window shows, told from its picture: fields, drop-down
lists, boxes to tick, choices, switches, counters and buttons, each with its
label. For qh_fill, which works them, and qh_pages, which remembers them.

It takes the picture and the pieces of text on it (qh_text.Reader), and only
looks at shapes: where a frame is, what stands beside or above it, whether a
small square or circle before the words has something in it. Nothing here acts,
and nothing about any program is in here.
"""

import re
from collections import namedtuple

import qh_text

SEEN = 7             # levels: how pale the edge of a box to tick may be
MARK = (9, 30)       # px at scale 1: sides of such a box or circle
TALL_FIELD = 260     # px at scale 1: the highest box for several lines
NUMBER = re.compile(r"[-+]?\d[\d .,]*\s*(\D{0,4})")

Control = namedtuple("Control", "kind label box words group on holds parts",
                     defaults=(None, "", None, "", ()))
# kind:  "text", "number", "list", "tick", "choice", "switch", "counter",
#        "button", "row" (the chosen one of a list or of a column of tabs)
# box:   (x, y, w, h) to click; words: the box of its label, or None
# group: the words it stands under or behind ("Seat" for "Window seat")
# on:    True, False, or None when that cannot be told
# holds: the text in it; parts: the - and + of a counter
SHAPED = {"A": "4", "O": "0", "o": "0", "S": "5", "s": "5", "B": "8", "l": "1",
          "I": "1", "|": "1", "i": "1", "Z": "2", "z": "2", "g": "9", "q": "9",
          "b": "6", "G": "6", "T": "7"}  # digits that were read as letters
DOTS = "(dots)"      # what a field holds that hides its text, as of a password


def _dots(rgb, box, np):
    """Is there a row of equal filled dots in this box? They may touch, and
    the first one may be cut off."""
    x, y, w, h = [int(v) for v in box]
    part = rgb[max(0, y + 3):y + h - 3, max(0, x + 3):x + w - 3].astype(
        np.int16)
    if not part.size:
        return False
    ink = np.abs(part - np.median(part.reshape(-1, 3), axis=0)).max(
        axis=2) > 40
    tall = ink.sum(axis=0)
    if tall.max() < 3:
        return False
    ends = np.flatnonzero(np.diff(np.concatenate(
        ([0], (tall >= 0.5 * tall.max()).astype(np.int8), [0])))).reshape(
            -1, 2)
    wide = ends[:, 1] - ends[:, 0]
    while len(ends) > 3 and wide[-1] < 0.7 * wide[-2]:  # the caret
        ends, wide = ends[:-1], wide[:-1]
    if len(ends) > 3 and wide[0] < wide[1]:
        ends, wide = ends[1:], wide[1:]
    if len(ends) < 3 or wide.min() < 3:
        return False
    rows = np.flatnonzero(ink[:, ends[0][0]:ends[-1][1]].any(axis=1))
    high, step = rows[-1] - rows[0] + 1, np.diff(ends[:, 0])
    full = np.mean([ink[rows[0]:rows[-1] + 1, a:b].mean() for a, b in ends])
    return bool(wide.max() - wide.min() <= 2 and step.max() - step.min() <= 2
                and high <= 1.4 * wide.mean() + 1 and full > 0.72)


def without_caret(part, scale=1.0):
    """The picture of a field without the caret behind its last letter, which
    is read as one more; None when none stands there. It is the last thing in
    the row, thin, and higher than any letter."""
    import numpy as np
    part = part[2:-2, 2:-2]
    if not part.size:
        return None
    back = _back(part, np)
    ink = _off(part, back, np) > 40
    runs = np.zeros(ink.shape[1], int)  # the longest line down each column
    run = runs.copy()
    for row in ink:
        run = (run + 1) * row
        runs = np.maximum(runs, run)
    some = np.flatnonzero(runs)
    if not some.size:
        return None
    first = last = some[-1]
    while first > 0 and last - first < 3 * scale and \
            runs[first - 1] >= 0.9 * runs[last]:
        first -= 1
    if last - first >= 3 * scale or not runs[:first].any() or \
            runs[last] < 1.25 * runs[:first].max():
        return None
    part = part.copy()
    part[:, first:last + 1] = back
    return part


def sort(kind):
    """The kind of a control as far as every look at it says the same: the
    arrow of a list is not always seen."""
    return {"choice": "", "tick": "tick", "switch": "tick"}.get(kind, "field")


class Page:
    """controls in reading order; texts: the pieces that belong to none;
    rows: those of lists with a chosen row, such as tabs at the side."""

    def __init__(self, controls=(), texts=(), rows=()):
        self.controls, self.texts = list(controls), list(texts)
        self.rows = list(rows)

    def of(self, *kinds):
        return [c for c in self.controls if c.kind in kinds]


def _cleaned(pieces):
    """The pieces without the edges, corners, ticks and arrows that were read
    as a letter or two: [(piece, x and right end before that)]"""
    if not pieces:
        return []
    tall = sorted(p.h for p in pieces)[len(pieces) // 2]
    out = []
    for p in pieces:
        words = list(p.words)
        if len(p.text.strip()) <= 2 and (p.h > 1.7 * tall and p.w < p.h or
                                         p.h < 0.62 * tall):
            continue
        long = [w for w in words if len(w[0]) >= 3]
        letter = sum(w[2] for w in long) / float(
            sum(len(w[0]) for w in long)) if long else 0

        def is_mark(n):
            text, _, wide = words[n]
            known = qh_text.plain(text)
            return len(words) > 1 and len(known) <= 2 and (
                not known and text != "*" or p.confs and p.confs[n] < 50 and
                len(text) <= 2 and wide > 0.6 * p.h or
                letter and wide > 1.9 * letter * max(1, len(known)) + 2)
        confs = list(p.confs)
        whole = p.x, p.x + p.w
        first = last = 0
        while len(words) > 1 and is_mark(0):
            del words[0], confs[:1]
            p, first = p._replace(confs=tuple(confs)), 1
        while len(words) > 1 and is_mark(-1):
            del words[-1], confs[-1:]
            p, last = p._replace(confs=tuple(confs)), 1
        if first or last:
            x = words[0][1] if first else p.x
            right = words[-1][1] + words[-1][2] if last else p.x + p.w
            p = p._replace(text=" ".join(w[0] for w in words), x=x,
                           w=right - x, words=tuple(words),
                           conf=sum(confs) / len(confs) if confs else p.conf,
                           icon=p.icon and not first)
        out.append((p, whole))
    return out


def _parted(p, boxes, scale):
    """A text that was read across the side of a field is two: the label and
    what the field holds."""
    for x in [x for b in boxes if b[1] <= p.y + p.h / 2.0 <= b[3]
              for x in (b[0], b[2])] if len(p.words) > 1 else ():
        some = [(w, p.confs[i] if i < len(p.confs) else p.conf,
                 w[1] + w[2] / 2.0 > x) for i, w in enumerate(p.words)
                if qh_text.plain(w[0]) or  # not the side itself, read as "|"
                abs(w[1] + w[2] / 2.0 - x) > 8 * scale]
        if len({right for _, _, right in some}) < 2 or any(
                w[1] + 3 * scale < x < w[1] + w[2] - 3 * scale
                for w, _, _ in some):
            continue
        out = []
        for side in (False, True):
            words = [w for w, _, right in some if right is side]
            confs = [c for _, c, right in some if right is side]
            end = words[-1][1] + words[-1][2]
            out += _parted(p._replace(
                text=" ".join(w[0] for w in words), x=words[0][1],
                w=end - words[0][1], words=tuple(words), confs=tuple(confs),
                conf=sum(confs) / len(confs),
                icon=p.icon and words[0] == p.words[0]), boxes, scale)
        return out
    return [p]


def _at_marks(rgb, p, scale, np):
    """Boxes to tick in one row, whose words were read as one line: a text for
    each. The box itself may have been read as a letter or a sign, which also
    makes the line higher than its letters, or as the first letter of the word
    behind it."""
    words, middle, marks, tall = p.words, p.y + p.h / 2.0, [], []
    if len(words) < 2:
        return [p]

    def letters(but):
        """How high the letters of this line are, without that word."""
        if not tall:
            rest = [w for n, w in enumerate(words) if n != but]
            high = max([b[3] for w in rest for b in _blobs(
                rgb, w[1], w[1] + w[2], middle, scale, np, 9)[0]] or [99])
            tall.append(high if any(c.isupper() or c.isdigit() or c in
                                    "bdfhklt" for w in rest for c in w[0])
                        else 1.4 * high)  # "a", "on": only small letters
        return tall[0]

    for n in range(len(words) - 1, 0, -1):
        for last, room in ((n - 1, 1.4), (n - 2, 2.2)):
            left = words[last][1] + words[last][2] if last >= 0 else 0
            gap = words[n][1] - left
            if last < 0 or gap < MARK[0] * scale or \
                    last < n - 1 and len(words[n - 1][0]) > 2:
                continue
            mark = _mark(rgb, words[n][1], middle, scale, np)
            if mark and mark[0][0] >= left and (
                    last == n - 1 or mark[0][2] >= 0.7 * words[n - 1][2]) \
                    and (gap >= room * max(12 * scale, p.h) or
                         last < n - 1 and not qh_text.plain(words[n - 1][0])
                         or mark[0][3] >= 1.2 * letters(n - 1)):
                marks.append(mark)
                break
    first = _mark(rgb, words[0][1], middle, scale, np)
    known = marks[-1] if marks else first
    if known:  # the others in this row look like it
        end = words[-1][1] + words[-1][2]
        marks += [(b, known[1]) for b in _like(
            rgb, known, words[0][1], end, scale, np) if not any(
                abs(b[0] - m[0][0]) <= 4 * scale for m in marks)]
    if not marks:
        return [p]
    out, rest = [], [(w, p.confs[n] if n < len(p.confs) else p.conf)
                     for n, w in enumerate(words)]
    for (x, _, w, _), _ in sorted(marks, reverse=True):
        after = []
        for (text, at, wide), conf in rest:
            if at + wide / 2.0 <= x or at + wide <= x + w + 2 * scale:
                continue
            if at < x + w - 2 * scale:  # the box is its first letter
                text, wide, at = text[1:], at + wide - x - w - 1, x + w + 1
            if text:
                after.append(((text, at, wide), conf))
        rest = [r for r in rest if r[0][1] + r[0][2] / 2.0 <= x]
        out.append(after)
    return [p._replace(
        text=" ".join(w[0] for w, _ in some), x=some[0][0][1],
        w=some[-1][0][1] + some[-1][0][2] - some[0][0][1],
        words=tuple(w for w, _ in some), confs=tuple(c for _, c in some),
        icon=p.icon and some[0][0] == words[0])
        for some in [rest] + out[::-1] if some]


def _like(rgb, mark, x0, x1, scale, np):
    """[box] of what looks like this mark between x0 and x1: as large, of the
    same shape and in the same row."""
    (_, y, w, h), shape = mark
    out = []
    for near in (9, 13):
        for b in _blobs(rgb, x0, x1, y + h / 2.0, scale, np, near)[0]:
            if abs(b[2] - w) <= 0.2 * w and abs(b[3] - h) <= 0.2 * h and \
                    abs(b[1] + b[3] / 2.0 - y - h / 2.0) <= 2 * scale and \
                    not any(abs(b[0] - o[0]) <= 4 * scale for o in out) and \
                    _closed(rgb, b, np) == shape:
                out.append(b)
    return out


def _back(part, np):
    """The most common colour of a small picture."""
    q = part >> 3
    key = (q[..., 0].astype(np.int32) << 10) | (
        q[..., 1].astype(np.int32) << 5) | q[..., 2]
    values, counts = np.unique(key, return_counts=True)
    return part[key == values[counts.argmax()]].mean(axis=0)


def _off(part, back, np):
    """How far each pixel is from that colour, in levels."""
    return np.abs(part.astype(np.int16) - back).max(axis=2)


def _runs(flags, np):
    """[(first, last + 1)] of the stretches of True."""
    turn = np.flatnonzero(np.diff(np.concatenate(
        ([0], flags.astype(np.int8), [0]))))
    return list(zip(turn[::2].tolist(), turn[1::2].tolist()))


def _blobs(rgb, x0, x1, middle, scale, np, near=13):
    """What stands between x0 and x1 around the height `middle`, from the
    left: ([(x, y, w, h)], the picture part, its x, its y)."""
    half = int(17 * scale)
    top, x0 = max(0, int(middle) - half), max(0, int(x0))
    part = rgb[top:int(middle) + half, x0:max(x0, int(x1))]
    if part.shape[0] < 9 or part.shape[1] < 6:
        return [], part, x0, top
    ink = _off(part, _back(part, np), np) >= SEEN
    at, near = int(middle) - top, int(near * scale)
    out = []
    for a, b in _runs(ink[max(0, at - near):at + near].any(axis=0), np):
        for c, d in _runs(ink[:, a:b].any(axis=1), np):
            if c <= at + 3 * scale and d >= at - 3 * scale:
                out.append((x0 + a, top + c, b - a, d - c))
                break
    return out, part, x0, top


def _closed(rgb, box, np):
    """Does an edge run all the way around? "square", "round" or None."""
    x, y, w, h = box
    part = rgb[y:y + h, x:x + w]
    around = rgb[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2]
    if part.size == 0:
        return None
    # the colour outside: the corners just beyond the box
    corners = np.array([around[0, 0], around[0, -1], around[-1, 0],
                        around[-1, -1]], np.int16)
    off = _off(part, np.median(corners, axis=0), np)
    ink = off >= SEEN
    a, b = max(1, h // 4), max(1, w // 4)
    c, d = int(w * .22), int(h * .22)
    sides = (ink[:a, c:w - c].any(axis=0), ink[-a:, c:w - c].any(axis=0),
             ink[d:h - d, :b].any(axis=1), ink[d:h - d, -b:].any(axis=1))
    if any(s.size == 0 or s.mean() < 0.9 for s in sides):
        return None
    # a picture of a folder has a notch where a box has a straight side
    straight = all(line.mean() >= 0.8 for line in (
        ink[:2, c:w - c].any(axis=0), ink[-2:, c:w - c].any(axis=0),
        ink[d:h - d, :2].any(axis=1), ink[d:h - d, -2:].any(axis=1)))
    # along the diagonal a square begins where a circle has nothing yet
    edge = max(1.0, float(np.median(off[:, w // 2 - 1:w // 2 + 1].max(
        axis=0)))) if h > 2 else 1.0
    edge = min(edge, 4.0 * max(1.0, float(off[0, w // 2])))
    reach = []
    for p in (off, off[:, ::-1], off[::-1], off[::-1, ::-1]):
        n = min(w, h) // 2
        there = np.flatnonzero(p[np.arange(n), np.arange(n)] >= .15 * edge)
        reach.append(there[0] / float(n) if len(there) else 1.0)
    if sum(reach) / 4.0 >= 0.21:  # circles from 0.22, round corners to 0.2
        return "round"
    return "square" if straight else None


def _is_on(rgb, box, np):
    """Is something in the box or circle: a tick, a dot, a filling?"""
    x, y, w, h = box
    part = rgb[y:y + h, x:x + w].astype(np.int16)
    ys, xs = np.mgrid[0:h, 0:w]
    disc = ((ys - (h - 1) / 2.0) / (h / 2.0)) ** 2 + \
        ((xs - (w - 1) / 2.0) / (w / 2.0)) ** 2 <= 0.36
    inner = part[disc]
    if not len(inner):
        return None
    if (np.percentile(inner, 97, axis=0) -
            np.percentile(inner, 3, axis=0)).max() >= 40:
        return True
    # all of one colour: on when that is a strong one, not a grey
    mean = inner.mean(axis=0)
    return bool(mean.max() - mean.min() > 70)


def _mark(rgb, x, middle, scale, np):
    """(box, shape) of the box or circle just left of a label whose first
    letter is at x; None when there is none. An "I" may stand between: it is
    read as the edge of something."""
    for near in (9, 13):  # first without the frame that shows the focus
        blobs = _blobs(rgb, x - 46 * scale, x - 1, middle, scale, np, near)[0]
        if len(blobs) > 1 and blobs[-1][2] <= 0.4 * blobs[-1][3]:
            blobs = blobs[:-1]
        mark = blobs and x - blobs[-1][0] - blobs[-1][2] <= 26 * scale and \
            _as_mark(rgb, blobs[-1], middle, scale, np)
        if mark:
            return mark
    return None


def _as_mark(rgb, box, middle, scale, np):
    _, y, w, h = box
    if not (MARK[0] * scale <= min(w, h) and max(w, h) <= MARK[1] * scale and
            0.78 <= w / float(h) <= 1.28 and
            abs(y + h / 2.0 - middle) <= 5 * scale):
        return None
    shape = _closed(rgb, box, np)
    return shape and (box, shape)


def _switch(rgb, x0, x1, middle, scale, np):
    """(box, kind, on) of the switch, or box to tick, that stands behind a
    label, or None."""
    for box in _blobs(rgb, x0, x1, middle, scale, np)[0]:
        x, y, w, h = box
        if 13 * scale <= h <= 36 * scale and 1.45 <= w / float(h) <= 2.6 and \
                abs(y + h / 2.0 - middle) <= 6 * scale and \
                _closed(rgb, box, np):
            ends = []
            for a in (x, x + w - h):
                part = rgb[y:y + h, a:a + h].astype(np.int16)
                ys, xs = np.mgrid[0:h, 0:h]
                part = part[(ys - h / 2.0) ** 2 + (xs - h / 2.0) ** 2 <=
                            (0.48 * h) ** 2]
                ends.append((np.percentile(part, 92, axis=0) -
                             np.percentile(part, 8, axis=0)).max())
            if max(ends) < 14:
                return None  # a plain pill, not a switch
            return box, "switch", bool(ends[1] > ends[0])
        mark = _as_mark(rgb, box, middle, scale, np)
        if mark:
            return mark[0], "tick" if mark[1] == "square" else "choice", \
                _is_on(rgb, mark[0], np)
        if w > 3 and h > 3:
            return None  # something else stands there first
    return None


def _arrows(rgb, box, scale, np):
    """What is at the right end of a field and where it begins: ("list", x)
    for one arrow, ("number", x) for two above each other, None."""
    x, y, w, h = box
    pad = max(3, int(3 * scale))
    low = pad if h < 44 * scale else int(0.26 * h)  # without round corners
    for wide in (15, 21, 32):  # the arrows may stand on a ground of their own
        wide = int(min(wide * scale, w * 0.45))
        part = rgb[y + low:y + h - low, x + w - wide:x + w - pad]
        if part.shape[0] < 6 or part.shape[1] < 6:
            continue
        ink = _off(part, _back(part, np), np) >= 40
        ink[:, ink.mean(axis=0) > 0.9] = False  # the line before the arrows
        ink[ink.mean(axis=1) > 0.9] = False
        cols = _runs(ink.any(axis=0), np)
        if not cols or not 4 * scale <= cols[-1][1] - cols[-1][0] <= \
                20 * scale or cols[-1][0] == 0:
            continue
        a, b = cols[-1]
        rows = [r for r in _runs(ink[:, a:b].any(axis=1), np)
                if r[0] > 0 and r[1] < len(ink)]  # not the round corners
        at = x + w - wide + a
        if len(rows) == 2 and all(2 <= d - c <= 9 * scale for c, d in rows):
            return "number", at
        if len(rows) == 1 and 2 <= rows[0][1] - rows[0][0] <= 13 * scale:
            return "list", at
    return None


def _column(p, pieces, scale):
    """The texts that stand in line above and below this one at even
    distances, itself included: a list, or the tabs at the side."""
    same = sorted((q for q in pieces if q is p or abs(q.x - p.x) <= 6 * scale
                   and abs(q.h - p.h) <= 7 * scale), key=lambda q: q.y)
    at, step = next(i for i, q in enumerate(same) if q is p), None
    out = [p]
    for way in (1, -1):
        i = at
        while 0 <= i + way < len(same):
            far = abs(same[i + way].y + same[i + way].h / 2.0 -
                      same[i].y - same[i].h / 2.0)
            if far > 64 * scale or far < 0.8 * p.h or \
                    step is not None and abs(far - step) > 4 * scale:
                break
            step = far if step is None else step
            i += way
            out.append(same[i])
    return out


def _overlap(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0)


def _row(rgb, box, pieces, stacked, scale, np, named=False):
    """A wide row with its label inside, at the left, and at the right end a
    switch, a box to tick (only in `stacked` rows: elsewhere it is a part of
    a field) or the chosen value of a list: the Control. named: a label
    stands before it, so a letter at its end is a sign."""
    x0, y0, x1, y1 = box
    lead = [p for p in pieces if p.x - x0 <= 64 * scale and
            len(qh_text.plain(p.text)) > 1]
    if x1 - x0 < 200 * scale or y1 - y0 > 110 * scale or not lead or \
            NUMBER.fullmatch(lead[0].text):
        return None
    end = max(p.x + p.w for p in lead)
    lead = min(lead, key=lambda p: p.y)  # below it may be an explanation
    where = x0, y0, x1 - x0, y1 - y0
    found = _switch(rgb, max(end + 3, (x0 + x1) // 2), x1 - 3,
                    (y0 + y1) / 2.0, scale, np)
    if found and (found[1] == "switch" or found[1] == "tick" and stacked):
        return Control(found[1], _label(lead), found[0], _box(lead),
                       on=found[2])
    behind = [p for p in pieces if p.x > end + 40 * scale]
    for number, less, more in _counters(rgb, behind, scale, np):
        return Control("counter", _label(lead), _around(
            number, less, more, scale), _box(lead), holds=_digits(number.text),
            parts=(less, more))
    arrow = _arrows(rgb, where, scale, np) if behind else None
    if arrow and arrow[0] == "list":
        value = [p for p in behind if p.x + p.w <= arrow[1] + 1 and
                 not (named and _sign_only(p))]
        if value and arrow[1] - max(p.x + p.w for p in value) <= 40 * scale:
            return Control("list", _label(lead), where, _box(lead),
                           holds=" ".join(p.text for p in value))
    return None


def _sign_only(p):
    """A picture that was read as a letter, as the one that empties a
    field."""
    text = qh_text.plain(p.text)
    return len(text) < 2 and not text.isdigit()


def _strong(rgb, p, np):
    """How far the letters of a piece stand out from their ground."""
    part = rgb[max(0, p.y):p.y + p.h, max(0, p.x):p.x + p.w]
    return float(np.percentile(_off(part, _back(part, np), np), 97)) \
        if part.size else 0.0


def _tall_boxes(rgb, labels, scale, np):
    """[(label, box)] of the fields for several lines: find_boxes() stops at
    the height of a line. Looked for only under a label without a field."""
    out = []

    def lines(x0, y0, x1, y1):
        part = rgb[y0:y1, x0:x1].astype(np.int16)
        if part.shape[0] < 3 or part.shape[1] < 90 * scale:
            return
        step = np.abs(part[1:] - part[:-1]).max(axis=2) >= qh_text.LINE
        for r in np.flatnonzero(step.sum(axis=1) >= 90 * scale).tolist():
            for a, b in _runs(step[r], np):
                if b - a >= 90 * scale:
                    yield y0 + r, x0 + a, x0 + b

    for p in labels:
        x0 = max(0, int(p.x - 26 * scale))
        top = next((q for q in lines(
            x0, int(p.y + p.h), rgb.shape[1],
            int(p.y + p.h + 34 * scale)) if q[1] <= x0 + 52 * scale and
            (q[1] > 2 or q[2] < rgb.shape[1] - 2)), None)
        if not top:
            continue
        y, a, b = top
        for bottom, c, d in lines(  # with some room: does it end there?
                max(0, a - 40), int(y + 60 * scale), b + 40,
                int(y + TALL_FIELD * scale)):
            if abs(c - a) <= 9 * scale and abs(d - b) <= 9 * scale:
                out.append((p, (a, y + 1, b - a, bottom - y)))
                break
    return out


def _round_boxes(rgb, pieces, scale, np):
    """[(piece, box)] of the buttons with round ends, which have no straight
    sides: an edge at the same distance left and right of the words, and one
    above and below."""
    out = []
    for p in pieces:
        far = int(min(60 * scale, 3 * p.h + 12 * scale))
        x0, x1 = int(p.x - far), int(p.x + p.w + far)
        y = int(p.y + p.h / 2.0)
        if x0 < 0 or x1 >= rgb.shape[1] or p.y < 24 * scale:
            continue
        ends = []
        for at in (y, y - int(3 * scale), y + int(3 * scale)):
            if at >= rgb.shape[0]:
                break
            row = rgb[at, x0:x1].astype(np.int16)
            turn = np.abs(row[1:] - row[:-1]).max(axis=1) >= qh_text.LINE
            left = np.flatnonzero(turn[:far - 3])
            right = np.flatnonzero(turn[far + int(p.w) + 3:])
            if not len(left) or not len(right):
                break
            ends.append((far - 1 - int(left[-1]), 3 + int(right[0])))
        # its sides are about upright there; letters beside it are not
        if len(ends) < 3 or any(max(e[n] for e in ends) - min(
                e[n] for e in ends) > 2 * scale for n in (0, 1)):
            continue
        a, b = ends[0]
        if abs(a - b) > 5 * scale or min(a, b) < 5 * scale:
            continue
        middle = int(p.x + p.w / 2.0)
        up, down = int(22 * scale), int(p.y + p.h)
        sides = []
        for part in (rgb[int(p.y) - up:int(p.y) - 1, middle - 2:middle + 3]
                     [::-1], rgb[down + 1:down + up, middle - 2:middle + 3]):
            part = part.astype(np.int16)
            if part.shape[0] < 4:
                break
            edge = np.flatnonzero((np.abs(part[1:] - part[:-1]).max(
                axis=2) >= qh_text.LINE).all(axis=1))
            if not len(edge):
                break
            sides.append(int(edge[0]) + 2)
        if len(sides) == 2 and abs(sides[0] - sides[1]) <= 6 * scale:
            out.append((p, (int(p.x) - a, int(p.y) - sides[0],
                            int(p.w) + a + b,
                            int(p.h) + sides[0] + sides[1])))
    return out


def read(rgb, pieces, scale=1.0):
    """The Page of a window's picture (numpy, h x w x 3); `pieces` in the
    picture's own pixels."""
    import numpy as np
    boxes = qh_text.find_boxes(rgb, scale, 24)
    boxes = [b for b in boxes if not any(  # the ground inside a frame
        o is not b and o[0] - 1 <= b[0] <= o[0] + 7 * scale and
        o[1] - 1 <= b[1] and b[2] <= o[2] + 1 and b[3] <= o[3] + 1 and
        (o[3] - o[1]) - (b[3] - b[1]) <= 10 * scale for o in boxes)]
    pieces = _cleaned([r for p in pieces if p.h <= 60 * scale
                       for q in _parted(p, boxes, scale)
                       for r in _at_marks(rgb, q, scale, np)])
    whole = [w for _, w in pieces]
    pieces = [p for p, _ in pieces]
    height, width = rgb.shape[:2]
    controls, used, marks = [], set(), []

    def middle(p):
        return p.y + p.h / 2.0

    # 1. a small box or circle before the words
    for i, p in enumerate(pieces):
        if p.conf < 45 or p.h > 34 * scale:
            continue
        inside = next((b for b in boxes if b[0] <= p.x and b[1] <= p.y and
                       b[2] >= p.x + p.w and b[3] >= p.y + p.h and
                       b[3] - b[1] <= 2.6 * p.h + 8 * scale), None)
        for first in range(min(2, len(p.words))):
            a, b = p.words[0][1], p.words[0][1] + p.words[0][2]
            if first and len(p.words[0][0]) > 4:
                break
            mark = _mark(rgb, p.words[first][1], middle(p), scale, np)
            if mark and inside and mark[0][0] <= inside[0] + 2:
                mark = None  # that is the side of the field around it
            if mark and first and _overlap(
                    a, b, mark[0][0], mark[0][0] + mark[0][2]) < .5 * min(
                        b - a, mark[0][2]):
                mark = None  # the word before it is a word
            if mark:
                x = p.words[first][1]
                marks.append((mark, " ".join(w[0] for w in p.words[first:]),
                              (x, p.y, p.x + p.w - x, p.h), i))
                used.add(i)
                break
    # one filled circle by itself is a picture, not a choice
    for m in [m for m in marks if m[0][1] == "round" and _is_on(
            rgb, m[0][0], np) and not any(
                o is not m and o[0][1] == "round" and
                abs(o[0][0][3] - m[0][0][3]) <= 2 * scale and
                (abs(o[0][0][0] - m[0][0][0]) <= 5 * scale or
                 abs(o[0][0][1] - m[0][0][1]) <= 5 * scale and
                 abs(o[0][0][0] - m[0][0][0]) <= 400 * scale)
                for o in marks)]:
        marks.remove(m)
        used.discard(m[3])
    small = [m[0][0] for m in marks]
    for i, p in enumerate(pieces):  # a tick that was read as a letter
        if i not in used and any(
                s[0] - 2 <= p.x + p.w / 2.0 <= s[0] + s[2] + 2 and
                s[1] - 2 <= middle(p) <= s[1] + s[3] + 2 for s in small):
            used.add(i)

    def in_box(p, b, by=2):
        return b[0] - by <= p.x + p.w / 2.0 <= b[2] + by and \
            b[1] - by <= middle(p) <= b[3] + by

    def usual(known=[]):
        """How far the letters of this window mostly stand out."""
        if not known:
            some = sorted(_strong(rgb, p, np) for p in pieces if p.conf > 70)
            known.append(some[len(some) // 2] if some else 0.0)
        return known[0]

    loose = [p for i, p in enumerate(pieces) if i not in used]

    # 2. frames: a button has its words in the middle, a field at the left
    fields, buttons, pills = [], [], []

    def in_stack(b):
        """Rows that lie on one another, as in lists of settings."""
        return 34 * scale <= b[3] - b[1] <= 110 * scale and \
            b[2] - b[0] >= 200 * scale and any(
                o is not b and abs(o[0] - b[0]) <= 2 and abs(
                    o[2] - b[2]) <= 2 and min(abs(o[1] - b[3]), abs(
                        o[3] - b[1])) <= 3 * scale for o in boxes)
    stack = [(b[0], b[1], b[2] - b[0], b[3] - b[1]) for b in boxes
             if in_stack(b)]
    for b in boxes:
        w, h = b[2] - b[0], b[3] - b[1]
        if b[0] <= 2 and b[2] >= width - 2:
            continue  # a bar across the window
        if any(_overlap(b[0], b[2], s[0], s[0] + s[2]) > 0.6 * s[2] and
               _overlap(b[1], b[3], s[1], s[1] + s[3]) > 0.6 * s[3] and
               w < 2 * s[2] for s in small):
            continue
        inner = [(i, p) for i, p in enumerate(pieces) if in_box(p, b)]
        if w > 2 * h and _dots(rgb, (b[0], b[1], w, h), np):
            used.update(i for i, _ in inner)
            fields.append([(b[0], b[1], w, h), DOTS, None])
            continue
        words = [(i, p) for i, p in inner if p.conf >= 40]
        pill = None
        for out in (h / 2.0 + 4, h / 4.0):  # its round ends lie further out
            if not pill and w <= 2.6 * h and all(
                    len(p.text) <= 2 for _, p in words):
                pill = _switch(rgb, b[0] - out, b[2] + out,
                               (b[1] + b[3]) / 2.0, scale, np)
        if pill and abs(pill[0][3] - h) <= 3 * scale:
            used.update(i for i, _ in inner)
            pills.append(b)
            continue  # found again below, with its label
        named = any(0 <= b[0] - p.x - p.w <= 40 * scale and
                    b[1] <= middle(p) <= b[3] for p in pieces)
        row = _row(rgb, b, [p for _, p in words], (b[0], b[1], w, h) in stack,
                   scale, np, named)
        if row:
            used.update(i for i, _ in inner)
            controls.append(row)
            continue
        if any(i in used for i, _ in words):
            continue  # a box around a choice: a row or a panel
        end = _arrows(rgb, (b[0], b[1], w, h), scale, np)
        for i, p in words if end else ():
            last = p.words[-1] if p.words else ("", p.x, p.w)
            near = len(p.words) > 1 and last[1] - p.words[-2][1] - \
                p.words[-2][2] <= 0.6 * p.h + 1  # a space, not a gap
            if p.x + p.w > end[1] + 1 and (len(last[0]) > 2 or near and
                                           last[1] < end[1] - 2 * scale):
                end = None  # that is the last letter of the words
                break
        if end:  # the arrow itself was read as a letter or two
            words = [(i, p) for i, p in words if p.x + p.w / 2.0 < end[1]]
        end = end and end[0]
        for i, p in words[:]:  # a sign at its right end is not what it holds
            before = max([q.x + q.w for _, q in words if q.x < p.x] or
                         [b[0] + 60 * scale])
            if _sign_only(p) and b[2] - p.x <= 60 * scale and \
                    p.x - before > 20 * scale:
                words.remove((i, p))
        text = " ".join(p.text for _, p in sorted(
            words, key=lambda q: (q[1].y // 8, q[1].x)))
        if words:
            left = min(whole[i][0] for i, _ in words) - b[0]
            right = b[2] - max(whole[i][1] for i, _ in words)
            centred = abs(left - right) <= max(7 * scale, 0.12 * w)
            line = sorted((p.x, p.x + p.w) for _, p in words)
            centred = centred and all(b0 - a1 <= 40 * scale for (_, a1), (
                b0, _) in zip(line, line[1:]))
            if end:  # "Next >" is a button, "Water v" is a list
                centred = centred and max(whole[i][1] for i, _ in words) > \
                    max(p.x + p.w for _, p in words)
        else:
            centred = False
        used.update(i for i, _ in inner)
        if centred:
            buttons.append(((b[0], b[1], w, h), text))
        else:
            fields.append([(b[0], b[1], w, h), text, end])

    # a list of rows is no field; the names in it are no labels. The chosen
    # one has a ground of its own
    listed, kept = set(), [f for f in fields if f[1] == DOTS]
    for f in fields:
        if f[1] == DOTS:
            continue
        inside = [(i, p) for i, p in enumerate(pieces) if p.conf >= 40 and
                  in_box(p, (f[0][0], f[0][1], f[0][0] + f[0][2],
                             f[0][1] + f[0][3]))]
        column = _column(inside[0][1], loose, scale) if inside and not f[2] \
            and any(inside[0][1] is p for p in loose) else []
        out = [q for q in column if all(q is not p for _, p in inside)]
        own = sum(any(in_box(q, b) and sum(in_box(p, b) for p in column) == 1
                      for b in boxes) for q in column)
        if len(column) < 3 or not out or own >= 0.6 * len(column):
            kept.append(f)  # each has a box of its own: fields
            continue
        numbers = [i for i, p in enumerate(pieces)
                   if any(p is q for q in column)]
        listed.update(numbers)
        used.difference_update(i for i, _ in inside)

        def ground(p):
            return _back(rgb[max(0, p.y - 2):p.y + p.h + 2,
                             max(0, p.x - 4):p.x + p.w + 4], np)
        if len(inside) == 1 and sum(abs(ground(inside[0][1]) - ground(
                q)).max() >= 6 for q in out) > 0.6 * len(out):
            i, p = inside[0]
            used.add(i)
            controls.append(Control("row", p.text, f[0], _box(p), on=True))
    fields = kept

    # 3. which label belongs to which field: the nearest, each one once. Most
    # forms have them all at the left or all above: that settles the others
    free = [i for i, p in enumerate(pieces) if i not in used and
            i not in listed and p.conf >= 45]
    counters = _counters(rgb, [pieces[i] for i in free], scale, np)
    signs = [b for c in counters for b in c[1:]]  # - and + are no fields
    fields = [f for f in fields if not _touch(f[0], signs)]
    sides = {"left": set(), "above": set(), "behind": set()}
    pairs = []
    for n, (box, text, end) in enumerate(fields):
        if box in stack and text:
            continue  # its label is inside
        for i in free:
            side, far = _beside(pieces[i], box, scale)
            if side:
                pairs.append((side, far, n, i))
                sides[side].add(n)
    lead = len(sides["left"]) - len(sides["above"])
    cost = {"left": lambda far: 5 + far * (.1 if lead > 0 else .3),
            "above": lambda far: 6 + far * (.5 if lead < 0 else 1),
            "behind": lambda far: 150 + far}
    label_of, taken = {}, set()
    for _, n, i in sorted((cost[side](far), n, i)
                          for side, far, n, i in pairs):
        if n not in label_of and i not in taken:
            label_of[n] = i
            taken.add(i)
    counters = [c for c in counters if not any(
        pieces[i] is c[0] for i in taken)]
    others = [f[0] for f in fields] + small + stack + [
        c.box for c in controls] + signs
    wide = [b for b in boxes if b[2] - b[0] >= 90 * scale]
    for p, box in _tall_boxes(rgb, [pieces[i] for i in free if i not in
                                    taken], scale, np):
        i = next(i for i in free if pieces[i] is p)
        if _touch(box, others) or any(
                b[1] >= box[1] - 2 and b[3] <= box[1] + box[3] + 2 and
                b[0] >= box[0] - 2 and b[2] <= box[0] + box[2] + 2 and
                b[3] - b[1] < 0.8 * box[3] for b in wide):
            continue  # a frame around other controls
        inner = [q for q in pieces if in_box(q, (
            box[0], box[1], box[0] + box[2], box[1] + box[3]))]
        used.update(j for j, q in enumerate(pieces) if q in inner)
        label_of[len(fields)] = i
        taken.add(i)
        fields.append([box, " ".join(q.text for q in inner), None])

    for p, box in _round_boxes(rgb, [pieces[i] for i in free if i not in
                                     taken], scale, np):
        used.add(next(i for i in free if pieces[i] is p))
        buttons.append((box, p.text))
    free = [i for i in free if i not in used or i in taken]

    # 4. - 3 +: a number between the two signs
    for number, less, more in counters:
        fields = [f if f is None or not _touch(f[0], (less, more)) else None
                  for f in fields]
        buttons = [b for b in buttons if not _touch(b[0], (less, more))]
        near = [i for i in free if i not in taken and pieces[i] is not number]
        box = _around(number, less, more, scale)
        costs = sorted((far, i) for (side, far), i in (
            (_beside(pieces[i], box, scale), i) for i in near) if side)
        label = costs[0][1] if costs else None
        taken.update(i for i, p in enumerate(pieces) if p is number)
        if label is not None:
            taken.add(label)
        controls.append(Control(
            "counter", _label(pieces[label]) if costs else "", box,
            _box(pieces[label]) if costs else None,
            holds=_digits(number.text), parts=(less, more)))
    for n, f in enumerate(fields):
        if f is None:
            continue
        box, text, end = f
        i = label_of.get(n)
        kind = "text"
        if end == "number" or end and NUMBER.fullmatch(text or "x") and \
                end != "list":
            kind = "number"
        elif end == "list":
            kind = "list"
        if i is None and kind == "text" and text and text != DOTS:
            # a pale text inside it is its label, small above what it holds
            inner = sorted((p for p in pieces if p.conf >= 45 and in_box(
                p, (box[0], box[1], box[0] + box[2], box[1] + box[3])) and
                p.y > box[1] + 2 * scale),  # no corner of the frame
                key=lambda p: (p.y // int(8 * scale), p.x))
            if inner and inner[0].x - box[0] <= 64 * scale and _strong(
                    rgb, inner[0], np) < 0.8 * usual():
                name, held, end = inner[0], [], inner[0].x + 40 * scale
                for p in sorted(inner[1:], key=lambda p: p.x):
                    if p.y > name.y + 0.6 * name.h and p.x < end:
                        held.append(p.text)
                        end = p.x + p.w + 40 * scale  # not the picture at
                        #                               the end of the row
                low = name.y + name.h
                if _dots(rgb, (name.x - 4 * scale, low, end - name.x if held
                               else 0.6 * box[2], box[1] + box[3] - low), np):
                    held = [DOTS]
                controls.append(Control(kind, _label(name), box, _box(name),
                                        holds=" ".join(held)))
                continue
        label = _label(pieces[i]) if i is not None else ""
        if kind == "text" and len(qh_text.plain(label)) < 2:
            label = ""  # a picture beside it
        controls.append(Control(
            kind, label, box, _box(pieces[i]) if i is not None else None,
            holds=text))
    for box, text in buttons:
        controls.append(Control("button", text, box, box))

    # 5. a switch or a box to tick behind the words
    rest, behind = [i for i in free if i not in taken], []
    for i in rest:
        p = pieces[i]
        if p.h > 24 * scale or p.conf < 60:
            continue
        ends = [q.x for j, q in enumerate(pieces) if j != i and
                q.x > p.x + p.w and _overlap(q.y, q.y + q.h, p.y,
                                             p.y + p.h) > 0 and
                not any(in_box(q, b) for b in pills)]
        ends += [s[0] - 2 for s in small if s[0] > p.x + p.w and _overlap(
            s[1], s[1] + s[3], p.y, p.y + p.h) > 0]
        ends += [c.box[0] - 2 for c in controls if c.box[0] > p.x + p.w and
                 _overlap(c.box[1], c.box[1] + c.box[3], p.y, p.y + p.h) > 0]
        found = _switch(rgb, p.x + p.w + 3 * scale, min(ends + [width]),
                        middle(p), scale, np)
        if not found:  # with an explanation below, it stands between the two
            q = next((q for q in pieces if abs(q.x - p.x) <= 4 * scale and
                      0 < q.y - p.y - p.h <= 14 * scale), None)
            found = q and _switch(
                rgb, max(p.x + p.w, q.x + q.w) + 3 * scale, min(ends + [
                    width]), (p.y + q.y + q.h) / 2.0, scale, np)
            found = found if found and found[1] == "switch" else None
        if found:
            behind.append((i, p, found))
    for i, p, (box, kind, on) in behind:
        if kind != "choice" or sum(abs(o[2][0][0] - box[0]) <= 5 * scale
                                   for o in behind) > 1:
            taken.add(i)
            controls.append(Control(kind, _label(p), box, _box(p), on=on))

    # 6. the marks, and what they stand under
    plain = [pieces[i] for i in free if i not in taken]
    names = [pieces[i] for i in sorted(listed) if i not in used]
    for (box, shape), text, where, _ in marks:
        if shape == "square" and len(qh_text.plain(text)) < 2:
            continue  # a picture that was read as a letter
        controls.append(Control(
            "tick" if shape == "square" else "choice", text, box, where,
            on=_is_on(rgb, box, np)))
    controls = _grouped(controls, plain, scale)
    controls.sort(key=lambda c: ((c.words or c.box)[1] // int(12 * scale),
                                 (c.words or c.box)[0]))
    return Page(controls, plain, names)


def _label(piece):
    return piece.text.strip()


def _box(piece):
    return piece.x, piece.y, piece.w, piece.h


def _beside(p, box, scale):
    """("left", "above" or "behind", how far in px) when this piece of text
    can be the label of a field, else (None, 0)."""
    x, y, w, h = box
    middle = p.y + p.h / 2.0
    same = abs(y + h / 2.0 - middle) <= max(0.35 * min(h, 60 * scale),
                                            3 * scale)
    if h > 66 * scale:  # several lines: the label is at the top
        same = y - 2 * scale <= middle <= y + 34 * scale
    if same and 0 <= x + 4 * scale - p.x - p.w <= 460 * scale:
        return "left", max(0, x - p.x - p.w) / scale
    if -4 * scale <= y - p.y - p.h <= 34 * scale and \
            -26 * scale <= p.x - x <= max(26 * scale, 0.3 * w):
        return "above", (max(0, y - p.y - p.h) + abs(p.x - x) / 2.0) / scale
    if same and 0 <= p.x - x - w <= 40 * scale:
        return "behind", (p.x - x - w) / scale
    return None, 0


def _touch(box, others):
    return any(_overlap(box[0], box[0] + box[2], o[0], o[0] + o[2]) > 0 and
               _overlap(box[1], box[1] + box[3], o[1], o[1] + o[3]) > 0
               for o in others)


def _digits(text):
    """The number of a counter; a digit alone is often read as a letter."""
    text = "".join(SHAPED.get(c, c) for c in text.strip())
    return text if re.fullmatch(r"\d{1,4}", text) else ""


def _counters(rgb, pieces, scale, np):
    """[(piece of the number, box of the -, box of the +)]"""
    out = []
    for p in pieces:
        if not _digits(p.text):
            continue
        middle = p.y + p.h / 2.0

        def sign(x0, x1, which, last=False):
            """The box of the first - or + in there."""
            blobs = _blobs(rgb, x0, x1, middle, scale, np)[0]
            return next((b for b in (blobs[::-1] if last else blobs)
                         if _sign(rgb, b, middle, scale, np) == which), None)
        right = p.x + p.w + 2
        signs = [sign(p.x - 110 * scale, p.x - 2, "-", True),
                 sign(right, right + 110 * scale, "+")]
        if not signs[0] and signs[1]:  # both behind it: 3 - +
            signs[0] = sign(right, signs[1][0], "-")
        if all(signs):
            out.append((p, signs[0], signs[1]))
    return out


def _around(number, less, more, scale):
    """The box of a counter."""
    return (less[0] - 20 * scale, number.y - 10 * scale, more[0] + more[2]
            - less[0] + 40 * scale, number.h + 20 * scale)


def _sign(rgb, box, middle, scale, np):
    """"-" or "+" when that is what the box shows, by itself or in the middle
    of a small button."""
    x, y, w, h = box
    if w > 24 * scale or h > 24 * scale:  # a button: what is inside it?
        if w > 60 * scale or h > 50 * scale:
            return None
        cut = int(min(w, h) * 0.24)
        part = rgb[y + cut:y + h - cut, x + cut:x + w - cut]
    else:
        part = rgb[max(0, y - 1):y + h + 1, max(0, x - 1):x + w + 1]
    if part.shape[0] < 3 or part.shape[1] < 5:
        return None
    ink = _off(part, _back(part, np) if w > 24 * scale or h > 24 * scale
               else part[0, 0].astype(np.int16), np) >= 60
    cols = np.flatnonzero(ink.any(axis=0))
    rows = np.flatnonzero(ink.any(axis=1))
    if len(cols) < 4:
        return None
    ink = ink[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    tall, wide = ink.shape
    if wide > 20 * scale:
        return None
    if tall <= 0.4 * wide and ink.mean() > 0.7:
        return "-"
    if 0.75 <= tall / float(wide) <= 1.33 and ink.mean() < 0.6 and \
            ink[tall // 2].mean() > 0.85 and ink[:, wide // 2].mean() > 0.85:
        return "+"
    return None


def _grouped(controls, texts, scale):
    """The marks and buttons with the words that they stand under or behind.
    Those of one group stand in one column or one row, close together."""
    each = sorted((c for c in controls if c.kind in ("tick", "choice",
                                                     "button") and c.words),
                  key=lambda c: (c.box[1], c.box[0]))
    rows = []
    for c in each:
        for r in rows:
            o = r[-1]
            if o.kind == c.kind and abs(o.box[1] - c.box[1]) <= 4 * scale and \
                    0 < c.box[0] - (o.words[0] + o.words[2]) <= 90 * scale:
                r.append(c)
                break
        else:
            rows.append([c])
    good = [p for p in texts if p.h <= 24 * scale and p.conf >= 60]
    groups = []  # [marks, title]
    for r in rows:
        x, y, _, h = r[0].box
        left = [p for p in good if abs(p.y + p.h / 2.0 - y - h / 2.0) <=
                6 * scale and 0 < x - p.x - p.w <= 260 * scale]
        title = max(left, key=lambda p: p.x) if left else None
        g = None if title else next((
            g for g in groups if g[0][0].kind == r[0].kind and any(
                abs(o.box[0] - x) <= 5 * scale and
                0 < y - o.box[1] <= 34 * scale + h for o in g[0])), None)
        if g:
            g[0].extend(r)
        else:
            groups.append([list(r), title])
    named = {}
    for g, title in groups:
        if not title and len(g) > 1:
            x, y = min(c.box[0] for c in g), min(c.box[1] for c in g)
            above = [p for p in good if -2 * scale <= y - p.y - p.h <=
                     30 * scale and -40 * scale <= p.x - x <= 60 * scale]
            title = max(above, key=lambda p: p.y) if above else None
        if title:
            for c in g:
                named[id(c)] = _label(title)
    return [c._replace(group=named[id(c)]) if id(c) in named else c
            for c in controls]


def told(page, most=1200):
    """The page in one line, for the AI, in reading order: what each control
    is and holds, and the words that belong to none."""
    rows = []
    names = [(p.y, p.x, p.text) for p in page.rows] + [
        (c.words[1], c.words[0], "*%s*" % c.label) for c in page.of("row")]
    if names:
        rows.append((-1, 0, "list: " + ", ".join(
            n[2] for n in sorted(names))))
    for c in page.controls:
        x, y = (c.words or c.box)[:2]
        if c.kind == "row":
            continue
        if c.kind == "button":
            text = "[%s]" % c.label
        elif c.kind in ("tick", "choice", "switch"):
            text = "%s %s" % (("(x)" if c.on else "( )")
                              if c.kind == "choice" else
                              ("[x]" if c.on else "[ ]"), c.label)
        else:
            text = "%s: %s" % (c.label.rstrip(": ") or "?", {
                "list": "<%s>"}.get(c.kind, "%s") % (c.holds or "empty"))
        rows.append((y, x, text))
    rows += [(p.y, p.x, p.text) for p in page.texts]
    rows.sort(key=lambda r: r[0])
    lines = []
    for r in rows:
        if lines and r[0] - lines[-1][0][0] <= 9:
            lines[-1].append(r)
        else:
            lines.append([r])
    text = " | ".join(r[2] for line in lines
                      for r in sorted(line, key=lambda r: r[1]))
    return text if len(text) <= most else text[:most] + "..."
