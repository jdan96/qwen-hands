"""The list that a text field opens while one types in it.

It covers what stands below the field, and a click planned for the next field
would pick a suggestion. Where it covers nothing, Qt and GTK still give the
first click beside it to nobody: that only closes the list. Either way the
text for the next field lands in the last one, and nobody notices. So before a
click this looks whether what was typed last has opened such a list, and
closes it. It compares pictures: a frame of its own that came up right at the
field, while the rest of the page did not move. Nothing about any program is
in here, and what a list offers is not kept.

A list may also open on a timer, or late in a busy program, just when the
click comes: then nothing was to be seen before it. So the end of what was
typed is read in its field before anything else is pressed. When it stands in
the field before instead, both are written again. Where the click got through
(GTK 4), the list of the field before stays open over the page, and only that
field can close it. Once this has happened, such a list is waited for.

The user may take the mouse in the middle of all that (qh_pause). What was
seen then does not count, and what was half written is written once more.
"""

import functools
import re
import unicodedata

import qh_pause
import qh_target
import qh_text

REACH = 40      # px at scale 1: the ground beside a field in which it begins
AROUND = 8      # px: so far a field in use may draw around itself
STEP = 12       # brightness step of an edge, when two pictures are compared
LINE = 7        # ...and of the side of a list, which may be pale
SOME = 60       # so many changed pixels at the field are worth a closer look
SOON_S = 0.05   # what a key brings up is on the screen by then: 10 to 45 ms
SHOWN_S = 0.25  # ...in Qt, GTK, Firefox, Chrome; on a busy computer by then
SLOW_S = 1.5    # ...and in a program that shows only the first letters so far
CLICK_S = 0.09  # a click before this comes sooner than a list on a timer...
TIMER_S = 0.2   # ...and is on the screen by then: 100 to 170 ms in GTK
LOOK_S = 0.028  # the last look before a click, up to the next frame, and it
LATE_S = 0.45   # what comes up later may also be a tip about the pointer
EXPECT_S = 1.0  # a list that has come up late before is waited for so long
GONE_S = 0.6    # a list that was closed has faded out by then
OLD_S = 60.0    # the picture from before is worth nothing after this
FRESH_S = 0.016  # one that shows no list is still true after this
EMPTIED = "%r did not keep what was typed when it was left: it may want a " \
    "choice from its list"


class Field:
    """The text field that was entered last: `was` is the picture of the
    screen from before, `box` its place in it, `pieces` the words that were
    there, `others` the fields that were filled in since."""

    def __init__(self, was, scale, box, pieces=(), others=()):
        self.was, self.scale, self.pieces = was, scale, pieces
        self.box = tuple(int(v) for v in box)
        self.others = tuple(others)
        self.beside = ()   # the boxes of all those that were typed in lately
        self.text, self.at, self.count = "", 0.0, None
        self.fine = None  # how its ground looked when no list was there
        self.glance = None  # the last picture of it
        self.shows = None  # does what was typed stand in it? Not looked yet
        self.covered = False  # ...or does something lie over it?
        self.took = 0.0    # so long it was waited for
        self.proof = None  # how it looked then
        self.name, self.last = None, None  # the field before it
        self.away = False  # has the keyboard gone to another one?
        self.both = False  # see astray()
        self.lost = False  # it could not be put right
        self.again = None  # this text is still to be written into it
        self.waited = float  # () -> seconds that the user had the mouse since


class Offer:
    """An open list: its place in the picture, its rows, whether they have to
    do with what was typed, and the Field it belongs to."""

    def __init__(self, box, rows, says, side="below", field=None):
        self.box, self.rows, self.says, self.side = box, rows, says, side
        self.field = field


# -- what was entered --------------------------------------------------------

def enter(f, ctx, box, was=None, scale=None, name=None):
    """A click has given the keyboard to the field at `box` of the picture
    `was`, else of the one that was read last. f: the qh_target.Finder."""
    if was is None:
        if not f.read_from:
            f.entered = None
            return
        was, scale = f.read_from[0], f.whole[1]
        box = [v * scale for v in box]
    if f.tidy is not None and f.tidy.shape == was.shape:
        was = f.tidy
    f.tidy = None
    last, others = f.entered, ()
    near = last is not None and f.leaving is last
    if last is not None and last.box == tuple(int(v) for v in box):
        last = last.last  # once more the same: the pause cut it short
    if last is not None and last.was is was:  # it knows nothing of that text
        others = last.others + (last.box,)
    f.entered = Field(was, scale, box, tuple(f.pieces), others)
    f.entered.name = name
    if last is not None:
        f.entered.beside = last.beside[-7:] + (last.box,)
        # with another click in between it is that one its list has taken
        f.entered.last = last if near else None
        last.last, last.away = None, True
    f.leaving = None
    typed(f, ctx, "")


