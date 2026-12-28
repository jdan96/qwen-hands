"""Reads the text on a picture of the screen in tens of milliseconds.

Tesseract needs 1 to 3 s for a whole screen, because it is made for pages.
Here numpy finds the pieces of text first (a button's label, a menu item, a
line of a paragraph). Each piece is cut out, turned into black on white,
enlarged, and read as one line by Tesseract's library inside this process,
several at a time. Pieces are remembered by their pixels: reading a screen
again costs only what is new on it.

Nothing here acts on what it reads. The words are only compared with the
words the model asked for.
"""

import collections
import ctypes
import ctypes.util
import os
import queue
import re
import threading
import time
import unicodedata

# words: ((text, x, width), ...), each on its own place in the picture
# confs: how sure the reader was of each of them (%); icon: True when the first
# word is an icon that was read as letters
Piece = collections.namedtuple("Piece", "text x y w h conf words confs icon",
                               defaults=((), False))

EDGE = 22             # brightness step between neighbours that can be a letter
TALL = 46             # px at scale 1: a straight edge longer than this is a frame
JOIN = 7              # px at scale 1: gap between two letters or short words
MIN_H, MAX_H = 5, 90  # px at scale 1: heights that can be a line of text
MAX_PIECES = 900      # a photo or a forest: do not read every leaf
REMEMBER = 6000       # pieces kept
IDLE_S = 90           # the engines (about 13 MB each) are freed after this


# --------------------------------------------------------------------------
# Tesseract's library
# --------------------------------------------------------------------------

_lib = None


def _library():
    global _lib
    if _lib is None:
        name = ctypes.util.find_library("tesseract") or next(filter(
            os.path.exists, ("/opt/homebrew/lib/libtesseract.dylib",
                             "/usr/local/lib/libtesseract.dylib")),
            "libtesseract.so.5")
        lib = ctypes.CDLL(name)
        P, S, I = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
        for func, result, args in (
                ("TessBaseAPICreate", P, []),
                ("TessBaseAPIDelete", None, [P]),
                ("TessBaseAPIInit2", I, [P, S, S, I]),
                ("TessBaseAPISetPageSegMode", None, [P, I]),
                ("TessBaseAPISetVariable", I, [P, S, S]),
                ("TessBaseAPISetImage", None, [P, P, I, I, I, I]),
                ("TessBaseAPISetSourceResolution", None, [P, I]),
                ("TessBaseAPIGetTsvText", P, [P, I]),
                ("TessDeleteText", None, [P])):
            f = getattr(lib, func)
            f.restype, f.argtypes = result, args
        _lib = lib
    return _lib


def data_folder():
    """(folder, languages) of the trained data, or (None, [])."""
    places = [os.environ.get("QWEN_HANDS_TESSDATA"),
              os.environ.get("TESSDATA_PREFIX"),
              os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "tessdata"),
              "/usr/share/tessdata", "/usr/share/tesseract-ocr/5/tessdata",
              "/usr/share/tesseract/tessdata",
              "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata"]
    for place in places:
        try:
            langs = sorted(f[:-12] for f in os.listdir(place or "/nonexistent")
                           if f.endswith(".traineddata"))
        except OSError:
            continue
        langs = [x for x in langs if x not in ("osd", "equ")]
        if langs:
            return place, langs
    return None, []


LANGS = {"es": "spa", "pt": "por", "fr": "fra", "de": "deu", "it": "ita",
         "nl": "nld", "ca": "cat", "pl": "pol", "sv": "swe", "da": "dan",
         "nb": "nor", "ru": "rus", "uk": "ukr", "el": "ell", "tr": "tur",
         "ja": "jpn", "ko": "kor", "cs": "ces", "fi": "fin", "hu": "hun"}


def choose_language(langs, locale=None):
    """The language to read with: QWEN_HANDS_OCR_LANG, else the desktop's and
    English when their data is there, else any that is."""
    asked = os.environ.get("QWEN_HANDS_OCR_LANG")
    if asked:
        return asked
    if locale is None:
        locale = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or \
            os.environ.get("LANG") or ""
    wanted = [LANGS.get(locale[:2].lower()), "eng"]
    found = [x for i, x in enumerate(wanted)
             if x in langs and x not in wanted[:i]]
    return "+".join(found) or (langs[0] if langs else None)


