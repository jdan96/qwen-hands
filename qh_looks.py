"""Reads lettering that Tesseract reads badly: the pixel fonts of games and
of old programs, thin strokes, letters with odd shapes.

First reading: a font whose own pixels are larger than those of the screen
has stairs where Tesseract expects curves. Such a line is recognised because
all its edges lie on a grid, and the stairs are smoothed before it is read.
Ordinary text never lies on such a grid and is read as ever.

It only looks at pictures. Nothing here clicks.
"""

import collections
import json
import os

import qh_labels

SOFTEN = 0.4            # of a font pixel: how far its stairs are smoothed
READ_AT = 22            # px: how tall its letters are made
SMALLEST = 1.35         # px: below that a font's pixels are the screen's
DRAWN = 0.1             # share of the ink by which a line may differ from its
#                         small bitmap, enlarged: ordinary lettering differs
#                         by more, whatever grid is laid over it
LOOSE = 0.22            # the same when other lines tell the size
NOISE = 16              # of 255: a difference that counts as none

Grid = collections.namedtuple("Grid", "size ink xs ys")
# a line in the font's own pixels: how large they are, one bool for each, and
# where their columns and rows start in the picture


# -- the size of the font's own pixels --------------------------------------
# All edges of such letters lie on a grid. Its size shows as a rhythm in the
# places of the edges, taken to parts of a pixel, whether the font was
# enlarged sharply or softly and by whatever factor.

BINS = 2                # places for an edge in each pixel
PART = 96               # px: a long line is looked at in parts, so that a
#                         size need not fit to the end of it at once
_sizes = None


def _tables():
    """(sizes to try, the turn of each place at each size: cosine, sine)"""
    global _sizes
    if _sizes is None:
        import numpy as np
        sizes = np.concatenate([np.arange(1.4, 4, 0.02),
                                np.arange(4, 10, 0.1)]).astype(np.float32)
        turn = 2 * np.pi / BINS * np.arange(
            BINS * PART, dtype=np.float32)[:, None] / sizes
        _sizes = sizes, np.cos(turn).astype(np.float32), \
            np.sin(turn).astype(np.float32)
    return _sizes


def _edges(gray, ink):
    """(where the rows change between ink and paper, how clearly)."""
    import numpy as np
    y, x = np.nonzero(ink[:, 1:] != ink[:, :-1])
    a, b = gray[y, x], gray[y, x + 1]
    return x + 0.5 + (128 - a) / (b - a), ((b - a) / 255) ** 2


def _fitted(edges, size, start, middle):
    """The size and the two starts that fit all edges best, from a guess that
    is right close to `middle`; None when there is nothing to go by."""
    import numpy as np
    for reach in (PART / 2, PART, 2 * PART, 4 * PART, 1e6):
        up = run = 0
        means = []
        for (at, w), s, m in zip(edges, start, middle):
            if reach < 1e6:
                near = np.abs(at - m) <= reach
                at, w = at[near], w[near]
            k = np.round((at - s) / size)
            total = max(1e-9, w.sum())
            mk, ma = (k * w).sum() / total, (at * w).sum() / total
            up += (k * w * at).sum() - mk * ma * total
            run += (k * w * k).sum() - mk * mk * total
            means.append((mk, ma))
        if run <= 1e-6 or up <= 0:
            return None
        size = up / run
        start = [ma - size * mk for mk, ma in means]
        if all(reach >= at.max() - at.min() for at, _ in edges):
            break
    return float(size), [float(s) for s in start]


def _fitted_whole(edges, size, start):
    """The same when every edge is a whole pixel of the screen: then each is
    off its place by half a pixel at most."""
    import numpy as np
    far = max(at[-1] - at[0] for at in edges)
    tries = size * (1 + np.linspace(-1, 1, 25) * min(0.012, 1.5 / far))
    middles, spread = [], 0
    for at, s in zip(edges, start):
        off = at[:, None] - np.round((at - s) / size)[:, None] * tries
        low, high = off.min(axis=0), off.max(axis=0)
        middles.append((low + high) / 2)
        spread = spread + np.maximum(high - low, 0.98)
    # of several that fit as well the one closest to the guess
    i = int((spread + 0.02 * np.abs(np.linspace(-1, 1, 25))).argmin())
    return float(tries[i]), [float(m[i]) for m in middles]