def typed(f, ctx, text):
    """...and this was typed into it, after what it had got before."""
    if f is not None and f.entered is not None:
        f.entered.text, f.entered.at = f.entered.text + str(text), f.clock()
        f.entered.count, f.entered.lost = ctx.get("_out", 0), False
        f.entered.shows = f.entered.proof = None
        f.entered.waited = qh_pause.clock(ctx)


def in_time(f, ctx, glide_s):
    """How long the pointer takes to the next click: a little less than
    glide_s where that click then comes sooner than a list on a timer."""
    field = valid(f, ctx)
    left = field.at + CLICK_S - LOOK_S - f.clock() if field and field.text \
        else 0
    return left if glide_s / 2 <= left < glide_s else glide_s


def leave(f, ctx):
    """A click is about to go down."""
    f.leaving, f.tidy = valid(f, ctx), None


def valid(f, ctx):
    """The field, when nothing was pressed since something was typed in it."""
    field = f.entered if f is not None else None
    if field is None or field.count != ctx.get("_out", 0) or \
            f.clock() - field.at - field.waited() > OLD_S:
        return None
    return field


def half_written(f):
    """Is there a field whose text is still to be written once more?"""
    return any(one and one.again for one in (
        f.entered, f.entered and f.entered.last))


def steady(look):
    """look(f, ctx, ...), which notes what it sees of a valid() field; or
    Paused, and nothing is noted, when the user took the mouse meanwhile."""
    @functools.wraps(look)
    def run(f, ctx, *args, **more):
        field = valid(f, ctx)
        if field is None:
            return None
        was = [(one, dict(vars(one))) for one in (field, field.last) if one]
        try:
            return qh_pause.steady(ctx, lambda: look(f, ctx, *args, **more))
        except BaseException:
            for one, before in was:
                vars(one).update(before)
            raise
    return run


def aside(do):
    """do(hands, ctx, f, ...): what it presses is not what the step itself is
    for. qh_pause must not take it for that, when it looks what is left, and
    no key of it waits for the check that it is a part of."""
    @functools.wraps(do)
    def run(hands, ctx, f, *args):
        sent, within = ctx.get("_sent"), ctx.get("_aside")
        ctx["_aside"] = True
        try:
            return do(hands, ctx, f, *args)
        finally:
            ctx["_sent"], ctx["_aside"] = sent, within
            if f.entered:  # also when it was cut short: look again then
                f.entered.count = ctx.get("_out", 0)
    return run


# -- what the pictures say ----------------------------------------------------

def _wide(mask, n):
    """`mask` grown by n pixels to all sides."""
    out = mask.copy()
    for _ in range(n):
        more = out.copy()
        more[1:] |= out[:-1]
        more[:-1] |= out[1:]
        out = more.copy()
        out[:, 1:] |= more[:, :-1]
        out[:, :-1] |= more[:, 1:]
    return out


class _Lines:
    """How far each pixel of a picture is from its neighbours."""

    def __init__(self, rgb):
        import numpy as np
        a = rgb.astype(np.int16)
        self.across = np.zeros(a.shape[:2], np.int16)
        self.down = self.across.copy()
        if min(a.shape[:2]) > 1:
            self.across[:, :-1] = abs(a[:, 1:] - a[:, :-1]).max(axis=2)
            self.down[:-1] = abs(a[1:] - a[:-1]).max(axis=2)

    def edges(self):
        return (self.across >= STEP) | (self.down >= STEP)


def _without(mask, field, x, y, around=AROUND, but=()):
    """`mask`, which begins at x, y of the picture, without the field itself
    and those that were filled in since."""
    far = int(around * field.scale)
    for bx, by, bw, bh in (field.box,) + field.others + but:
        mask[max(0, by - far - y):max(0, by + bh + far - y),
             max(0, bx - far - x):max(0, bx + bw + far - x)] = False
    return mask


def _ground(field):
    """(x, y, w, h) on the screen: the field and what is right at it."""
    s, (x, y, w, h) = field.scale, field.box
    # whole numbers of picture pixels, also at a scale of 1.25
    left = max(0, int((x - 4 * s) / s)) // 4 * 4
    top = max(0, int((y - REACH * s) / s)) // 4 * 4
    return left, top, int(min(w / s, 480)) + 12, int(h / s) + 2 * REACH + 4


class Glance:
    """One picture for all questions, as each waits for the next frame of the
    screen: of the ground at the field and at the one before."""

    def __init__(self, f, field, full=None):
        self.scale, self.x, self.y, self.now = field.scale, 0, 0, full
        if full is None:
            some = [_ground(one) for one in (field, field.last) if one]
            x, y = (min(r[i] for r in some) for i in (0, 1))
            w, h = (max(r[i] + r[i + 2] for r in some) for i in (0, 1))
            self.x, self.y = int(round(x * self.scale)), int(
                round(y * self.scale))
            self.now = f.grab([x, y, w - x, h - y])[0]
        self.at = f.clock()

    def of(self, field, x, y, w, h):
        """This part of the screen as it was before the field was entered, and
        now, and where it begins in the picture."""
        s = self.scale
        x, y, w, h = int(round(x * s)), int(round(y * s)), int(w * s), int(
            h * s)
        now = self.now[max(0, y - self.y):max(0, y - self.y + h),
                       max(0, x - self.x):max(0, x - self.x + w)]
        was = field.was[y:y + now.shape[0], x:x + now.shape[1]]
        return was, now[:was.shape[0], :was.shape[1]], x, y