class Engine:
    """One Tesseract that reads single lines."""

    def __init__(self, folder, lang):
        lib = _library()
        try:  # one thread per worker: Tesseract's own team of 4 only gets in
            alone = lib.omp_set_max_active_levels  # the way (one line each)
            alone.restype, alone.argtypes = None, [ctypes.c_int]
            alone(0)
        except AttributeError:
            pass  # built without OpenMP
        self.h = lib.TessBaseAPICreate()
        if lib.TessBaseAPIInit2(self.h, folder.encode(), lang.encode(), 1):
            lib.TessBaseAPIDelete(self.h)
            self.h = None
            raise RuntimeError("Tesseract cannot load %r from %s"
                               % (lang, folder))
        lib.TessBaseAPISetVariable(self.h, b"debug_file", b"/dev/null")
        lib.TessBaseAPISetPageSegMode(self.h, 7)

    def read(self, gray):
        """[(word, x, width, confidence)] of a picture of one line."""
        import numpy as np
        lib = _library()
        gray = np.ascontiguousarray(gray)
        h, w = gray.shape
        lib.TessBaseAPISetImage(self.h, gray.ctypes.data_as(ctypes.c_void_p),
                                w, h, 1, w)
        lib.TessBaseAPISetSourceResolution(self.h, 300)
        p = lib.TessBaseAPIGetTsvText(self.h, 0)
        if not p:
            return []
        try:
            table = ctypes.string_at(p).decode("utf-8", "replace")
        finally:
            lib.TessDeleteText(p)
        words = []
        for line in table.splitlines():
            cells = line.split("\t")
            if len(cells) == 12 and cells[0] == "5" and cells[11].strip():
                words.append((cells[11].strip(), int(cells[6]), int(cells[8]),
                              float(cells[10].replace(",", "."))))
        return words

    def close(self):
        if self.h:
            _library().TessBaseAPIDelete(self.h)
            self.h = None


# --------------------------------------------------------------------------
# finding the pieces of text
# --------------------------------------------------------------------------

def _reach(mask, n, axis):
    """`mask` with every True also set on the `n` cells after it. In place."""
    done = 0
    while done < n:
        k = min(done + 1, n - done)
        if axis:
            mask[:, k:] |= mask[:, :-k].copy()
        else:
            mask[k:] |= mask[:-k].copy()
        done += k
    return mask