def font_pixels(gray, about=None):
    """([(size, x start, y start)] that the font's own pixels may have in a
    line that is dark on white (float), [x, y of all edges] when they are
    whole pixels of the screen, else None). about: the size, known from other
    lines."""
    import numpy as np
    ink = gray < 128
    edges = [_edges(gray, ink), _edges(gray.T, ink.T)]
    if min(len(at) for at, _ in edges) < 4:
        return [], None
    sizes, cos, sin = _tables()
    score, turns, middle = 1, [], []
    for at, w in edges:
        at = (at * BINS + 0.5).astype(int)
        last = int(at.max())
        parts = last // (BINS * PART) + 1
        n = BINS * PART if parts > 1 else last + 1
        hits = np.bincount(at, w, parts * n).astype(np.float32).reshape(
            parts, n)
        c, s = hits @ cos[:n], hits @ sin[:n]
        i = int(hits.sum(axis=1).argmax())
        score = score * np.sqrt(c * c + s * s).sum(axis=0) / hits.sum()
        turns.append((c[i], s[i], i * PART))
        middle.append((i + 0.5) * PART)
    # letters are at least 4 of the font's pixels high
    score = np.where(
        sizes <= (edges[1][0].max() - edges[1][0].min()) / 3.8
        if about is None else np.abs(sizes - about) < 0.05 * about,
        np.sqrt(score), 0)
    whole = None
    if all(np.abs(at - np.round(at)).mean() < 0.12 for at, _ in edges):
        whole = [np.unique(np.round(at)) for at, _ in edges]
    found = []
    for _ in range(4):
        i = int(score.argmax())
        if score[i] < (0.33 if whole else 0.5):
            break
        size = float(sizes[i])
        score = np.where(np.abs(sizes - size) < 0.06 * size, 0, score)
        fit = _fitted(edges, size, [
            np.arctan2(s[i], c[i]) / (2 * np.pi) * size + left
            for c, s, left in turns], middle)
        if fit and whole:
            fit = _fitted_whole(whole, *fit)
        if fit and fit[0] >= SMALLEST:
            found.append((fit[0], fit[1][0], fit[1][1]))
    return found, whole


def _bitmap(dark, size, x, y):
    """(the line in the font's own pixels, where its first one starts)."""
    import numpy as np
    h, w = dark.shape
    x, y = x % size - size, y % size - size
    cols = x + size * (np.arange(int(np.ceil((w - x) / size))) + 0.5)
    rows = y + size * (np.arange(int(np.ceil((h - y) / size))) + 0.5)
    seen = 0
    for dy in (-0.2 * size, 0.2 * size):
        line = dark[np.clip(np.round(rows + dy - 0.5), 0, h - 1).astype(int)]
        for dx in (-0.2 * size, 0.2 * size):
            seen = seen + line[:, np.clip(np.round(cols + dx - 0.5), 0,
                                          w - 1).astype(int)]
    seen = seen / 4
    ink = seen[seen > 60]
    full = max(64.0, float(np.percentile(ink, 80))) if len(ink) else 255
    return seen > 0.5 * full, x, y


def _sharp(dark, size, starts, edges):
    """The same of a line that was enlarged sharply, going by its edges (they
    tell what the grid does not when one falls between two pixels), and the
    share of them that cannot be on the grid."""
    import numpy as np
    (x, y), out, wrong, total = starts, [], 0, 0
    for n, start, at in zip(dark.shape[::-1], starts, edges):
        start = start % size - size
        k = np.round((at - start) / size).astype(int)
        off = np.abs(at - start - k * size) > 0.55
        off[1:] |= np.diff(k) < 1
        if off.all():
            return None, x, y, 1.0
        wrong, total = wrong + int(off.sum()), total + len(at)
        middle = np.arange(int(np.ceil((n - start) / size))) + 0.5
        out.append((np.clip(np.interp(
            middle, k[~off], at[~off], left=0, right=n - 1), 0, n - 1
        ).astype(int), start))
    (cols, x), (rows, y) = out
    return dark[rows][:, cols] > 127, x, y, wrong / total


def _shown(n, m, start, size, soft):
    """Which two of m font pixels each of n pixels shows, and how much of the
    second one, when an edge between two of those is `soft` pixels wide (no
    more than one of them). 1 = the first font pixel; 0 and m + 1 = none."""
    import numpy as np
    at = np.arange(n) + 0.5 - start
    left = np.floor((at - 0.5 * soft) / size)
    past = np.clip((at - size * (left + 1)) / soft + 0.5, 0, 1)
    return np.clip(left + 1, 0, m + 1).astype(int), np.clip(
        left + 2, 0, m + 1).astype(int), past.astype(np.float32)


def _off(dark, small, size, x, y):
    """The share of the ink by which a line differs from its small bitmap,
    enlarged softly."""
    import numpy as np
    h, w = dark.shape
    n, m = small.shape
    around, best = np.zeros((n + 2, m + 2), np.float32), 9.0
    around[1:-1, 1:-1] = small
    for soft in (1, size):
        one, two, past = _shown(h, n, y, size, soft)
        again = around[one] * (1 - past)[:, None] + around[two] * past[:, None]
        one, two, past = _shown(w, m, x, size, soft)
        again = again[:, one] * (1 - past) + again[:, two] * past
        again *= (again * dark).sum() / max(1e-6, (again * again).sum())
        best = min(best, float(np.maximum(
            0, np.abs(again - dark) - NOISE).sum() / max(1.0, dark.sum())))
    return best


def misfit(off, size):
    """How badly a grid fits: a finer one is less off whatever it is laid
    over, and half and a third of the right size are as little off as it."""
    return (off + 0.02) / size ** 1.5


def fitting(gray, about=None):
    """[(misfit, how far off, size, bitmap, x start, y start)] of the grids
    that a line which is dark on white can be drawn on, the best one first."""
    import numpy as np
    dark, good = 255 - gray.astype(np.float32), []
    sizes, edges = font_pixels(255 - dark, about)
    for size, x, y in sizes:
        off = 9.0
        if edges:
            small, x0, y0, off = _sharp(dark, size, (x, y), edges)
        if off > DRAWN:
            for part in (dark[:, :2 * PART], dark):  # most fail on the first
                small, x0, y0 = _bitmap(part, size, x, y)
                off = _off(part, small, size, x0, y0)
                if off > LOOSE:
                    break
        x, y = x0, y0
        if off <= LOOSE:
            good.append((misfit(off, size), off, size, small, x, y))
    return sorted(good, key=lambda g: g[:3])