def stirred(f, field, seen=None, but=()):
    """What has come up right at the field since something was typed in it:
    "below" or "above", or None. seen: a Glance; but: boxes to leave out."""
    import numpy as np
    s, (bx, by, bw, bh) = field.scale, field.box
    was, now, x, y = (seen or Glance(f, field)).of(field, *_ground(field))
    if now.size == 0:
        return None
    for old, least in ((was, STEP), (field.fine, 24)):
        if old is not None and old.shape == now.shape and _without(
                (abs(old.astype(np.int16) - now) >= least).any(axis=2),
                field, x, y, but=but).sum() < SOME * s * s:
            return None
    a, b = _Lines(was).edges(), _Lines(now).edges()
    new = _without((a & ~_wide(b, 2)) | (b & ~_wide(a, 2)), field, x, y,
                   but=but)
    middle, field.seen = by + bh // 2 - y, now
    for side, part in (("below", new[middle:]), ("above", new[:middle])):
        if part.sum() >= SOME * s * s:
            return side
    return None


def restless(f, field, seen):
    """...or at the field before it: [(field, side)]."""
    out, last = [(field, stirred(f, field, seen))], field.last
    if last and last.text:  # its list may lie over this field
        out.append((last, stirred(f, last, seen,
                                  (field.box,) if field.shows else ())))
    return [(one, side) for one, side in out if side]


def _runs(mask, least, gap):
    """[(row, first, last)] of the long lines in a mask."""
    import numpy as np
    out = []
    for y in np.flatnonzero(mask.sum(axis=1) >= 0.8 * least):
        xs = np.flatnonzero(mask[y])
        cut = np.flatnonzero(np.diff(xs) > gap)
        for a, b in zip([0] + (cut + 1).tolist(),
                        cut.tolist() + [len(xs) - 1]):
            if xs[b] - xs[a] >= least and b - a + 1 >= 0.8 * (xs[b] - xs[a]):
                out.append((int(y), int(xs[a]), int(xs[b])))
    return out