def _edges(rgb, scale, np):
    """True where a pixel differs clearly from the one before it on its row,
    without the long straight sides of frames and boxes."""
    h, w = rgb.shape[:2]
    a, b = rgb[:, 1:], rgb[:, :-1]
    step = (np.maximum(a, b) - np.minimum(a, b)) >= EDGE
    step = step[..., 0] | step[..., 1] | step[..., 2]
    cell = 6
    need = max(4, int(TALL * scale) // cell)  # full cells above each other
    rows = h // cell
    if rows > need:
        full = step[:rows * cell].reshape(rows, cell, w - 1).sum(
            axis=1, dtype=np.uint8) >= cell - 1
        tall = full.copy()
        for _ in range(need - 1):  # a run of `need` full cells starts here
            tall[:-1] &= tall[1:].copy()
            tall[-1] = False
        if tall.any():
            tall = _reach(tall, need - 1, 0)
            for k in (1, 0):  # and the piece of a cell at either end
                ends = tall.copy()
                if k:
                    ends[1:] |= tall[:-1]
                else:
                    ends[:-1] |= tall[1:]
                tall = ends
            step[:rows * cell] &= ~np.repeat(tall, cell, axis=0)
    return step


def find_pieces(rgb, scale=1.0, frames=()):
    """[(x0, y0, x1, y1)]: boxes of the picture (numpy, h x w x 3, uint8) that
    may hold one line of text, top to bottom. `frames` (find_boxes) are the
    buttons and fields: their sides are not letters."""
    import numpy as np
    h, w = rgb.shape[:2]
    if h < 4 or w < 4:
        return []
    step = _edges(rgb, scale, np)
    side = int(3 * scale)
    for x0, y0, x1, y1 in frames:
        for x in (x0, x1):
            step[max(0, y0 - 2):y1 + 2, max(0, x - side):x + side] = False
    join = max(2, int(round(JOIN * scale)))
    solid = _reach(step.copy(), join, 1)
    # where the stretches of all rows start and end, in one go
    flat = np.zeros((h, w + 1), dtype=np.int8)
    flat[:, 1:w] = solid
    turn = np.flatnonzero(np.diff(flat.ravel()))
    rows, cols = np.divmod(turn, w + 1)
    rows, cols = rows.tolist(), cols.tolist()
    # connect the stretches of neighbouring rows
    parent, boxes, old, now, at = [], [], [], [], -10

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for n in range(0, len(turn) - 1, 2):
        y, s, e = rows[n], cols[n], cols[n + 1]
        if y != at:
            old, now, at, j = now if y == at + 1 else [], [], y, 0
        while j < len(old) and old[j][1] <= s:
            j += 1
        mine, k = None, j
        while k < len(old) and old[k][0] < e:
            r = root(old[k][2])
            if mine is None:
                mine = r
            elif r != mine:
                parent[r] = mine
                a, b = boxes[mine], boxes[r]
                boxes[mine] = [min(a[0], b[0]), min(a[1], b[1]),
                               max(a[2], b[2]), max(a[3], b[3])]
            k += 1
        if mine is None:
            mine = len(parent)
            parent.append(mine)
            boxes.append([s, y, e, y + 1])
        else:
            b = boxes[mine]
            boxes[mine] = [min(b[0], s), b[1], max(b[2], e), y + 1]
        now.append((s, e, mine))
    found = [[b[0], b[1], min(w, max(b[2] - join, b[0] + 1)), b[3]]
             for i, b in enumerate(boxes) if parent[i] == i]
    return _lines([_trimmed(b, step, scale, np) for b in found], scale)


def _trimmed(box, step, scale, np):
    """The box without the side of a button or a field that stands so close
    to the text that it was taken for a letter."""
    x0, y0, x1, y1 = box
    if y1 - y0 < 17 * scale or y1 - y0 > MAX_H * scale:
        return box
    part = step[y0:y1, max(0, x0 - 1):x1]
    side = part.mean(axis=0) >= 0.7
    if not side.any():
        return box
    end = int(4 * scale) + 1
    left, right = np.flatnonzero(side[:end]), np.flatnonzero(side[-end:])
    a = int(left[-1]) + 1 if len(left) else 0
    b = part.shape[1] - (end - int(right[0])) if len(right) else part.shape[1]
    rest = part[:, a:b]
    if rest.size == 0 or not rest.any():
        return box
    rows, cols = np.flatnonzero(rest.any(axis=1)), \
        np.flatnonzero(rest.any(axis=0))
    if rows[-1] - rows[0] + 1 > 0.82 * (y1 - y0):
        return box  # it was a letter after all
    x0 = max(0, x0 - 1) + a
    return [x0 + int(cols[0]), y0 + int(rows[0]), x0 + int(cols[-1]) + 1,
            y0 + int(rows[-1]) + 1]


def _lines(boxes, scale):
    """Put the dots of an i, accents and split words back together, and drop
    what cannot be text."""
    boxes = [b for b in boxes if b[3] - b[1] <= MAX_H * scale]
    boxes.sort(key=lambda b: (b[1], b[0]))
    done = False
    while not done:
        done, kept = True, []
        for b in boxes:
            for k in kept[-60:]:
                hb, hk = b[3] - b[1], k[3] - k[1]
                over = min(b[3], k[3]) - max(b[1], k[1])
                gap = max(b[0], k[0]) - min(b[2], k[2])
                small, big = min(hb, hk), max(hb, hk)
                # beside each other, on the same line, of a like height
                beside = over >= 0.6 * small and big <= 1.9 * small + 3 and \
                    gap <= 0.62 * big and big <= 60 * scale
                # an accent or a dot just above, or a comma just below
                above = gap <= 0 and -4 * scale <= over <= 0 and \
                    small <= 0.5 * big and big <= 30 * scale and \
                    small <= 6 * scale and hb + hk < 34 * scale and \
                    min(b[2] - b[0], k[2] - k[0]) <= 12 * scale
                if beside or above:
                    k[:] = [min(b[0], k[0]), min(b[1], k[1]),
                            max(b[2], k[2]), max(b[3], k[3])]
                    done = False
                    break
            else:
                kept.append(list(b))
        boxes = sorted(kept, key=lambda b: (b[1], b[0]))
    return [tuple(b) for b in boxes
            if b[3] - b[1] >= MIN_H * scale and b[2] - b[0] >= 3 * scale]


def prepared(rgb, tall):
    """The piece as Tesseract likes it: dark letters on white, whatever the
    colours were, and large enough. `tall` is the height of its text."""
    import numpy as np
    from PIL import Image
    a = rgb.astype(np.int16)
    q = a >> 4
    counts = np.bincount(((q[..., 0] << 8) | (q[..., 1] << 4) |
                          q[..., 2]).ravel())
    back = int(counts.argmax())  # the most common colour is the background
    near = a[(q[..., 0] == back >> 8) & (q[..., 1] == back >> 4 & 15) &
             (q[..., 2] == back & 15)]
    far = np.abs(a - near.mean(axis=0)).max(axis=2)
    g = (255 - np.clip(far * (255.0 / max(40.0, float(far.max()))), 0, 255)
         ).astype(np.uint8)
    g = np.pad(g, MARGIN, constant_values=255)
    zoom = enlarged(tall)
    if zoom == 1:
        return g
    return np.asarray(Image.fromarray(g).resize(
        (g.shape[1] * zoom, g.shape[0] * zoom), Image.BICUBIC))


MARGIN = 6  # white around a piece, before it is enlarged


def enlarged(tall):
    return 3 if tall < 12 else 2 if tall < 26 else 1


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

class Reader:
    """Reads pictures; keeps the engines and what it has read before."""

    def __init__(self, workers=None, folder=None, lang=None):
        if folder is None:
            folder, langs = data_folder()
            lang = lang or choose_language(langs)
        self.folder, self.lang = folder, lang
        self.workers = workers or max(1, min(6, (os.cpu_count() or 2) // 2))
        self.known = collections.OrderedDict()
        self.lock = threading.Lock()
        self.jobs = queue.SimpleQueue()
        self.threads = 0
        self.fresh = 0   # pieces read (not remembered) by the last read()

    def error(self):
        """Why no text can be read here, or None."""
        if not self.folder or not self.lang:
            return ("no text can be read from the screen: Tesseract's "
                    "language data is not installed (Arch: tesseract-data-eng)")
        try:
            _library()
        except (OSError, AttributeError) as e:
            return "no text can be read from the screen: %s" % e
        return None

    def _work(self):
        engine = None
        try:
            while True:
                try:
                    job = self.jobs.get(timeout=IDLE_S)
                except queue.Empty:
                    with self.lock:
                        if not self.jobs.empty():
                            continue
                        self.threads -= 1
                        return
                cut, out, i, left = job
                try:
                    if engine is None:
                        engine = Engine(self.folder, self.lang)
                    out[i] = engine.read(prepared(*cut))
                except Exception as e:
                    out[i] = e
                left.release()
        finally:
            if engine is not None:
                engine.close()

    def _read_all(self, cuts, stop=None):
        out, left = [None] * len(cuts), threading.Semaphore(0)
        with self.lock:
            while self.threads < min(self.workers, len(cuts)):
                self.threads += 1
                threading.Thread(target=self._work, daemon=True).start()
        for i, cut in enumerate(cuts):
            self.jobs.put((cut, out, i, left))
        for _ in cuts:
            while not left.acquire(timeout=0.05):
                if stop is not None and stop():
                    return None
        for o in out:
            if isinstance(o, Exception):
                raise RuntimeError(str(o))
        return out

    def read(self, rgb, scale=1.0, stop=None):
        """[Piece] of an RGB picture (numpy, h x w x 3), in its own pixels.
        `scale` is picture pixels per logical pixel. `stop()` ends it early
        with an empty list."""
        wrong = self.error()
        if wrong:
            raise RuntimeError(wrong)
        boxes = find_pieces(rgb, scale, find_boxes(rgb, scale, 24))
        if len(boxes) > MAX_PIECES:  # the widest ones are the likeliest words
            boxes = sorted(sorted(boxes, key=lambda b: b[0] - b[2])
                           [:MAX_PIECES], key=lambda b: (b[1], b[0]))
        height, width = rgb.shape[:2]
        pad = max(2, int(round(3 * scale)))
        keys, new, cuts = [], {}, []
        for x0, y0, x1, y1 in boxes:
            cut = rgb[max(0, y0 - pad):min(height, y1 + pad),
                      max(0, x0 - pad):min(width, x1 + pad)]
            key = (cut.shape, hash(cut.tobytes()))
            keys.append(key)
            if key in self.known:
                self.known.move_to_end(key)
                continue
            if key in new:
                continue
            new[key] = len(cuts)
            cuts.append((cut, y1 - y0))
        self.fresh = len(cuts)
        if cuts:
            texts = self._read_all(cuts, stop)
            if texts is None:
                return []
            for key, i in new.items():
                self.known[key] = texts[i]
            while len(self.known) > REMEMBER:
                self.known.popitem(last=False)
        out = []
        for (x0, y0, x1, y1), key in zip(boxes, keys):
            found = self.known.get(key) or ()
            zoom, left = enlarged(y1 - y0), max(0, x0 - pad) - MARGIN
            words = tuple((t, left + x // zoom, max(1, w // zoom))
                          for t, x, w, conf in found)
            if len(words) == 1 and x1 - x0 <= 1.4 * (y1 - y0):
                # one sign as wide as high, read as a letter twice: "×", "xX"
                t = words[0][0]
                if len(t) == 2 and t[0] != t[1] and t[0].lower() == \
                        t[1].lower():
                    words = ((t[0].lower(),) + words[0][1:],)
            text = " ".join(t for t, _, _ in words)
            if any(c.isalnum() for c in text):
                out.append(Piece(text, x0, y0, x1 - x0, y1 - y0,
                                 sum(c for _, _, _, c in found) / len(found),
                                 words, tuple(c for _, _, _, c in found),
                                 _leads_with_icon(found, zoom * (y1 - y0))))
        return out


    def label_at(self, rgb, x, y, scale=1.0):
        """The text of what is at a point of a picture: the words under it,
        the only ones in the button around it, or those beside a check box.
        None when that is not clear."""
        pieces = [p for p in self.read(rgb, scale)
                  if p.conf >= 80 and len(plain(p.text)) > 1]

        def on(p, side=4, up=4):
            return p.x - side * scale <= x <= p.x + p.w + side * scale and \
                p.y - up * scale <= y <= p.y + p.h + up * scale
        under = [p for p in pieces if on(p)]
        if not under:
            for x0, y0, x1, y1 in sorted(find_boxes(rgb, scale, 24),
                                         key=lambda b: b[2] - b[0]):
                if x0 <= x <= x1 and y0 <= y <= y1:
                    under = [p for p in pieces if x0 <= p.x + p.w / 2 <= x1
                             and y0 <= p.y + p.h / 2 <= y1]
                    break
        if not under:
            under = [p for p in pieces if 0 < p.x - x < 2.2 * p.h + 8 * scale
                     and p.y - 4 * scale <= y <= p.y + p.h + 4 * scale][:1]
        return under[0].text if len(under) == 1 else None

    def field_at(self, rgb, x, y, scale=1.0):
        """The label of the field that a point is in, or None."""
        best, pieces = None, self.read(rgb, scale)
        for p in pieces:
            if p.conf < 80 or len(plain(p.text)) < 2:
                continue
            box = field_of(rgb, (p.x, p.y, p.w, p.h), scale, pieces)
            if box and box[0] <= x <= box[0] + box[2] and \
                    box[1] <= y <= box[1] + box[3] and not (
                        box[0] <= p.x and box[1] <= p.y <= box[1] + box[3]
                        and p.x <= box[0] + box[2]):  # not what it holds
                away = abs(p.y + p.h / 2 - y) + max(0, box[0] - p.x - p.w)
                if best is None or away < best[0]:
                    best = away, p.text
        return best and best[1]


# --------------------------------------------------------------------------
# finding words among the pieces
# --------------------------------------------------------------------------

def plain(text):
    """Only letters and digits, lower case, no accents: how words are
    compared. "Save As…" and "save as" are the same, and so are "16 × 9" and
    "16 x 9": the reader knows no ×."""
    text = unicodedata.normalize("NFKD", str(text)).casefold()
    if not text.isascii():
        text = re.sub("[×✕✖]", "x", text)
    return "".join(c for c in text if c.isalnum())


def seen_as(text):
    """plain(), with one letter for I, l and 1: most screen fonts draw them
    the same, so no reader can tell them apart."""
    return plain(text).replace("i", "l").replace("1", "l")


# letters that look alike to a reader, in groups
ALIKE = ("il1|!tjf", "o0ce", "o0d", "cg", "s5", "b8h6", "g9qy", "vuy", "vw",
         "nmrh", "z2", "xk", "pq")
_ALIKE = {(a, b) for group in ALIKE for a in group for b in group}


def misread(wanted, got, limit):
    """How far `got` is from being a misreading of `wanted` (both plain()):
    0 = the same; more than `limit` = other words. A wrong digit or a letter
    of another shape counts in full, so "Light" is no misread "Right"."""
    if wanted == got:
        return 0.0
    if abs(len(wanted) - len(got)) > 2 * limit + 1:
        return limit + 1
    thin = "il1tjr"
    before = [0.0]
    for c in got:
        before.append(before[-1] + (0.5 if c in thin else 1.0))
    for a in wanted:
        row = [before[0] + (0.5 if a in thin else 1.0)]
        for j, b in enumerate(got, 1):
            if a == b:
                cost = 0.0
            elif a.isdigit() and b.isdigit():
                cost = 9.0
            else:
                cost = 0.4 if (a, b) in _ALIKE else 1.0
            row.append(min(before[j - 1] + cost,
                           before[j] + (0.5 if a in thin else 1.0),
                           row[j - 1] + (0.5 if b in thin else 1.0)))
        if min(row) > limit:
            return limit + 1
        before = row
    return before[-1]


Match = collections.namedtuple("Match", "rank box piece")
# rank: 3 = the label itself; 2 = the label with an icon, a key, a number or
# details beside it, or slightly misread; 1 = the start of a longer label,
# 0 = words elsewhere in one: "Save" in "Don't save" is another command

SURE = 92   # so sure (%) of a piece, Tesseract has not misread it


def _limit(word, conf=0):
    """How far a word on the screen may be from the one that was asked for:
    not at all when the reader was sure of it, or when it is a number, or
    short (Stop and Step, on and off)."""
    word = plain(word)
    if conf >= SURE or len(word) < 6 or any(c.isdigit() for c in word):
        return 0
    return 0.13 * len(word)


def misreading(wanted, words, confs):
    """How far these words are from `wanted` (a list of words), or None when
    they say something else. Word by word: in "Turn off notifications" the
    long word must not pay for the short one."""
    want = [w for w in wanted if seen_as(w)]
    got = [(seen_as(g), c) for g, c in zip(words, confs) if seen_as(g)]
    if "".join(map(seen_as, want)) == "".join(g for g, _ in got):
        return 0.0
    if len(want) == len(got) + 1 and plain(want[0]) == "i" and \
            got and got[0][1] < SURE:
        want = want[1:]  # the thin letter at the start is often lost
    if len(want) != len(got):
        return None
    total = 0.0
    for w, (g, conf) in zip(want, got):
        limit, w = _limit(w, conf), seen_as(w)
        off = misread(w, g, limit)
        # "Downloads" is no misread "Download"
        if off > limit or off and (w.startswith(g) or g.startswith(w)):
            return None
        total += off
    return total


def _leads_with_icon(found, tall):
    """Is the first of these words (Engine.read) an icon beside a label, as in
    "fo Options"? It is short, the reader was unsure of it but not of the next
    one, and it stands further off than a space is wide (0.25 to 0.35 of the
    height). A number may be a count, and is not one."""
    if len(found) < 2:
        return False
    (word, x, w, conf), after = found[0], found[1]
    return len(word) <= 3 and not word.isdigit() and \
        conf < min(ICON_CONF, after[3] - 5) and \
        after[1] - x - w >= 0.38 * tall


ICON_CONF = 82


def label_of(piece):
    """What a piece says, without the icon before it."""
    words = [w[0] for w in piece.words]
    if len(words) > 1 and (piece.icon or not plain(words[0])):
        words = words[1:]
    return " ".join(words)


def _icon(word):
    """An icon or arrow that was read as a letter or two ("®", "Vv")."""
    word = plain(word)
    return len(word) < 2 or len(word) == 2 and (
        word[0] == word[1] or not word.isalpha())


def _beside(words, i, j, icon=False):
    """Is a run of words, from the i-th to the j-th of a piece, the label
    itself, with the others an icon ("® Settings"), its key ("Save Ctrl+S"),
    a number ("Inbox 12") or details ("Porto, 12 March")? `icon`: the first
    word is known to be one."""
    if icon and i:
        words, i, j = words[1:], i - 1, j - 1
        if i == 0 and j == len(words) - 1:
            return True
    rest = words[:i] + words[j + 1:]
    if len(rest) <= 2 and all(_icon(w) for w in rest):
        return True
    if any(not _icon(w) for w in words[:i]) or i > 1:
        return False
    after = " ".join(words[j + 1:])
    return bool(re.search(r"[,:;]$", words[j]) or
                re.match(r"[-\u2010-\u2015|\u2022\u00b7(\[/\d]", after) or
                re.match(r"(?i)(ctrl|alt|shift|meta|super|strg|cmd|f\d+)\b",
                         after))


def find_words(pieces, wanted):
    """[Match] of the words `wanted` (a string), best rank first. box is
    (x, y, w, h) around just those words."""
    want, wanted = seen_as(wanted), str(wanted).split()
    if not want:
        return []
    found, rows = [], sorted(pieces, key=lambda p: p.x)
    for p in pieces:
        got = seen_as(p.text)
        if got == want:
            x0, x1 = p.words[0][1], p.words[-1][1] + p.words[-1][2]
            found.append(Match(3, (x0, p.y, max(1, x1 - x0), p.h), p.text))
            continue
        # a run of whole words of this piece
        best = None
        n, raw, confs = len(p.words), [w[0] for w in p.words], _confs(p)
        for i in range(n):
            run = ""
            for j in range(i, min(n, i + 14)):
                run += seen_as(raw[j])
                if len(run) > 1.3 * len(want) + 1:
                    break
                if not run or len(run) < 0.7 * len(want) - 1:
                    continue
                off = misreading(wanted, raw[i:j + 1], confs[i:j + 1])
                if off is None:
                    continue
                rank = 2 if _beside(raw, i, j, p.icon) else \
                    1 if all(_icon(w) for w in raw[p.icon:i]) else 0
                x0 = p.words[i][1]
                x1 = p.words[j][1] + p.words[j][2]
                if best is None or (rank, -off) > (best[0], -best[1]):
                    best = (rank, off, (x0, p.y, max(1, x1 - x0), p.h))
        if best:
            found.append(Match(best[0], best[2], p.text))
            continue
        # words that were cut into several pieces of one line
        if not got or len(got) >= len(want) or not want.startswith(got) and \
                misreading(wanted[:n], raw, confs) is None:
            continue
        run, last, parts = got, p, [p]
        while len(run) < len(want) + 2:
            nxt = [q for q in rows if q.x >= last.x + last.w - 2 and
                   q.x - last.x - last.w <= 1.6 * max(p.h, q.h) and
                   min(p.y + p.h, q.y + q.h) - max(p.y, q.y) >=
                   0.5 * min(p.h, q.h)]
            if not nxt:
                break
            last = nxt[0]
            parts.append(last)
            run += seen_as(last.text)
            if misreading(wanted, [w[0] for q in parts for w in q.words],
                          [c for q in parts for c in _confs(q)]) is not None:
                x0, y0 = p.x, min(q.y for q in parts)
                found.append(Match(3 if run == want else 2, (
                    x0, y0, last.x + last.w - x0,
                    max(q.y + q.h for q in parts) - y0),
                    " ".join(q.text for q in parts)))
                break
    found.sort(key=lambda m: -m.rank)
    return found


def _confs(piece):
    return piece.confs or (piece.conf,) * len(piece.words)


def near(matches, anchors):
    """The match that belongs to one of the anchors: on the same line, or
    else the closest one below it. A name is read before its button, so a
    button above the name is the one of the entry before: it counts only when
    there is none below in that column."""
    found = nearest(matches, anchors)
    return found[0] if found else None


def nearest(matches, anchors):
    """The matches that belong to the anchors, best first, each once; those
    after the first only when they fit about as well: "near" does not say
    which one is meant then. Whole labels go before parts of longer ones:
    "Lunch" is not "Re: Lunch"."""
    best = max((a.rank for a in anchors), default=0)
    anchors = [a for a in anchors if a.rank == best]

    def beside(m, a):
        return max(0, a.box[0] - m.box[0] - m.box[2],
                   m.box[0] - a.box[0] - a.box[2])

    def far(m, a):
        (x, y, w, h), (ax, ay, aw, ah) = m.box, a.box
        gap = beside(m, a)
        if min(y + h, ay + ah) - max(y, ay) > 0.4 * min(h, ah):
            return gap
        down = (y + h / 2) - (ay + ah / 2)
        if down < 0:
            down *= -20 if any(o.box[1] > ay + ah / 2 and beside(o, a) <= 2 * h
                               for o in matches) else -2.5
        return 2 * h + gap + 3 * down
    each = [min(pairs) for pairs in (
        [(far(m, a), i) for i, m in enumerate(matches) if m.box != a.box]
        for a in anchors) if pairs]  # [(how far, which match)] per anchor
    if not each:
        return []
    out, (least, first) = [], min(each)
    room = 2 * least + 2 * matches[first].box[3]
    for d, i in sorted(each):
        if d <= room and matches[i] not in out:
            out.append(matches[i])
    return out


# --------------------------------------------------------------------------
# boxes: the field next to a label, the button around a word
# --------------------------------------------------------------------------

LINE = 7              # brightness step that can be the edge of a pale field
FIELD_H = (15, 66)    # px at scale 1: how tall a field or a button is
AREA_H = 420          # ...and a field for many lines, at most


def find_boxes(rgb, scale=1.0, narrow=40, tallest=FIELD_H[1]):
    """[(x0, y0, x1, y1)] of the frames and filled boxes that are as tall as
    a field or a button and at least `narrow` wide."""
    import numpy as np
    h, w = rgb.shape[:2]
    if h < 8 or w < narrow * scale:
        return []
    a, b = rgb[1:], rgb[:-1]
    step = (np.maximum(a, b) - np.minimum(a, b)) >= LINE
    step = step[..., 0] | step[..., 1] | step[..., 2]
    flat = np.zeros((h - 1, w + 2), dtype=np.int8)
    flat[:, 1:-1] = step
    turn = np.flatnonzero(np.diff(flat.ravel()))
    rows, cols = np.divmod(turn, w + 2)
    long = cols[1::2] - cols[::2] >= narrow * scale
    lines = list(zip(rows[::2][long].tolist(), cols[::2][long].tolist(),
                     cols[1::2][long].tolist()))
    lines = lines[:600]
    near_by, reach, found = 9 * scale, int(6 * scale), []

    def has_side(x, y0, y1):
        """An edge runs down there: without it, two lines are only the
        bottom of one field and the top of the next."""
        if x <= reach or x >= w - reach:
            return True
        part = rgb[y0 + 2:y1 - 1, x - reach:x + reach + 1]
        a, b = part[:, 1:], part[:, :-1]
        edge = (np.maximum(a, b) - np.minimum(a, b)) >= LINE
        return part.shape[0] > 0 and \
            edge.any(axis=2).any(axis=1).mean() >= 0.55

    for i, (y0, a0, a1) in enumerate(lines):
        for y1, b0, b1 in lines[i + 1:]:
            tall = y1 - y0
            if tall > tallest * scale:
                break
            if tall >= FIELD_H[0] * scale and abs(a0 - b0) <= near_by and \
                    abs(a1 - b1) <= near_by:
                box = (min(a0, b0), y0 + 1, max(a1, b1), y1 + 1)
                if any(all(abs(p - q) <= 5 * scale for p, q in zip(box, o))
                       for o in found):
                    break
                if has_side(box[0], y0, y1) and has_side(box[2], y0, y1):
                    found.append(box)
                    break  # the nearest edge below closes this box
    # a box from a line above the field to the field's bottom is no field
    return [o for o in found if not any(
        i != o and abs(i[0] - o[0]) <= near_by and abs(i[2] - o[2]) <= near_by
        and i[1] >= o[1] and i[3] <= o[3] for i in found)]


def around(rgb, box, scale, right=720, below=120):
    """(piece of the picture around `box`, its x, its y)."""
    x, y, w, h = box
    x0, y0 = max(0, int(x - 40 * scale)), max(0, int(y - 50 * scale))
    x1 = min(rgb.shape[1], int(x + w + right * scale))
    y1 = min(rgb.shape[0], int(y + h + below * scale))
    return rgb[y0:y1, x0:x1], x0, y0


def in_button(rgb, box, scale=1.0):
    """True when the words at `box` stand inside a small frame or filled box
    of their own, like a button's label; False for plain text."""
    part, px, py = around(rgb, box, scale, right=60, below=50)
    x, y, w, h = box[0] - px, box[1] - py, box[2], box[3]
    return any(x0 <= x and y0 <= y and x1 >= x + w and y1 >= y + h and
               y1 - y0 <= 4.2 * h and x1 - x0 <= w + 260 * scale
               for x0, y0, x1, y1 in find_boxes(part, scale, 18))


def _has_label(rgb, box, scale, pieces):
    """Does a text stand right before the field at `box`, on its line? Then it
    is the field of that one, and not of a label above it. What another field
    or a button there holds is no label."""
    x, y, _, h = box
    return any(
        0 <= x - p.x - p.w <= 40 * scale and p.conf >= 45 and
        len(plain(p.text)) > 1 and (
            abs(p.y + p.h / 2.0 - y - h / 2.0) <= 0.35 * h or
            h > FIELD_H[1] * scale and -4 * scale <= p.y - y <= 26 * scale)
        and not in_button(rgb, (p.x, p.y, p.w, p.h), scale) for p in pieces)


def field_of(rgb, box, scale=1.0, pieces=()):
    """The field that belongs to the label at `box`, as (x, y, w, h): around
    the label itself (a hint inside the field), right of it on the same line,
    or just below it. None when there is none. pieces: all that was read, as
    the field below may be the one of another label."""
    part, px, py = around(rgb, box, scale)
    x, y, w, h = box[0] - px, box[1] - py, box[2], box[3]
    best = None
    for x0, y0, x1, y1 in find_boxes(part, scale):
        if x1 - x0 < 1.2 * (y1 - y0):
            continue  # a check box or an icon
        if x0 <= x + 2 and x1 >= x + w - 2 and y0 <= y + 1 and \
                y1 >= y + h - 1:
            cost = 0 if x1 - x0 > w + 30 * scale else 60 * scale
        elif x0 >= x + w - 4 * scale and \
                abs((y0 + y1) / 2 - (y + h / 2)) <= 0.35 * (y1 - y0):
            far = x0 - x - w  # labels often stand in a column of their own
            cost = 5 + (0.1 * far if far <= 260 * scale else far)
        elif abs(x0 - x) <= 26 * scale and \
                -3 * scale <= y0 - y - h <= 34 * scale and not _has_label(
                    rgb, (x0 + px, y0 + py, x1 - x0, y1 - y0), scale, pieces):
            cost = 12 + 3 * max(0, y0 - y - h)
        else:
            continue
        if cost <= 460 * scale and (best is None or cost < best[0]):
            best = (cost, (x0 + px, y0 + py, x1 - x0, y1 - y0))
    return best[1] if best else _area_of(rgb, box, scale, pieces)


def _area_of(rgb, box, scale, pieces):
    """The same for a field of many lines ("Comments"): just below its label
    or right of it, with the label at its top. Only an empty one (it may hold
    a hint): with more in it, it can as well be a list or a part of the page,
    and what is typed there would be taken for shortcuts."""
    import numpy as np
    part, px, py = around(rgb, box, scale, below=AREA_H + 40)
    x, y, w, h = box[0] - px, box[1] - py, box[2], box[3]
    for x0, y0, x1, y1 in find_boxes(part, scale, tallest=AREA_H):
        below = abs(x0 - x) <= 26 * scale and \
            -3 * scale <= y0 - y - h <= 34 * scale
        right = 0 <= x0 - x - w <= 260 * scale and \
            -4 * scale <= y - y0 <= 26 * scale
        edge = int(4 * scale)
        inside = part[y0 + edge:y1 - edge, x0 + edge:x1 - edge]
        if not (below or right) or y1 - y0 <= FIELD_H[1] * scale or \
                not inside.size:
            continue
        ink = abs(inside.astype(int) - np.median(inside, axis=(0, 1))) > 24
        found = x0 + px, y0 + py, x1 - x0, y1 - y0
        if ink.any(axis=2).mean() < 0.04 and (right or not _has_label(
                rgb, found, scale, pieces)):
            return found
    return None