def grid_of(gray, about=None):
    """The Grid of a line that is dark on white (numpy, h x w); None when its
    letters are not made of larger pixels. about: how large they are in
    other lines."""
    import numpy as np
    good = fitting(gray, about)
    if not good or not about and good[0][1] > DRAWN:
        return None
    _, _, size, small, x, y = good[0]
    return Grid(size, small, x + size * np.arange(small.shape[1]),
                y + size * np.arange(small.shape[0]))


def usual_sizes(lines):
    """The sizes that the fonts of a window have, from [[(misfit, size)] of
    each line]: a line that is short or not clean fits several, but only the
    right one fits other lines too."""
    left, sizes, enough = [f for f in lines if f], [], max(
        3, 0.04 * len(lines))
    while len(left) >= enough:
        fits = sorted((size, min(line)[0] / bad, i)
                      for i, line in enumerate(left) for bad, size in line)
        best, start = (0, 0, 0), 0
        for end, (size, _, _) in enumerate(fits):  # the fullest 5 %
            while fits[start][0] < 0.95 * size:
                start += 1
            best = max(best, (sum(w for _, w, _ in fits[start:end + 1]),
                              start, end + 1))
        near = fits[best[1]:best[2]]
        if len({i for _, _, i in near}) < enough:
            break
        size = sum(s * w for s, w, _ in near) / best[0]
        # the next size is that of lines which this one does not explain
        rest = [line for line in left if not any(
            abs(s - size) < 0.05 * size and bad <= 1.7 * min(line)[0]
            for bad, s in line)]
        if len(rest) == len(left):
            break  # it is the right one of none of them, and would come again
        sizes.append(size)
        left = rest
    return sizes


def right_size(fits, usual, long):
    """Of the usual sizes the one that fits a line best, or None. A long
    line knows better: it may be a title in a size of its own."""
    near = [(bad, u) for bad, size in fits for u in usual
            if abs(size - u) < 0.05 * u]
    if not near:
        return None
    best, size = min(fits)
    least, u = min(near)
    # what is drawn twice as large fits the usual size too
    if long and (least > 1.5 * best or least > best and
                 round(size / u) > 1 and
                 abs(size / u - round(size / u)) < 0.05):
        return None
    return u


# -- the picture that is read -----------------------------------------------

def unframed(gray, margin):
    """The line without the sides of a button that reach into its cut (rows
    or columns that are ink from end to end); `margin`: white around it."""
    import numpy as np
    ink = gray[margin:-margin, margin:-margin] < 128
    cols, rows = ink.all(axis=0), ink.all(axis=1)
    if not cols.any() and not rows.any():
        return gray
    gray = gray.copy()
    inside = gray[margin:-margin, margin:-margin]
    inside[:, cols] = 255
    inside[rows] = 255
    return gray


def without_icon(cut):
    """[the cut of a line without what stands apart at its start, the same
    for its end]: an icon there has edges and colours of its own."""
    import numpy as np
    a = cut.astype(np.int16)
    edge = np.concatenate([a[0], a[-1]])
    back = np.median(edge, axis=0)
    ink = np.abs(a - back).max(axis=2) >= 14
    cols, rows = (np.flatnonzero(ink.any(axis=i)) for i in (0, 1))
    if not len(cols):
        return []
    tall, out = rows[-1] - rows[0] + 1, []
    wide = np.flatnonzero(np.diff(cols) > 0.35 * tall)
    if len(wide):
        start, end = cols[wide[0] + 1], cols[wide[-1]] + 1
        for near, far, size in ((0, start - 1, start - cols[0]),
                                (end + 1, cut.shape[1], cols[-1] - end)):
            if size <= 2.2 * tall:
                out.append(cut.copy())
                out[-1][:, near:far] = back.astype(np.uint8)
    return out


def softened(grid):
    """(picture for Tesseract, how much larger it is than the screen, where it
    starts there) of a line in a pixel font: its stairs smoothed."""
    import numpy as np
    from PIL import Image, ImageFilter
    rows = np.flatnonzero(grid.ink.any(axis=1))
    tall = rows[-1] - rows[0] + 1 if len(rows) else len(grid.ink)
    each = READ_AT / float(tall)
    big = Image.fromarray(np.where(grid.ink, 0, 255).astype(np.uint8))
    big = big.resize([max(1, int(round(v * each))) for v in big.size],
                     Image.NEAREST)
    return np.asarray(big.filter(ImageFilter.GaussianBlur(float(SOFTEN * each)))), \
        each / grid.size, float(grid.xs[0])


SPACE = 1.0    # of the height of a line: a gap between two words of a label


