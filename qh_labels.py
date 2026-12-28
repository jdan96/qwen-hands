"""The look of a whole label. When the letters of a label cannot be told apart
(they touch, or no two of them are drawn the same), its picture still can be
known again: the same label elsewhere in a program differs from it by next to
nothing, another one by at least one letter.

A label is learned from a click at a point with the words that are there. It
only looks at pictures; nothing here clicks.
"""

import base64
import zlib

SAME = 0.1       # so much of the ink may differ, where it differs most; of
#                  all the labels tried, "Gold Ring" and "Cold Ring" were the
#                  closest, with 0.14
LABELS = 60      # kept for one program
UNSURE = 60      # %: a reading that is less sure than this says nothing
INK = 0.35       # of the darkest: what belongs to a letter
GAP = 0.25       # of the height of a line: a gap between words, not letters
WIDE = {**dict.fromkeys("iljtfrI1.,:;!|'()[]- ", 0.35),
        **dict.fromkeys("mwMW@%", 0.95)}  # of the height of a capital


def ink_of(gray):
    """How much ink is in each pixel (0..1) of a line, dark on white."""
    import numpy as np
    ink = 255 - gray.astype(np.float32)
    return ink / max(1.0, float(ink.max()))


def look_of(ink):
    """The part of it that is not just paper; None when all is."""
    import numpy as np
    rows, cols = (np.flatnonzero((ink > INK).any(axis=i)) for i in (1, 0))
    if not len(rows):
        return None
    return ink[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def parts(ink, most=14):
    """[(x0, x1)]: each run of words in a line, by the gaps between them."""
    import numpy as np
    rows, cols = (np.flatnonzero((ink > INK).any(axis=i)) for i in (1, 0))
    if not len(cols):
        return []
    gaps = np.flatnonzero(np.diff(cols) > 1 + GAP * (rows[-1] - rows[0]))
    starts = [int(cols[0])] + [int(cols[g + 1]) for g in gaps][:most]
    ends = [int(cols[g]) + 1 for g in gaps][:most] + [int(cols[-1]) + 1]
    return [(x0, x1) for i, x0 in enumerate(starts) for x1 in ends[i:]]


def differs(a, b):
    """The share of the ink by which two looks differ, at the place where
    they do so most: a single other letter is another label."""
    import numpy as np
    (h, w), (k, v) = a.shape, b.shape
    if abs(h - k) > 1 or abs(w - v) > 2:
        return 1.0
    tall, wide, best = max(h, k), max(w, v), 1.0
    here = np.zeros((tall + 2, wide + 2), np.float32)
    here[1:1 + h, 1:1 + w] = a
    n = max(3, int(0.6 * h))  # as wide as a letter
    for y in range(tall + 3 - k):
        for x in range(wide + 3 - v):
            there = np.zeros_like(here)
            there[y:y + k, x:x + v] = b
            off, ink = (np.convolve(m.sum(axis=0), np.ones(n), "same")
                        for m in (abs(here - there), np.maximum(here, there)))
            best = min(best, float((off / (ink + 0.15 * h * n)).max()))
    return best


def width(text, box, usual=1.0):
    """How wide this box is for this text: 1 = as expected."""
    x0, y0, x1, y1 = box
    tall = (y1 - y0) / (1.25 if any(c in "gjpqy" for c in text) else 1.0)
    return (x1 - x0) / tall / usual / max(0.3, sum(
        WIDE.get(c, 0.7 if c.isupper() or c.isdigit() else 0.6)
        for c in text))


def usual_width(lines):
    """How wide the letters of this window are. lines: [(text, its box)]"""
    each = sorted(width(text, box) for text, box in lines if len(text) > 3)
    return each[len(each) // 2] if len(each) > 2 else 1.3


def where(words, ink, read, usual, others, clicked=None):
    """The look of these words in a line, or None. Not when nothing there is
    about as wide as they are, nor when something else was read there: other
    letters (`others` counts them). Where the line was `clicked` (x) that says
    nothing when the reader was in doubt, or saw so few letters that they
    must be glued to each other. read: [(word, x, width, how sure)]"""
    best, long = [], len(words.replace(" ", ""))
    for x0, x1 in parts(ink):
        look = look_of(ink[:, x0:x1])
        own = [w for w in read if x0 <= w[1] + w[2] / 2 <= x1]
        if not own:
            continue
        text, box = " ".join(w[0] for w in own), (0, 0) + look.shape[::-1]
        wide = width(words, box, usual)
        if not 1 / 1.5 < wide < 1.5:
            continue
        off, off_by = others(words, text), abs(wide - 1)
        if off <= 0.35 * long:
            best.append((off, abs(own[0][1] - x0) +
                         abs(own[-1][1] + own[-1][2] - x1), look))
        elif clicked is not None and x0 - 4 <= clicked <= x1 + 4 and (
                min(w[3] for w in own) < UNSURE and off_by < 0.25 or
                len(text.replace(" ", "")) <= 0.6 * long and
                width(text, box, usual) > 1.5):
            best.append((long, off_by, look))
    best.sort(key=lambda b: b[:2])
    if len(best) > 1 and best[0][0] == long:
        return None  # one of several, and nothing says which
    return best[0][2] if best else None


def packed(look):
    """A look as (height, width, text) for a file."""
    return look.shape + (base64.b64encode(zlib.compress(
        (look * 255).astype("uint8").tobytes())).decode("ascii"),)


def unpacked(h, w, text):
    import numpy as np
    return np.frombuffer(zlib.decompress(base64.b64decode(text)),
                         np.uint8).reshape(h, w).astype(np.float32) / 255