def _frame(old, new, s, left, width):
    """(x0, x1, y1) of a frame that begins at the top of these _Lines, or a
    ground of its own, and was not there before; or None. left, width: where
    the field is."""
    near, best = int(16 * s), None
    lines, before = new.down >= LINE, _wide(old.down >= LINE, 1)
    lines[:int(near + 6 * s)] = False
    sides = new.across >= LINE
    sides[:, 1:] |= sides[:, :-1].copy()  # one may be drawn across two pixels
    for row, a, b in _runs(lines, 56 * s, 6 * s):
        if a > left + max(width, 200 * s) or b < left or \
                before[row, a:b + 1].mean() > 0.4:
            continue
        ends = []
        for lo, hi in ((a - 26 * s, a + 5 * s), (b - 5 * s, b + 26 * s)):
            lo, hi = max(0, int(lo)), min(sides.shape[1], int(hi) + 1)
            # its corners may be round
            side = sides[near:max(near + 1, int(row - (row - near) // 5)),
                         lo:hi].mean(axis=0)
            if side.max() >= 0.55:
                ends.append(lo + int(side.argmax()))
        if len(ends) == 2 and ends[1] - ends[0] >= 56 * s and (
                best is None or row > best[2] and all(
                    abs(p - q) < 12 * s for p, q in zip(ends, best))):
            best = ends[0], ends[1], row + 1
    return best


def _patch(differ, s):
    """(x0, y0, x1, y1) of what has changed from the top of this mask on,
    over gaps as between two rows of a list; or None."""
    import numpy as np
    cell = max(4, int(8 * s))
    h, w = (v // cell * cell for v in differ.shape)
    if not h or not w:
        return None
    cells = differ[:h, :w].reshape(h // cell, cell, w // cell, cell).any(
        axis=(1, 3))
    near = cells.copy()
    for n, axis in ((2, 0), (3, 1)):  # up to 32 px down, 48 px across
        for _ in range(n):
            more = near.copy()
            if axis:
                more[:, 1:] |= near[:, :-1]
                more[:, :-1] |= near[:, 1:]
            else:
                more[1:] |= near[:-1]
                more[:-1] |= near[1:]
            near = more
    seeds = np.zeros_like(cells)
    seeds[:int(REACH * s) // cell + 1] = True
    got = qh_target.grown_from(near, seeds & cells) & cells
    if not got.any():
        return None
    rows, cols = np.nonzero(got)
    return (int(cols.min()) * cell, int(rows.min()) * cell,
            (int(cols.max()) + 1) * cell, (int(rows.max()) + 1) * cell)


def _moved(gone, new, s):
    """Has all that is gone from its place come up again further on?"""
    import numpy as np
    ys, xs = np.nonzero(gone)
    step = max(1, len(ys) // 1500)
    ys, xs, new = ys[::step], xs[::step], _wide(new, 1)
    for far in range(int(4 * s), int(160 * s)):
        at = ys + far
        inside = at < new.shape[0]
        if inside.mean() < 0.4:
            break
        if new[at[inside], xs[inside]].mean() >= 0.9:
            return True
    return False


def opened(was, now, field, side="below"):
    """The place (x0, y0, x1, y1) of what has come up at that side of the
    field and lies on top of the page; None when it is only another text
    there, or when the page has made room for it."""
    import numpy as np
    s = field.scale
    x, y, w, h = field.box
    x0 = max(0, int(x - 260 * s))
    x1 = min(now.shape[1], int(x + max(w, 640 * s) + 100 * s))
    y0, y1 = (y + h, min(now.shape[0], int(y + h + 460 * s))) \
        if side == "below" else (max(0, int(y - 460 * s)), y)
    a, b = was[y0:y1, x0:x1], now[y0:y1, x0:x1]
    if b.shape[0] < 20 * s or a.shape != b.shape:
        return None
    # (what a field in use draws around itself hides no line)
    others, close_by = (_without(np.ones(b.shape[:2], bool), field, x0, y0, n)
                        for n in (AROUND, 3))
    if side == "above":  # upside down it is the same question
        a, b, others, close_by = (
            v[::-1] for v in (a, b, others, close_by))
    old, new = _Lines(a), _Lines(b)
    found = _frame(old, new, s, x - x0, w)
    if found:
        box = found[0], 0, found[1], found[2]
    else:
        box = _patch((abs(a.astype(np.int16) - b) > 10).any(axis=2) & others,
                     s)
    if box is None:
        return None
    rest = old.edges() & others
    gone = rest & ~_wide(new.edges(), 2)
    if not found:  # does it hide more than letters: the side of a field?
        hidden = (old.down >= STEP) & ~_wide(new.down >= STEP, 2) & close_by
        if not _runs(hidden[:box[3], box[0]:box[2]], 40 * s, 3 * s):
            return None
    # all that is not under it must stand where it stood
    r, away = int(6 * s), gone.copy()
    for part in (rest, away):
        part[max(0, box[1] - r):box[3] + r, max(0, box[0] - r):box[2] + r] = \
            False
    if rest.sum() >= SOME * s:
        if away.sum() > 0.4 * rest.sum():
            return None
    elif gone.sum() >= SOME * s and _moved(
            gone, new.edges() & ~_wide(old.edges(), 1), s):
        return None
    top, bottom = (y0 + box[1], y0 + box[3]) if side == "below" else (
        y1 - box[3], y1 - box[1])
    return x0 + box[0], top, x0 + box[2], bottom


def _words(text):
    return [w for w in (qh_text.seen_as(w) for w in re.findall(
        r"\w+", str(text))) if w]


def about(text, rows):
    """Do these rows have to do with what was typed: does a word in them
    begin like one of it?"""
    typed_ = [w[:4] for w in _words(text) if len(w) > 2] or _words(text)[:1]
    return any(w.startswith(t) for p in rows for w in _words(p.text)
               for t in typed_)


def offer(f, field, side="below"):
    """The Offer that stands open at the field, or None. Reads it: 50 ms."""
    now, scale = f.grab()
    if now.shape != field.was.shape:
        return None
    box = opened(field.was, now, field, side)
    if box is None:
        return None
    x0, y0, x1, y1 = box
    rows = [p._replace(x=p.x + x0, y=p.y + y0, words=tuple(
        (t, x + x0, w) for t, x, w in p.words))
        for p in f.reader.read(now[y0:y1, x0:x1], scale, f.stopped)]
    rows.sort(key=lambda p: (p.y, p.x))
    return Offer(box, rows, about(field.text, rows), side, field) \
        if rows else None


def sides(was, now, s):
    """How many of the upper and the lower side of a field still show, 3 px
    inside these pictures? A list may lie over it, or right at one of them.
    What the field draws around itself when it is used changes their colour."""
    if was.shape != now.shape:
        return 0
    n, a = int(8 * s), _Lines(was).edges()
    b = _wide(_Lines(now).edges(), 2)
    return sum(p.sum() < 12 or (p & q).sum() >= 0.5 * p.sum()
               for p, q in ((a[:n], b[:n]), (a[-n:], b[-n:])))


# -- did it arrive? -----------------------------------------------------------

def _inner(field):
    """(x, y, w, h) on the screen: the field, 3 px more to each side."""
    s, (x, y, w, h) = field.scale, field.box
    x, y, w, h = (max(0, int(v / s)) for v in (x, y, min(w, 470 * s), h))
    return max(0, x - 3), max(0, y - 3), w + 6, h + 6


def _bare(rgb, s):
    """...and without its sides again."""
    cut = int(7 * s)
    return rgb[cut:-cut, cut:-cut]


# how wide letters are in a usual font; the others are 1.11 of a small one
WIDE = {c: w for w, some in (
    (0.5, "ijlI .,:;'!|"), (0.65, "ft()-/"), (0.75, "rJ"), (0.95, "csz_?"),
    (1.02, "kvxyL1"), (1.2, "ABEKPRVXYZ+#"), (1.42, "CDGHNOQU&"), (1.5, "w"),
    (1.7, "mM"), (1.85, "W@")) for c in some}


def _letters(text):
    """How wide a text is, in letters."""
    return sum(WIDE.get(c, 1.11) for c in unicodedata.normalize("NFD", text)
               if not unicodedata.combining(c))


def _written(f, was, now, field):
    """(the last two words in this picture of a field, up to the word that is
    new; how many dots stand there, if they are dots, many when they fill the
    field). A sign at its right end may be among the words. All that was
    typed, unread, when new signs are there as wide as that must be: in seven
    fonts 97 % of the whole texts were, and 0.5 % with two letters missing.
    Reading takes 7 ms a word, and then the picture is old."""
    import numpy as np
    s, letters = field.scale, _letters(field.text.strip())
    a = now.astype(np.int16)
    if not a.size:
        return "", 0
    ground = np.median(a.reshape(-1, 3), axis=0)
    dark = abs(a - ground).max(axis=2) > 60
    ink = np.flatnonzero(dark.any(axis=0))
    new = np.flatnonzero((abs(a - was) > 40).any(axis=(0, 2)))
    if len(new):  # it may end as the text before it did
        end = np.searchsorted(ink, new[-1] + 2 * s, "right")
        far = np.flatnonzero(np.diff(ink[max(0, end - 1):]) > 10 * s)
        ink = ink[:max(0, end - 1) + 1 + far[0]] if len(far) else ink
    if not len(ink):
        return "", 0
    cut = np.flatnonzero(np.diff(ink) > 4 * s) + 1
    words = [(int(w[0]), int(w[-1])) for w in np.split(ink, cut)][-2:]
    now = now.copy()
    for x0, x1 in words:  # the caret is no letter
        for x in _caret(dark[:, x0:x1 + 1], s):
            now[:, x0 + x] = ground
            dark[:, x0 + x] = False
    end = np.flatnonzero(dark[:, :words[-1][1] + 1].any(axis=0))
    wide = int(end[-1] - ink[0]) + 1 if len(end) else 0
    x1 = int(words[-1][1] + 6 * s)
    x0 = max(0, int(max(words[0][0], x1 - 160 * s) - 5 * s))
    starts = ink[np.r_[0, np.flatnonzero(np.diff(ink) > 1) + 1]]
    step = float(np.median(np.diff(starts))) if len(starts) > 2 else 0
    signs = int(round((starts[-1] - starts[0]) / step)) + 1 if step \
        else len(starts)  # some may touch
    if ink[0] <= 14 * s and ink[-1] >= a.shape[1] - 14 * s:
        signs = 99  # there is no room for more of them
    fonts, font = vars(f).setdefault("fonts", {}), (s, int(field.box[3]))
    one = fonts.get(font, 0)  # letter
    if len(new) > 5 * s and 2 * len(starts) >= len(field.text.strip()) and \
            abs(wide - one * letters) <= one * (0.04 * letters + 0.35):
        return field.text, signs
    held = " ".join(p.text for p in f.reader.read(
        now[:, x0:x1], s, f.stopped))
    if letters >= 4 and signs != 99 and _ends(field.text, held):
        fonts[font] = wide / letters
    return held, signs


def _caret(word, s):
    """The columns of the caret at the end of this mask of a word: a line
    that is taller than all letters."""
    import numpy as np
    far = word.shape[1] - 1 - int(3 * s)
    rows = np.flatnonzero(word[:, :max(1, far + 1)].any(axis=1))
    out = []
    for x in range(word.shape[1] - 1, max(0, far), -1):
        line = np.flatnonzero(word[:, x])
        tall = line[-1] - line[0] + 1 if len(line) else 0
        if tall and (tall < 1.15 * (rows[-1] - rows[0] + 1) or
                     len(line) < 0.9 * tall):
            break
        out.append(x)
    return out


def _ends(text, held):
    """Is the end of what was typed among these words? One letter may be
    misread, and the caret behind them is often taken for one."""
    want = ""
    for word in reversed(str(text).split()):
        want = qh_text.seen_as(word) + want
        if len(want) >= 4:
            break
    want, got = want[-4:], qh_text.seen_as(held)
    return want in got or any(
        len(end) >= len(want) and
        qh_text.misread(want, end[-len(want):], 1.0) <= 1.0
        for end in (got, got[:-1]))


def _begun(text, held):
    """...or only what comes before that, as the program is still at it?"""
    all_, got = qh_text.seen_as(text), qh_text.seen_as(held)
    return bool(got) and (got in all_ or got[:-1] and got[:-1] in all_)


def _last(text, held):
    """...or was only its end read right, "© 222" for "111 222"? A program
    that is still at it shows the beginning."""
    all_, got = qh_text.seen_as(text), qh_text.seen_as(held)
    return len(got) > 2 and all_.endswith(got) and not all_.startswith(got)


def _dots(text):
    """Is it a password, where all letters look the same?"""
    text = "".join(str(text).split())
    return len(text) > 2 and len(set(text.lower())) == 1 or \
        bool(text) and not re.search(r"\w", text)


def shown(f, field, wait_s=SHOWN_S):
    """Wait until what was typed stands in the field, or something else that
    came of it, as a date that was put in order. A list that opens at once
    comes with it."""
    import numpy as np
    if field.shows or not field.text.strip() or "\n" in field.text:
        return True
    s, rect = field.scale, _inner(field)
    # (of other alphabets nothing can be read)
    short = len(qh_text.seen_as(field.text)) < 3 or \
        field.box[3] > 60 * s or any(ord(c) > 0x24f for c in field.text)
    first, field.took = True, 0.0
    if f.clock() < field.at + SOON_S:
        f.nap(field.at + SOON_S - f.clock())
    while True:
        field.glance = Glance(f, field)
        was, now, _, _ = field.glance.of(field, *rect)
        since = field.glance.at - field.at
        there = sides(was, now, s)
        field.covered = there < 2
        was, now = _bare(was, s), _bare(now, s)
        # wider than the caret
        new = (abs(now.astype(np.int16) - was) > 40).any(axis=(0, 2)).sum() \
            >= (3 if short else 5) * s
        busy = False
        if not there or short:
            done = new and not field.covered
        else:
            held, signs = _written(f, was, now, field)
            busy = new and _begun(field.text, held)
            done = _ends(field.text, held) or \
                new and not field.covered and (
                signs >= len(field.text) - 1 and (
                    _dots(held) or not qh_text.seen_as(held)) or
                _last(field.text, held) or
                since >= (SLOW_S if busy else SHOWN_S))
        if done:
            field.shows, field.proof = True, now
            field.took = 0.0 if first else since
            return True
        if since >= (SLOW_S if busy else wait_s) or f.stopped():
            field.shows = False
            return False
        first = False
        f.nap(0.005)


def _alike(text, held):
    a, b = qh_text.seen_as(text), qh_text.seen_as(held)
    n = 0.4 * max(len(a), len(b))
    return bool(b) and (a in b or len(b) > 2 and b in a or
                        qh_text.misread(a, b, n) <= n)


def _kept(last, glance):
    """Does the field before still look as when its text was read there?"""
    if last.proof is None:
        return True
    return _same(_bare(glance.of(last, *_inner(last))[1], last.scale),
                 last.proof, last.scale)


def _same(a, b, s):
    """Do two pictures of a field show the same, but for the caret?"""
    import numpy as np
    return a.shape == b.shape and (
        abs(a.astype(np.int16) - b) > 40).any(axis=(0, 2)).sum() <= 5 * s


def _gone(last, glance):
    """Has the field before given up its text: is it empty, or as it was?"""
    import numpy as np
    was, now = (_bare(p, last.scale) for p in glance.of(
        last, *_inner(last))[:2])
    ground = np.median(now.reshape(-1, 3), axis=0)
    return _same(was, now, last.scale) or _same(
        np.broadcast_to(ground, now.shape), now, last.scale)


def _stands(field, now):
    """Does the page around a field stand where it stood, its label above all?
    Another page may have a field at the same place, and one that has moved
    up shows the next one there."""
    if now.shape != field.was.shape:
        return False
    s, (x, y, w, h) = field.scale, field.box
    x0, y0 = max(0, int(x - 260 * s)), max(0, int(y - 30 * s))
    a, b = (p[y0:int(y + h + 2 * s), x0:int(x + min(w, 480 * s) + 60 * s)]
            for p in (field.was, now))
    old = _without(_Lines(a).edges(), field, x0, y0, but=field.beside)
    for row, first, last in _runs(old, 56 * s, 3 * s):
        old[row, first:last + 1] = False  # all fields have such sides
    if old.sum() >= 30 * s:
        return (old & _wide(_Lines(b).edges(), 1)).sum() >= 0.85 * old.sum()
    x, y, w, h = (int(v * s) for v in _inner(field))  # nothing beside it
    return sides(field.was[y:y + h, x:x + w], now[y:y + h, x:x + w], s) == 2


@steady
def astray(f, ctx):
    """The field that does not hold what was typed into it last; None when
    all is well, or when it cannot be told. Its `both`: neither does the one
    before hold its own any more."""
    field = f.entered
    if field.lost or half_written(f):
        return field
    fine, last = shown(f, field), field.last

    def held(rgb, box):
        x, y, w, h = box
        return " ".join(p.text for p in f.reader.read(
            rgb[y:y + h, x:x + w], field.scale, f.stopped))
    field.both, kept = False, True
    if last is not None and last.text and field.glance is not None:
        kept = _kept(last, field.glance)
        if not (fine and kept):
            full = f.grab()[0]
            if not _stands(last, full):
                last = field.last = None
            else:
                now = held(full, last.box)
                field.both = not kept
                if _alike(field.text, now) and not _alike(last.text, now):
                    field.both = True
                    return field
                if last.name and not kept and fine and \
                        not _alike(last.text, now) and \
                        _gone(last, field.glance):
                    ctx.setdefault("_notes", []).append(EMPTIED % last.name)
                last.proof = None  # said once
    if fine:
        return None
    if field.covered or len(qh_text.seen_as(field.text)) < 3:
        field.shows = None if field.covered else True
        return None
    if not field.both and shown(f, field, SLOW_S):
        return None
    if not _stands(field, f.grab()[0]):
        field.shows = None  # another page, or a list over it
        return None
    old = held(field.was, field.box)  # the same text once more?
    if not _alike(field.text, old) and not _dots(old):
        return field
    field.shows = True
    return None


@aside
def put_right(hands, ctx, f):
    """What was typed is not in its field: a list that opened late took the
    click, and it stands in the field before, or nowhere. Write it again, and
    before it what that one has lost; True when each shows what it should."""
    field, f.careful = f.entered, True
    last, texts = field.last, [(field, field.text)]
    if field.lost:
        return False  # tried before
    if half_written(f):  # a pause cut it short
        texts = [(one, one.again) for one in (last, field)
                 if one and one.again]
    elif field.both and "\n" not in last.text:
        texts.insert(0, (last, last.text))
        f.entered, last.text, last.at = last, field.text, field.at
        last.count, last.shows = ctx.get("_out", 0), True
        last.away, field.away = False, True
    for one, _ in texts:
        one.again = None
    good = True
    try:
        while texts and good:
            good = _write(hands, ctx, f, field, *texts[0])
            if good:
                del texts[0]
    except hands.Paused:  # the step that wanted this is done again, and this
        for one, text in texts:
            one.again, one.count = text, ctx.get("_out", 0)
        f.entered = field
        raise
    if not good:
        f.entered, field.lost = field, True
    return good


def _write(hands, ctx, f, field, one, text):
    # a list is to be expected now, or two
    wait_s = f.entered.at + EXPECT_S - f.clock()
    for _ in range(3):
        found = in_the_way(f, ctx, wait_s)
        if not found or not close(hands, ctx, f, found):
            break
        wait_s = 0.0
    if found:
        return False
    f.entered = None
    if hands.click_at(ctx, [_inside(one)]):
        return False
    ctx["pointer"].move(*_inside(one))  # see enter_field()
    for other in filter(None, (field, field.last)):
        other.away = other is not one
    hands.select_all(ctx)
    f.entered, one.count, one.text = one, ctx.get("_out", 0), ""
    failure = hands.tool_type_text({"text": text, "look_after": False}, ctx)
    return not failure.get("isError") and qh_pause.steady(
        ctx, lambda: shown(f, one, SLOW_S)) and not (
            one is field and astray(f, ctx))


def given_up(f, ctx):
    """The field whose text could not be put right, once: it has to be
    said."""
    field = valid(f, ctx)
    if field is None or not field.lost:
        return None
    field.lost, field.last, field.shows = False, None, True
    return field


# -- in the way of a click -----------------------------------------------------

@steady
def in_the_way(f, ctx, wait_s=0.0, sure=False):
    """The Offer that is open at the field entered last, or still at the one
    before; or None. wait_s: so long it may take to come up. sure: a list on a
    timer is waited for, as nothing would show that it took the click."""
    field = f.entered
    shown(f, field)
    end, first, seen = f.clock() + wait_s, True, field.glance
    if seen is None or f.clock() - seen.at > FRESH_S:
        seen = Glance(f, field)
    while True:
        since = f.clock() - field.at
        for one, side in restless(f, field, seen):
            found = offer(f, one, side)
            if found and (found.says or one is field and since <= LATE_S):
                f.careful = f.careful or one is not field or not first
                return found
            one.fine = one.seen  # a hint, a message: not looked at again
        since = f.clock() - field.at
        if f.stopped() or f.clock() >= end and not (
                field.text and since < TIMER_S and (
                    f.careful or sure and since > CLICK_S) or
                # a busy program: its list may come up later than the text
                field.took > 0.1 and since < 1.5 * field.took):
            return None
        first = False
        f.nap(0.01)
        seen = Glance(f, field)


def gone(f, ctx, found):
    """Wait until the list has gone, after a key or a click that was for it."""
    field, f.entered.count = found.field, ctx.get("_out", 0)
    end = f.clock() + GONE_S

    def look():
        while f.clock() < end and not f.stopped():
            if not stirred(f, field):
                return True
            now, _ = f.grab()
            if now.shape != field.was.shape or opened(
                    field.was, now, field, found.side) is None:
                return True
            f.nap(0.01)
        return False
    return qh_pause.steady(ctx, look)


@aside
def close(hands, ctx, f, found):
    """Close an open list; True once it is gone. Escape, where its rows show
    that it is one for what was typed; else, or when that does nothing, a
    click on the empty ground beside the field."""
    if found.field.away:
        if hands.click_at(ctx, [_inside(found.field)]):
            return False
        for one in filter(None, (f.entered, f.entered.last)):
            one.away = one is not found.field
        f.entered.shows = None  # it may have lain over that
    if found.says:
        hands.tool_press({"keys": "Escape", "look_after": False,
                          "hold_ms": 0}, ctx)
        if gone(f, ctx, found):
            return True
    spot = empty_ground(f, found.field, found)
    if spot is None:
        return False
    hands.click_at(ctx, [spot])
    return gone(f, ctx, found)


def _inside(field):
    """Where to click to go into a field: right of a short text."""
    x, y, w, h = field.box
    return int((x + 0.35 * w) / field.scale), int(
        (y + h / 2.0) / field.scale)


def empty_ground(f, field, found):
    """A place on the screen beside the field, on its own line, where nothing
    stands and nothing stood, or None."""
    import numpy as np
    now, _ = f.grab()
    s = field.scale
    x, y, w, h = field.box
    try:
        rect = f.area()
    except qh_target.NotHere:
        return None
    left, right = (rect[0] * s, (rect[0] + rect[2]) * s) if rect else (
        0, now.shape[1])
    middle, r = int(y + h / 2.0), int(5 * s)
    for off in (14, 22, 32, 46, 64):
        for at in (int(x + w + off * s), int(x - off * s)):
            if not left + 12 * s < at < right - 12 * s or \
                    found.box[0] <= at <= found.box[2] and \
                    found.box[1] <= middle <= found.box[3]:
                continue
            a, b = (p[middle - r:middle + r + 1, at - r:at + r + 1].astype(
                np.int16) for p in (now, field.was))
            if a.size and a.shape == b.shape and max(
                    np.ptp(a, axis=(0, 1)).max(), abs(a - b).max()) <= 4:
                return int(at / s), int(middle / s)
    return None


def unhide(hands, ctx, f, words=None):
    """The next field is wanted, or these words, which are not in view. Were
    they there before something was typed, and has a list come up since that
    may hide them? Then it is closed: True, look again. What was not there
    may still come up in the list."""
    field = valid(f, ctx)
    if field is None or words is not None and not any(
            m.rank >= 2 for w in words
            for m in qh_text.find_words(field.pieces, w)):
        return False
    lost = astray(f, ctx)
    if lost:
        put_right(hands, ctx, f)
    found = in_the_way(f, ctx)
    return found is not None and close(hands, ctx, f, found) or bool(lost)


def cleared(hands, ctx, f, box, is_field):
    """Just before the click on `box` (screen pixels): would an open list
    take it? Then the list is closed. None: click now; "again": what was
    found there was the list, so look again; "covered": it stays open;
    "lost": what was typed last is not in its field."""
    leave(f, ctx)
    if f.leaving is None:
        return None
    x, y, w, h = box
    at, moved, scale = (int(x + w / 2), int(y + h / 2)), False, f.entered.scale

    def over(found):
        x0, y0, x1, y1 = found.box
        return x0 <= at[0] * scale <= x1 and y0 <= at[1] * scale <= y1
    for _ in range(3):
        lost = astray(f, ctx)
        if lost and not put_right(hands, ctx, f):
            f.lost = given_up(f, ctx).name
            return "lost"
        found = in_the_way(f, ctx, sure=not is_field)
        moved = moved or bool(lost)
        if found is None or found.field is f.entered:
            break
        moved = True  # the list of the field before
        if not close(hands, ctx, f, found):
            break
        if over(found):
            return "again"
    if found is None:
        if moved:
            ctx["pointer"].move(*at)
            f.tidy = f.grab()[0]
        return None
    x, y = int(x * scale), int(y * scale)

    def other():
        """Does it look different from before the typing?"""
        now = f.grab(box)[0]
        was = found.field.was[y:y + now.shape[0], x:x + now.shape[1]]
        return now.shape != was.shape or (
            abs(now.astype(int) - was) > 40).any(axis=2).mean() > 0.04
    covered = other()
    if covered and not is_field:
        return None  # one of the list, or what the typing has brought up
    if close(hands, ctx, f, found):
        if covered and other():
            return "again"
    elif over(found):
        return "covered"
    ctx["pointer"].move(*at)
    f.tidy = f.grab()[0]
    return None