def pitch_of(marks):
    """How far the letters of a line are apart, from middle to middle, when
    that is the same for all of them; else 0."""
    if len(marks or ()) < 3:
        return 0
    middles = [(m.x0 + m.x1) / 2 for m in marks]
    steps = [b - a for a, b in zip(middles, middles[1:])]
    pitch = sorted(steps)[len(steps) // 2]
    even = sum(abs(s / pitch - round(s / pitch)) < 0.14 for s in steps)
    return pitch if even >= 0.8 * len(steps) else 0


def joined(lines):
    """[(box, where its cut starts, Line)] with labels in one that were cut
    in two at a wide space, as most pixel fonts have it: "Auto" and "save"
    are no buttons by themselves. A short word may not show the size of the
    font's pixels (1); the other one does."""
    order = sorted(range(len(lines)), key=lambda i: lines[i][0][0])
    order = [i for i in order if not is_side(lines[i][2].marks)]
    pitch = [line.marks and pitch_of(line.marks) or 0 for _, _, line in lines]
    gone, out = set(), list(lines)
    for i in order:
        while i not in gone and out[i][2].marks:
            (x0, y0, x1, y1), left, a = out[i]
            for j in order:
                (p0, q0, p1, q1), start, b = out[j]
                gap = p0 - x1
                small, big = sorted((y1 - y0, q1 - q0))
                if j == i or j in gone or gap < 0 or not b.marks or \
                        min(a.size, b.size) > 1 and \
                        abs(b.size - a.size) > 0.12 * a.size or \
                        min(y1, q1) - max(y0, q0) < 0.6 * small or \
                        big > 1.9 * small + 3:
                    continue
                size = max(a.size, b.size)
                if gap <= max((SPACE if size > 1 else 0.8 * SPACE) * big,
                              1.6 * max(pitch[i], pitch[j])):
                    out[i] = ((x0, min(y0, q0), p1, max(y1, q1)), 0,
                              a._replace(size=size, **{part: [
                                  moved(v, at) for at, line in (
                                      (left, a), (start, b))
                                  for v in getattr(line, part)]
                                  for part in ("words", "marks", "letters")}))
                    gone.add(j)
                    break
            else:
                break
    return [p for i, p in enumerate(out) if i not in gone]


def is_side(marks):
    """Is this only the side of a frame around an icon?"""
    return bool(marks) and len(marks) == 1 and is_bar(marks[0].key) and \
        height_of(marks[0].key) >= 4 * width_of(marks[0].key)


def moved(it, by):
    """A word, a mark or a letter `by` pixels further right."""
    if isinstance(it, Mark):
        return it._replace(x0=it.x0 + by, x1=it.x1 + by)
    if len(it) == 4:
        return (it[0], it[1] + by) + tuple(it[2:])
    return (it[0], it[1] + by, it[2] + by) + tuple(it[3:])


# --------------------------------------------------------------------------
# the shapes of the letters
# --------------------------------------------------------------------------

COUNTS = 0.15      # share of the votes that makes a letter one to consider
DOUBT = 0.4        # the second letter has this share: is it the right one?
CLEARLY = 3        # so much more must its words be worth: a word of five
#                    letters, or three of three, that is one with it only
SHAPES = 600       # kept for one program: a few fonts in a few sizes
UNREAD = "\u02c0"  # stands for a letter that could not be read

Mark = collections.namedtuple("Mark", "x0 x1 key")
# one connected piece of ink, usually a letter: from where to where, and its
# shape, which is the same for every "e" of a font; in a pixel font it is
# counted in the font's own pixels, so that it is the same in every size


def marks_of(gray, grid=None):
    """[Mark] of a line that is dark on white, from left to right."""
    import numpy as np
    ink, size = (grid.ink, grid.size) if grid else (gray < 128, 1)
    parent, rows, last = [], [], []

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edge = np.zeros((ink.shape[0], ink.shape[1] + 2), dtype=np.int8)
    edge[:, 1:-1] = ink
    turns = np.argwhere(np.diff(edge)).tolist()
    now, at = [], -5
    for (y, s), (_, e) in zip(turns[::2], turns[1::2]):
        if y != at:
            last, now, at = now if y == at + 1 else [], [], y
        mine = None
        for a, b, i in last:
            if a <= e and b >= s:  # corners that touch are one letter
                r = root(i)
                if mine is None:
                    mine = r
                elif r != mine:
                    parent[r] = mine
        if mine is None:
            mine = len(parent)
            parent.append(mine)
        now.append((s, e, mine))
        rows.append((y, s, e, mine))
    parts = {}
    for y, s, e, i in rows:
        parts.setdefault(root(i), []).append((y, s, e))
    letters = []
    for x0, x1, runs in sorted(((min(r[1] for r in p), max(r[2] for r in p), p)
                                for p in parts.values()),
                               key=lambda b: b[:2]):
        for a in letters[-3:]:  # the dot of an i, the halves of a colon
            if min(x1, a[1]) - max(x0, a[0]) > 0.5 * min(x1 - x0,
                                                         a[1] - a[0]):
                a[0], a[1] = min(x0, a[0]), max(x1, a[1])
                a[2] = a[2] + runs
                break
        else:
            letters.append([x0, x1, runs])
    out = []
    for x0, x1, runs in letters:
        top, end = min(r[0] for r in runs), max(r[0] for r in runs) + 1
        shape = np.zeros((end - top, x1 - x0), dtype=bool)
        for y, s, e in runs:
            shape[y - top, s - x0:e - x0] = True
        key = "%s%dx%d:%s" % ("" if size > 1 else "=", x1 - x0, end - top,
                              np.packbits(shape).tobytes().hex())
        if size > 1:
            out.append(Mark(grid.xs[x0], grid.xs[x1 - 1] + size, key))
        else:
            out.append(Mark(float(x0), float(x1), key))
    return out


def words_of(marks):
    """The marks of each word: a gap between words is clearly wider than one
    between letters."""
    if not marks:
        return []
    gaps = [max(0.0, b.x0 - a.x1) for a, b in zip(marks, marks[1:])]
    out = [[marks[0]]]
    if gaps:
        usual = sorted(gaps)[len(gaps) // 3]
        width = sorted(m.x1 - m.x0 for m in marks)[len(marks) // 2]
        limit = max(1.9 * usual, usual + 0.28 * width, 1.5)
        for gap, mark in zip(gaps, marks[1:]):
            if gap > limit:
                out.append([])
            out[-1].append(mark)
    return out


class Lettering:
    """What the shapes in a program's text have been read as. A letter that
    Tesseract takes for another one in one word is right in the next: over a
    whole window the right one gets the most votes."""

    def __init__(self):
        self.votes = {}  # shape: {letter: weight}
        self.alone = {}  # shape: {kind of letter: share}, read by itself
        self.settled = {}  # the shares() of shapes that the words decided
        self.taught = {}  # shape: letter, shown by a click at a position
        self.labels = []  # [(words, look)] shown so, but not letter by letter
        self.outlined = False  # have most letters an outline?
        self.drawn = False     # are they made of larger pixels?
        self.no_sizes = []  # of font pixels, that turned out to be none

    @classmethod
    def load(cls, path):
        """What was learned of a program before; a new one when nothing."""
        self = cls()
        if not path:
            return self
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            for key, votes in saved["votes"].items():
                shape_of(key)
                # what is read from now on counts for more
                least = max(1.0, sum(votes.values()) / 3.0)
                self.votes[key] = {str(c): float(n) / least
                                   for c, n in votes.items()}
            self.taught = {str(k): str(c) for k, c in saved["taught"].items()}
            self.settled = {str(k): {str(c): float(n) for c, n in v.items()}
                            for k, v in saved["settled"].items()}
            self.outlined = bool(saved["outlined"])
            self.drawn = bool(saved.get("drawn"))
            self.no_sizes = [float(v) for v in saved["no_sizes"]]
            self.labels = [(str(words), qh_labels.unpacked(*look))
                           for words, *look in saved.get("labels", ())]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return cls()
        return self

    def save(self, path):
        """Keep the shapes that were seen most often, and all that a click
        showed."""
        often = sorted(self.votes, key=lambda k: (
            k not in self.taught, -sum(self.votes[k].values())))
        keep = [k for k in often if k in self.taught or k[0] != "=" or
                sum(self.votes[k].values()) > 1.5][:SHAPES]
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        new = "%s.%d" % (path, os.getpid())
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                               0o600), "w", encoding="utf-8") as f:
            json.dump({
                "votes": {k: {c: round(n, 2) for c, n in self.votes[k].items()}
                          for k in keep},
                "taught": self.taught, "outlined": self.outlined,
                "drawn": self.drawn,
                "settled": {k: v for k, v in self.settled.items()
                            if k in keep},
                "labels": [(words,) + qh_labels.packed(look)
                           for words, look in self.labels],
                "no_sizes": self.no_sizes[-20:]}, f, ensure_ascii=False)
        os.replace(new, path)

    def add(self, marks, symbols, weight=1.0):
        """Count one reading of a line. symbols: [(letter, x0, x1, confidence,
        starts a word?, [(other letter, confidence)])], x as in the marks."""
        for word in by_word(symbols):
            own = under(marks, word)
            sure = 1.0
            if len(own) == len(word):
                pairs = zip(word, own)
            elif 0 < len(own) <= len(word) + 1:
                # a letter too many or too few: by place, and weaker
                sure = 0.3
                pairs = [(s, min(own, key=lambda m: abs(
                    m.x0 + m.x1 - s[1] - s[2]))) for s in word]
            else:
                continue
            for (letter, _, _, conf, _, others), mark in pairs:
                got = self.votes.setdefault(mark.key, {})
                got[letter] = got.get(letter, 0) + weight * sure * conf / 100
                for other, conf in others:
                    if other != letter and conf > 5:
                        got[other] = got.get(other, 0) + \
                            0.5 * weight * sure * conf / 100

    def letter(self, key):
        """What this shape was read as most; None when it never was. Of
        letters that nobody can tell apart (I, l, 1) the best one stands for
        all of them."""
        if key in self.taught:
            return self.taught[key]
        votes = self.votes.get(key)
        if not votes:
            return None
        total = self.shares(key)
        best = max(total, key=total.get)
        return max((x for x in votes if kind(x) == best), key=votes.get,
                   default=best)

    def teach(self, words, run, lines, engine):
        """Somebody saw that these marks (a list for each word) say `words`.
        True when their shapes were learned; False when that does not fit
        what these shapes are everywhere else: then the wrong thing was
        clicked, or the words are not quite those on it."""
        said = {}
        for word, marks in zip(words, run):
            for c, mark in zip(word, marks):
                if c.isalnum() and kind(said.setdefault(mark.key, c)) != \
                        kind(c):
                    return False  # one shape cannot be two letters
        self.settle(lines, engine)
        known = {key: self.shares(key) for key in said}
        if 2 * sum(own.get(kind(said[key]), 0) >= LEAST
                   for key, own in known.items()) < len(said):
            return False
        every = whole_words(lines)
        top = {key: max(own, key=own.get) for word in every for key in word
               for own in [self.shares(key)] if own}
        top.update({key: kind(c) for key, c in said.items()})
        for key, own in known.items():
            now = kind(said[key])
            if own and own.get(now, 0) < 1:
                was = max(own, key=own.get)
                worth = words_with(key, (was, now), every, top, engine)
                if key in self.taught or worth[was] >= worth[now] + CLEARLY:
                    return False
        self.taught.update(said)
        return True

    def show(self, words, look):
        """Somebody saw that this label says `words`."""
        self.labels = [(w, a) for w, a in self.labels
                       if qh_labels.differs(a, look) > qh_labels.SAME
                       ][1 - qh_labels.LABELS:]
        self.labels.append((words, look))

    def label(self, ink, wanted):
        """(one of these labels, x0, x1) in this line, known by its look, or
        None."""
        known = [(w, a) for w, a in self.labels
                 if any(kinds(w) == kinds(v) for v in wanted)]
        best = qh_labels.SAME, None
        for x0, x1 in qh_labels.parts(ink) if known else ():
            for words, a in known:
                if abs(x1 - x0 - a.shape[1]) <= 2:
                    off = qh_labels.differs(
                        a, qh_labels.look_of(ink[:, x0:x1]))
                    if off <= best[0]:
                        best = off, (words, x0, x1)
        return best[1]

    def words(self, line):
        """The words of a Line, each letter as its shape is read elsewhere
        in this program too; a word that does not fall into as many shapes as
        letters stays as it was read."""
        out, rest = [], list(line.marks) if line.size > 1 else []
        for (text, x, w, conf), own in zip(line.words, by_word(line.letters)):
            marks = under(line.marks, own)
            rest = [m for m in rest if m not in marks]
            if len(marks) == len(own):
                better = "".join(self.letter(m.key) or s[0]
                                 for m, s in zip(marks, own))
                if kinds(better) != kinds(text):
                    text, conf = better, min(conf, 80)
            elif line.size > 1 and len(marks) > len(own) + 1:
                out += self.spelled(marks, min(conf, 60))
                continue
            out.append((text, x, w, conf))
        if rest and out:
            # a part of it was not read at all: "Reset all" is no "Reset"
            tall = sorted(height_of(m.key) for m in line.marks)[
                len(line.marks) // 2]
            out = sorted(out + self.spelled([
                m for m in rest if 0.6 * tall <= height_of(m.key) <=
                1.5 * tall and width_of(m.key) <= 2 * tall], 0),
                key=lambda w: w[1])
        return out

    def spelled(self, marks, conf):
        """The words of these marks, letter by letter."""
        return [("".join(self.letter(m.key) or UNREAD for m in part),
                 int(part[0].x0), int(part[-1].x1 - part[0].x0), conf)
                for part in words_of(marks)]

    def settle(self, lines, engine):
        """A shape that was read as "a" most of the time and as "e" less
        often is an "e" when that makes words of the window's words: "Red",
        "Use", "Sell" and "Shield", not "Rad", "Usa", "Sall" and "Shiald"."""
        words = whole_words(lines)
        for key in {key for word in words for key in word}:
            self.settled.pop(key, None)
        shares = {key: self.shares(key) for word in words for key in word}
        for key, own in shares.items():
            if key not in self.taught and not is_bar(key) and \
                    sorted(own.values())[-2:-1] > [DOUBT]:
                # it is read as this and that: by itself it may be clear
                alone = self.by_itself(key, engine)
                shares[key] = {k: max(own.get(k, 0), 0.5 * alone.get(k, 0))
                               for k in {**own, **alone}}
        top = {key: max(own, key=own.get) for key, own in shares.items()
               if own}
        for key in list(shares) * 2:
            own = shares[key]
            some = [k for k, n in own.items() if n >= COUNTS and k.isalpha()]
            if len(some) < 2:
                continue
            worth = dict.fromkeys(own, 0)
            worth.update(words_with(key, some, words, top, engine))
            best = max(some, key=lambda k: own[k] * 3.0 ** worth[k])
            if worth[best] >= worth[top[key]] + CLEARLY:
                most = own[best] * 3.0 ** worth[best]
                self.settled[key] = own = {
                    k: n * 3.0 ** worth[k] / most for k, n in own.items()}
                shares[key], top[key] = own, best

    def by_itself(self, key, engine):
        """{kind of letter: share} of a shape without a word around it."""
        if key not in self.alone:
            self.alone[key] = read_alone(engine, key)
        return self.alone[key]

    def shares(self, key):
        """{kind of letter: its votes, as a share of the best one's}."""
        if key in self.taught:
            return {kind(self.taught[key]): 1.0}
        if key in self.settled:
            return self.settled[key]
        total = collections.Counter()
        for letter, n in self.votes.get(key, {}).items():
            total[kind(letter)] += n
        if not total and is_bar(key):
            return {"l": 1.0}
        most = max(total.values(), default=1)
        return {k: n / most for k, n in total.items()}


def whole_words(lines):
    """The words of these lines that tell something about their letters, as
    tuples of shapes."""
    return {tuple(m.key for m in part) for line in lines
            for part in words_of(line.marks) if len(part) > 2}


def words_with(key, letters, words, top, engine):
    """{letter: how much is a word of the language when `key` is that one}.
    top: {shape: letter} for the others; a long word counts for more."""
    worth = dict.fromkeys(letters, 0)
    for word in words:
        if key in word and all(x == key or top.get(x, "").isalpha()
                               for x in word):
            for k in letters:
                if a_word("".join(k if x == key else top[x] for x in word),
                          engine):
                    worth[k] += len(word) - 2
    return worth


def shape_of(key):
    """The bitmap of a Mark's key, as rows of 0 and 1."""
    import numpy as np
    size, bits = key.lstrip("=").split(":")
    w, h = (int(v) for v in size.split("x"))
    return np.unpackbits(np.frombuffer(bytes.fromhex(bits), np.uint8))[
        :w * h].reshape(h, w)


def width_of(key):
    return int(key.lstrip("=").split("x")[0])


def height_of(key):
    return int(key.split(":")[0].split("x")[1])


def is_bar(key):
    """A plain upright stroke: I, l or 1, but no reader sees a word in it."""
    shape = shape_of(key)
    return shape.shape[0] >= 2.2 * shape.shape[1] and bool(shape.all())


def by_word(symbols):
    """Engine.letters(), a list for each word."""
    words = []
    for s in symbols:
        if s[4] or not words:
            words.append([])
        words[-1].append(s)
    return words


def under(marks, word):
    """The marks where the letters of a word were read."""
    if not word:
        return []
    left, right = word[0][1], word[-1][2]
    room = 0.3 * (right - left) / len(word)
    return [m for m in marks
            if left - room <= (m.x0 + m.x1) / 2 <= right + room]


def kind(letter):
    """One sign for the letters that look the same in most fonts."""
    letter = letter.casefold()
    return "l" if letter in "il1|" else "o" if letter == "0" else letter


def kinds(text):
    return "".join(map(kind, text))


# --------------------------------------------------------------------------
# is this the word that is looked for?
# --------------------------------------------------------------------------

LEAST = 0.05     # share of the votes that a letter needs to count at all...
FAIR = 0.4       # ...and to count against a letter that was read more often
RIVAL = 0.6      # another word this likely, and the label could be either


def read_alone(engine, key):
    """{kind of letter: share} of a shape read three times in a row: with
    "lll" no word pulls the reading to another letter."""
    import numpy as np
    from PIL import Image, ImageFilter
    shape = shape_of(key)
    h, w = shape.shape
    total, zoom = collections.Counter(), 34.0 / h
    for gap in (2, 4):
        line = np.zeros((h + 6, 3 * w + 2 * gap + 6), np.uint8)
        for i in range(3):
            line[3:3 + h, 3 + i * (w + gap):3 + i * (w + gap) + w] = shape
        big = Image.fromarray(255 - 255 * line).resize(
            [max(1, int(round(v * zoom))) for v in line.shape[::-1]],
            Image.NEAREST if zoom >= 1 else Image.BICUBIC)
        for letter, _, _, conf, _, others in engine.letters(np.asarray(
                big.filter(ImageFilter.GaussianBlur(0.4 * max(zoom, 1))))):
            total[kind(letter)] += conf / 100
            for other, c in others:
                if other != letter:
                    total[kind(other)] += 0.5 * c / 100
    most = max(total.values(), default=1)
    return {k: n / most for k, n in total.items()}


def can_be(word, marks, lettering, engine):
    """Do these shapes say `word`, one for each of its characters? Yes when
    each was read as that letter most often. When some were not, each of
    those must have been read as it at least sometimes, or be read as it
    alone, and there must be no other word that fits about as well: then
    nobody can tell which of the two it is. Digits must be sure."""
    pairs = [(kind(c), m.key, c) for c, m in zip(word, marks) if c.isalnum()]
    shares = {key: lettering.shares(key) for _, key, _ in pairs}
    letter, weak = {}, []
    for k, key, c in pairs:
        if letter.setdefault(key, k) != k:
            return False  # one shape cannot be two letters
        if shares[key].get(k, 0) < 1:
            if c.isdigit():
                return False
            weak.append(key)
    if not weak:
        return True
    if len(set(weak)) > max(1, len(shares) // 2):
        return False
    sure = True
    for key in set(weak):
        alone, k = lettering.by_itself(key, engine), letter[key]
        if alone.get(k, 0) < 1:
            if shares[key].get(k, 0) < LEAST:
                return False
            sure = sure and shares[key].get(k, 0) >= FAIR
        shares[key] = {x: shares[key].get(x, 0) + alone.get(x, 0)
                       for x in set(shares[key]) | set(alone)}
    keys = [key for _, key, _ in pairs]
    own = 1.0
    for key in keys:
        own *= shares[key][letter[key]]
    # the likeliest words that these shapes can be
    likely = [(1.0, {})]
    for key in letter:
        likely = sorted(((n * v ** keys.count(key), dict(said, **{key: k}))
                         for n, said in likely
                         for k, v in shares[key].items()
                         if v > 0.02 and k.isalpha()),
                        key=lambda x: -x[0])[:400]
    for n, said in likely:
        if n < RIVAL * own:
            break
        if said != letter and (n > own and not sure or
                               a_word("".join(map(said.get, keys)), engine)):
            return False
    return True


def a_word(text, engine):
    """Is this, written in kind()s, a word of the language?"""
    spelled = [""]
    for c in text:
        spelled = [t + x for t in spelled[:16]
                   for x in (("l", "i") if c == "l" else c)]
    return any(engine.valid(t) or engine.valid(t.capitalize())
               for t in spelled)


def runs_for(words, line):
    """[marks for each of the words]: where in a Line the words may be, going
    by the number of their letters."""
    marks, out = line.marks, []
    tall = max((height_of(m.key) for m in marks), default=0)

    def trimmed(part):
        """Without the dots, commas and hyphens at the ends."""
        small = [height_of(m.key) < 0.36 * tall for m in part]
        while part and small[-1]:
            part, small = part[:-1], small[:-1]
        while part and small[0]:
            part, small = part[1:], small[1:]
        return part
    bare = ["".join(c for c in w if c.isalnum()) for w in words]
    splits = [words_of(marks)]
    if line.letters:
        read = [under(marks, w) for w in by_word(line.letters)]
        if sum(map(len, read)) == len(marks) and read != splits[0]:
            splits.append(read)
    if len(words) > 1 and len(marks) == sum(map(len, words)):
        whole, at = [], 0
        for w in words:
            whole.append(marks[at:at + len(w)])
            at += len(w)
        splits.append(whole)
    elif len(words) == 1:
        splits.append([marks])
    for parts in splits:
        for i in range(len(parts) - len(words) + 1):
            run = parts[i:i + len(words)]
            for chars, cut in ((words, run), (bare, list(map(trimmed, run)))):
                if all(len(c) == len(m) and m for c, m in zip(chars, cut)):
                    if (chars, cut) not in out:
                        out.append((chars, cut))
                    break
    return out


def look_for(engine, labels, lines, lettering):
    """{number of the line: its words} for the lines that show one of the
    labels after all."""
    found = {}
    lettering.settle([line for line in lines if line.marks], engine)
    for label in labels:
        words = label.split()
        for n, line in enumerate(lines):
            if not line.marks:
                continue
            for chars, run in runs_for(words, line):
                if not all(can_be(c, m, lettering, engine)
                           for c, m in zip(chars, run)):
                    continue
                left, right = run[0][0].x0, run[-1][-1].x1
                said = found.get(n) or lettering.words(line)
                found[n] = [w for w in said if w[1] + w[2] / 2 < left] + [
                    (w, int(m[0].x0), max(1, int(m[-1].x1 - m[0].x0)), 90)
                    for w, m in zip(words, run)] + [
                    w for w in said if w[1] + w[2] / 2 > right]
                break
    return found


def taught_by(engine, lines, at, words, near, lettering):
    """[were the words learned?, those near it?] from a click at a point.
    lines: [(box, where its cut starts, Line)]; at: (x, y, the button around
    it or None); near: the words beside it, or None. The first is None when
    the letters there cannot be told apart."""
    x, y, button = at
    marked = [line for _, _, line in lines if line.marks]

    def spots(label):
        """[(box, marks for each word)] that may say it, by the number of its
        letters."""
        out = []
        for (_, y0, _, y1), left, line in lines:
            for chars, run in runs_for(label.split(), line) if line.marks \
                    else ():
                out.append(((left + run[0][0].x0, y0, left + run[-1][-1].x1,
                             y1), chars, run))
        return out

    def fits(chars, run):
        """The share of its letters that were read as those now and then."""
        pairs = {(kind(c), m.key) for word, marks in zip(chars, run)
                 for c, m in zip(word, marks)}
        return sum(lettering.shares(key).get(k, 0) >= LEAST
                   for k, key in pairs) / len(pairs)
    lettering.settle(marked, engine)
    here = [(b, chars, run) for b, chars, run in spots(words)
            if b[0] - 4 <= x <= b[2] + 4 and b[1] - 4 <= y <= b[3] + 4]
    if not here and button:
        here = [(b, chars, run) for b, chars, run in spots(words)
                if button[0] <= (b[0] + b[2]) / 2 <= button[2] and
                button[1] <= (b[1] + b[3]) / 2 <= button[3]]
    learned = lettering.teach(*here[0][1:], marked, engine) \
        if len(here) == 1 else None
    if not near:
        return [learned, None]
    row = here[0][0] if here else button or (x, y - 4, x, y + 4)
    tall = max(8, row[3] - row[1])
    beside = sorted(((fits(chars, run), chars, run)
                     for b, chars, run in spots(near)
                     if min(b[3], row[3]) - max(b[1], row[1]) >
                     0.4 * min(b[3] - b[1], tall) and
                     (b[2] <= row[0] or b[0] >= row[2])),
                    key=lambda f: -f[0])
    if not beside or beside[0][0] < 0.5 or \
            len(beside) > 1 and beside[1][0] > beside[0][0] - 0.25:
        return [learned, False]
    return [learned, lettering.teach(*beside[0][1:], marked, engine)]
