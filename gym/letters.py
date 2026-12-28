"""Pictures of made-up programs in lettering that is hard to read, with what
each label says and where it is: pixel fonts at odd sizes, outlines, little
contrast, backgrounds that are coloured, busy or moving. And, as a control,
the same screens in ordinary fonts.

    python3 gym/letters.py OUT.png [KIND [FONT [STYLE]]]     look at one
    python3 gym/letters.py --all FOLDER                      all of them

hard.py measures with them. The fonts are the two drawn below and free ones of
this PC (console fonts, URW, DejaVu ...); what is not installed is left out.
Every picture comes out the same each time.
"""

import functools
import glob
import gzip
import os
import random
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

CONSOLE = "/usr/share/kbd/consolefonts/"

# -- two fonts of our own ---------------------------------------------------
# A line of characters, then the rows of their pixels. "small" draws the lower
# case as small capitals with odd shapes, as many games do; "block" has only
# capitals, five pixels high.

SMALL = """
A     B     C     D     E     F     G     H     I  J     K     L     M
.###. ####. .#### ####. ##### ##### .#### #...# # ...## #...# #.... #####
#...# #...# #.... #...# #.... #.... #.... #...# # ....# #..#. #.... #.#.#
#...# ####. #.... #...# ####. ####. #.### #...# # ....# ###.. #.... #.#.#
##### #...# #.... #...# #.... #.... #...# ##### # ....# #..#. #.... #.#.#
#...# #...# #.... #...# #.... #.... #...# #...# # #...# #...# #.... #...#
#...# #...# #.... #...# #.... #.... #...# #...# # #...# #...# #.... #...#
#...# ####. .#### ####. ##### #.... .#### #...# # .###. #...# ##### #...#

N     O     P     Q      R     S     T     U     V     W     X     Y     Z
.###. .###. ####. .###.. ####. .#### ##### #...# #...# #...# #...# #...# #####
#...# #...# #...# #...#. #...# #.... ..#.. #...# #...# #...# .#.#. #...# ....#
#...# #...# #...# #...#. #...# #.... ..#.. #...# #...# #.#.# ..#.. .#### ...#.
#...# #...# ####. #...#. ####. .###. ..#.. #...# #...# #.#.# ..#.. ....# ..#..
#...# #...# #.... #...#. #.#.. ....# ..#.. #...# .#.#. #.#.# ..#.. ....# .#...
#...# #...# #.... #..##. #..#. ....# ..#.. #...# .#.#. #.#.# .#.#. ....# #....
#...# .###. #.... .###.# #...# ####. ..#.. .###. ..#.. ##### #...# ####. #####

a    b    c    d    e    f    g    h    i j   k    l   m     n    o    p
.... #... .... ...# .... ..## .... #... . ... .... ... ..... .... .... ....
.... #... .... ...# .... .#.. .... #... . ... .... ... ..... .... .... ....
.### ###. .### .### .##. ###. .### ###. # ..# #..# #.. ##### ###. .##. ###.
#..# #..# #... #..# #..# .#.. #..# #..# # ..# #.#. #.. #.#.# #..# #..# #..#
#..# #..# #... #..# ###. .#.. #..# #..# # ..# ##.. #.. #.#.# #..# #..# #..#
#..# #..# #... #..# #... .#.. .### #..# # ..# #.#. #.. #.#.# #..# #..# ###.
.### ###. .### .### .### .#.. ...# #..# # ..# #..# ### #.#.# #..# .##. #...
.... .... .... .... .... .... ...# .... . #.# .... ... ..... .... .... #...
.... .... .... .... .... .... ###. .... . .#. .... ... ..... .... .... ....

q    r    s    t   u    v     w     x    y    z    0     1  2     3     4
.... .... .... .#. .... ..... ..... .... .... .... .###. ## ####. ####. #...#
.... .... .... .#. .... ..... ..... .... .... .... #...# .# ....# ....# #...#
.### #.## .### ### #..# #...# #.#.# #..# #..# #### #...# .# ....# ....# #...#
#..# ##.. #... .#. #..# #...# #.#.# .##. #..# ..#. #...# .# .###. .###. #####
#..# #... .##. .#. #..# #...# #.#.# .##. #..# .#.. #...# .# #.... ....# ....#
#..# #... ...# .#. #..# .#.#. #.#.# .##. .### #... #...# .# #.... ....# ....#
.### #... ###. .## .### ..#.. ##### #..# ...# #### .###. .# ##### ####. ....#
...# .... .... ... .... ..... ..... .... ...# .... ..... .. ..... ..... .....
...# .... .... ... .... ..... ..... .... ###. .... ..... .. ..... ..... .....

5     6     7     8     9     ( ) [ ] / . , : + - % ! ? '
##### .###. ##### .###. .###. .# #. ## ## ...# . . . ... ... #...# # ###. #
#.... #.... ....# #...# #...# #. .# #. .# ...# . . . ... ... ...#. # ...# #
####. ####. ...#. #...# #...# #. .# #. .# ..#. . . # .#. ... ...#. # ...# .
....# #...# ..#.. .###. .#### #. .# #. .# ..#. . . . ### ### ..#.. # .##. .
....# #...# .#... #...# ....# #. .# #. .# .#.. . . . .#. ... .#... # .#.. .
....# #...# .#... #...# ....# #. .# #. .# .#.. . # # ... ... .#... . .... .
####. .###. .#... .###. .###. .# #. ## ## #... # # . ... ... #...# # .#.. .
..... ..... ..... ..... ..... .. .. .. .. .... . # . ... ... ..... . .... .
"""

BLOCK = """
A    B    C   D    E   F   G    H    I J    K    L   M     N    O    P
.##. ###. ### ###. ### ### .### #..# # ...# #..# #.. ##.## #..# .##. ###.
#..# #..# #.. #..# #.. #.. #... #..# # ...# #.#. #.. #.#.# ##.# #..# #..#
#### ###. #.. #..# ##. ##. #.## #### # ...# ##.. #.. #.#.# #.## #..# ###.
#..# #..# #.. #..# #.. #.. #..# #..# # #..# #.#. #.. #...# #..# #..# #...
#..# ###. ### ###. ### #.. .### #..# # .##. #..# ### #...# #..# .##. #...

Q    R    S    T   U    V   W     X   Y   Z    0    1  2    3    4    5
.##. ###. .### ### #..# #.# #...# #.# #.# #### .##. ## ###. ###. #..# ####
#..# #..# #... .#. #..# #.# #...# #.# #.# ...# #..# .# ...# ...# #..# #...
#..# ###. .##. .#. #..# #.# #.#.# .#. .#. .##. #..# .# .##. .##. #### ###.
#.## #.#. ...# .#. #..# #.# #.#.# #.# .#. #... #..# .# #... ...# ...# ...#
.### #..# ###. .#. .##. .#. ##.## #.# .#. #### .##. .# #### ###. ...# ###.

6    7    8    9    ( ) [ ] / . , : + - % ! ? '
.##. #### .##. .##. .# #. ## ## ..# . . . ... ... #.# # ##. #
#... ...# #..# #..# #. .# #. .# ..# . . # .#. ... ..# # ..# .
###. ..#. .##. .### #. .# #. .# .#. . . . ### ### .#. # .#. .
#..# .#.. #..# ...# #. .# #. .# #.. . # # .#. ... #.. . ... .
.##. .#.. .##. .##. .# #. ## ## #.. # # . ... ... #.# # .#. .
"""


def drawn(text):
    """{character: rows of bits} of one of the fonts above."""
    out = {}
    for block in text.strip("\n").split("\n\n"):
        lines = block.split("\n")
        names, rows = lines[0].split(), [x.split() for x in lines[1:]]
        for i, c in enumerate(names):
            out[c] = np.array([[b == "#" for b in r[i]] for r in rows])
    tall = max(len(g) for g in out.values())
    out = {c: np.pad(g, ((0, tall - len(g)), (0, 0))) for c, g in out.items()}
    for c in "abcdefghijklmnopqrstuvwxyz":
        out.setdefault(c, out[c.upper()])
    return out


def console(name):
    """The same of a console font."""
    with gzip.open(CONSOLE + name) as f:
        data = f.read()
    if data[:2] == b"\x36\x04":
        mode, h = data[2], data[3]
        n, w, size, at = 512 if mode & 1 else 256, 8, h, 4
        table = data[at + n * size:] if mode & 6 else b""
        table = [table[i] | table[i + 1] << 8
                 for i in range(0, len(table) - 1, 2)]
        names, now, on = [], [], True
        for v in table:
            if v == 0xffff:
                names, now, on = names + [now], [], True
            elif v == 0xfffe:
                on = False
            elif on:
                now.append(v)
    elif data[:4] == b"\x72\xb5\x4a\x86":
        _, at, flags, n, size, h, w = struct.unpack("<7I", data[4:32])
        names = [[ord(c) for c in part.split(b"\xfe")[0].decode(
            "utf-8", "ignore")] for part in
            data[at + n * size:].split(b"\xff")[:n]] if flags & 1 else []
    else:
        h = len(data) // 256
        n, w, size, at, names = 256, 8, h, len(data) - 256 * h, []
    names = names or [[i] for i in range(n)]
    bits = np.unpackbits(np.frombuffer(data, np.uint8, n * size, at)).reshape(
        n, h, -1)[:, :, :w].astype(bool)
    out = {}
    for i, codes in enumerate(names[:n]):
        for v in codes:
            if 33 <= v < 127:
                used = np.flatnonzero(bits[i].any(axis=0))
                if len(used):
                    out.setdefault(chr(v), bits[i][:, used[0]:used[-1] + 1])
    return out


PIXEL = {  # name: what gives its characters
    "small": lambda: drawn(SMALL), "block": lambda: drawn(BLOCK)}
for _name, _file in (("thin6", "drdos8x6.psfu.gz"),
                     ("wide7", "gr737c-8x7.psfu.gz"),
                     ("medieval", "gr737b-9x16-medieval.psfu.gz"),
                     ("cafe", "cybercafe.fnt.gz"), ("slant", "t.fnt.gz"),
                     ("eight", "alt-8x8.gz"),
                     ("terminus", "Lat2-Terminus16.psfu.gz"),
                     ("thin16", "gr928-8x16-thin.psfu.gz")):
    if os.path.exists(CONSOLE + _file):
        PIXEL[_name] = functools.partial(console, _file)

TTF = {"script": ("Z003-MediumItalic.otf", 1.25),
       "bookman": ("URWBookman-DemiItalic.otf", 1.0),
       "gothic": ("URWGothic-Demi.otf", 1.0),
       "narrow": ("NimbusSansNarrow-Bold.otf", 1.05),
       # ordinary ones, the control
       "dejavu": ("DejaVuSans.ttf", 0.95),
       "adwaita": ("AdwaitaSans-Regular.ttf", 1.0),
       "liberation": ("LiberationSans-Regular.ttf", 1.0),
       "cantarell": ("Cantarell-VF.otf", 1.0)}
ORDINARY = ("dejavu", "adwaita", "liberation", "cantarell")


@functools.lru_cache(None)
def pixel_font(name):
    return PIXEL[name]()


@functools.lru_cache(None)
def _ttf_path(name):
    for folder in ("/usr/share/fonts", "/usr/local/share/fonts"):
        found = glob.glob(os.path.join(folder, "**", TTF[name][0]),
                          recursive=True)
        if found:
            return found[0]
    return None


@functools.lru_cache(None)
def _ttf(name, size):
    return ImageFont.truetype(_ttf_path(name), size)


def fonts():
    """The names of all fonts that are here."""
    return list(PIXEL) + [n for n in TTF if _ttf_path(n)]


def mask_of(text, font, size):
    """How much ink is on each pixel (0-1, h x w) of `text` in letters whose
    capitals are about `size` pixels high; pixel fonts in whole or broken
    multiples of theirs."""
    if font in PIXEL:
        glyphs = pixel_font(font)
        tall = len(next(iter(glyphs.values())))
        rows = np.flatnonzero(glyphs["H"].any(axis=1))
        cap = rows[-1] - rows[0] + 1
        gap = 1 if cap < 12 else 2
        cols = []
        for c in text:
            g = glyphs.get(c)
            cols += [np.zeros((tall, 3 if cap < 12 else 5), bool) if g is None
                     else g, np.zeros((tall, gap), bool)]
        a = np.concatenate(cols[:-1], axis=1) if cols else \
            np.zeros((tall, 1), bool)
        zoom = size / float(cap)
        if abs(zoom - round(zoom)) < 0.2:
            zoom = max(1, round(zoom))
        h, w = (max(1, int(round(n * zoom))) for n in a.shape)
        ys = np.minimum((np.arange(h) + 0.5) / zoom, a.shape[0] - 1).astype(int)
        xs = np.minimum((np.arange(w) + 0.5) / zoom, a.shape[1] - 1).astype(int)
        return a[ys][:, xs].astype(np.float32)
    f = _ttf(font, int(round(size * 1.38 * TTF[font][1])))
    x0, y0, x1, y1 = f.getbbox(text)
    im = Image.new("L", (max(1, x1 + 4), max(1, y1 + 4)))
    ImageDraw.Draw(im).text((2, 2), text, fill=255, font=f)
    return np.asarray(im, np.float32) / 255


# -- pictures ---------------------------------------------------------------

STYLES = {
    # panel, words, button, words on it, dim words, outline, background
    "wood": dict(panel=(151, 113, 74), ink=(250, 247, 238),
                 button=(255, 240, 210), on=(12, 10, 8), frame=(186, 128, 66)),
    "night": dict(panel=(28, 32, 48), ink=(214, 222, 240),
                  button=(58, 92, 150), on=(240, 244, 255),
                  frame=(98, 132, 190)),
    "pale": dict(panel=(196, 200, 206), ink=(150, 154, 163),
                 button=(208, 212, 219), on=(158, 163, 173),
                 frame=(176, 181, 190)),       # little contrast
    "candy": dict(panel=(228, 92, 140), ink=(255, 226, 92),
                  button=(64, 196, 178), on=(120, 24, 92),
                  frame=(250, 250, 250)),
    "outline": dict(panel=None, ink=(255, 255, 255), button=(70, 140, 60),
                    on=(255, 255, 255), frame=(24, 44, 20),
                    outline=(16, 16, 20)),    # on a busy background
    "sunset": dict(panel="gradient", ink=(255, 250, 240),
                   button=(120, 40, 60), on=(255, 236, 200),
                   frame=(60, 16, 34)),
    "smooth": dict(panel=(52, 60, 58), ink=(236, 240, 232),
                   button=(90, 104, 98), on=(248, 250, 244),
                   frame=(140, 156, 148), blur=0.8),  # enlarged softly
    "lively": dict(panel=(151, 113, 74), ink=(250, 247, 238),
                   button=(255, 240, 210), on=(12, 10, 8),
                   frame=(186, 128, 66), lively=True),  # beside things that fly
    "paper": dict(panel=(250, 250, 250), ink=(36, 36, 40),
                  button=(236, 236, 238), on=(30, 30, 34),
                  frame=(190, 190, 196)),     # an ordinary program
    "slate": dict(panel=(42, 46, 50), ink=(228, 230, 232),
                  button=(66, 72, 78), on=(238, 240, 242),
                  frame=(96, 102, 110)),      # an ordinary dark one
}
W, H = 1120, 720


def busy(seed, w=W, h=H):
    """Ground, grass, leaves: a background full of edges."""
    r = np.random.RandomState(seed)
    a = np.zeros((h, w, 3), np.uint8)
    a[:] = (86, 112, 84)
    im = Image.fromarray(a)
    d = ImageDraw.Draw(im)
    for _ in range(420):
        x, y, s = r.randint(0, w), r.randint(0, h), r.randint(6, 46)
        c = tuple(int(v) for v in np.array(
            [(98, 134, 74), (120, 96, 66), (70, 98, 110), (168, 92, 52),
             (60, 84, 58)][r.randint(5)]) + r.randint(-14, 14))
        if r.randint(2):
            d.polygon([(x + int(v), y + int(u)) for v, u in
                       r.randint(-s, s, (5, 2))], fill=c)
        else:
            d.rectangle((x, y, x + s, y + s // 2), fill=c)
    return np.asarray(im)


class Screen:
    """A picture (h x w x 3), and what is on it: labels [(words, box)], and
    asks [(words, near, box or None)]: None when it is not there."""

    def __init__(self, style, seed=0, frame=0, scale=1.0):
        self.style, self.scale = STYLES[style], scale
        self.labels, self.asks = [], []
        w, h = int(W * scale), int(H * scale)
        if self.style["panel"] is None:
            wide = busy(seed, w + 240, h)
            at = 7 * frame % 240     # it slides by, picture after picture
            self.a = wide[:, at:at + w].copy()
        elif self.style["panel"] == "gradient":
            y, x = np.mgrid[0:h, 0:w]
            self.a = np.stack([110 + 90 * y // h, 40 + 50 * x // w,
                               90 + 40 * (h - y) // h], 2).astype(np.uint8)
        else:
            self.a = np.empty((h, w, 3), np.uint8)
            self.a[:] = self.style["panel"]
        self.a = self.a.astype(np.float32)
        self.frame, self.seed = frame, seed

    def box(self, x, y, w, h, fill, frame=None, side=2):
        x, y, w, h, side = (int(round(v * self.scale))
                            for v in (x, y, w, h, side))
        if frame is not None:
            self.a[y:y + h, x:x + w] = frame
            self.a[y + side:y + h - side, x + side:x + w - side] = fill
        else:
            self.a[y:y + h, x:x + w] = fill

    def write(self, text, x, y, font, size, ink, middle=False, note=True):
        """The box (x, y, w, h) of the words, in pixels of the picture."""
        m = mask_of(text, font, size * self.scale)
        ys, xs = np.flatnonzero(m.any(axis=1)), np.flatnonzero(m.any(axis=0))
        x, y = int(round(x * self.scale)), int(round(y * self.scale))
        cap = mask_of("H", font, size * self.scale)
        top = np.flatnonzero(cap.any(axis=1))
        if middle:       # x, y is the middle of its capitals
            x -= (int(xs[-1]) + int(xs[0])) // 2
            y -= (int(top[0]) + int(top[-1]) + 1) // 2
        else:
            y -= int(top[0])
        y, x = max(3, y), max(3, x)
        h, w = m.shape
        m = m[:self.a.shape[0] - y - 3, :self.a.shape[1] - x - 3]
        h, w = m.shape
        place = np.s_[y - 3:y + h + 3, x - 3:x + w + 3]
        m = np.pad(m, 3)
        if self.style.get("outline"):
            n = max(1, int(round(size * self.scale / 8.0)))
            wide = np.asarray(Image.fromarray((m * 255).astype(
                np.uint8)).filter(ImageFilter.MaxFilter(2 * n + 1)),
                np.float32) / 255
            self._ink(place, wide, self.style["outline"])
        if self.style.get("blur"):
            m = np.asarray(Image.fromarray((m * 255).astype(np.uint8)).filter(
                ImageFilter.GaussianBlur(self.style["blur"] * self.scale)),
                np.float32) / 255
        self._ink(place, m, ink)
        box = (x + int(xs[0]), y + int(ys[0]), int(xs[-1] - xs[0]) + 1,
               int(ys[-1] - ys[0]) + 1)
        if note:
            self.labels.append((text, box))
        return box

    def _ink(self, place, m, colour):
        part = self.a[place]
        part[:] = part * (1 - m[..., None]) + np.array(
            colour, np.float32) * m[..., None]

    def button(self, text, x, y, w, h, font, size, off=False, note=True):
        s = self.style
        fill, ink, frame = (np.array(s[k], np.float32)
                            for k in ("button", "on", "frame"))
        if off:
            ink = fill * 0.75 + ink * 0.25
        self.box(x, y, w, h, fill, frame)
        return self.write(text, x + w / 2.0, y + h / 2.0, font, size, ink,
                          middle=True, note=note)

    def picture(self):
        a = np.clip(self.a, 0, 255).astype(np.uint8)
        if self.style.get("lively"):
            self._fly(a)
        return a

    def _fly(self, a):
        """Leaves and numbers that fly about where no label is."""
        h, w = a.shape[:2]
        free = np.ones((h, w), bool)
        for x, y, bw, bh in [b for _, b in self.labels] + [
                b for _, _, b in self.asks if b]:
            free[max(0, int(y) - 12):int(y + bh) + 12,
                 max(0, int(x) - 14):int(x + bw) + 14] = False
        r = random.Random("fly-%d" % self.seed)
        im = Image.fromarray(a)
        d = ImageDraw.Draw(im)
        for _ in range(60):
            size = r.randint(14, 30)
            x, y = r.randint(0, w), r.randint(0, h)
            dx, dy = r.choice((-9, -5, 6, 11)), r.choice((-7, 4, 8))
            colour = tuple(r.randint(40, 250) for _ in range(3))
            say = r.random() < 0.3 and str(r.randint(2, 99999))
            x = (x + dx * self.frame) % w
            y = (y + dy * self.frame) % h
            if x + 2 * size < w and y + 2 * size < h and \
                    free[y:y + 2 * size, x:x + 2 * size].all():
                if say:
                    d.text((x, y), say[:2 * size // 8], fill=colour)
                else:
                    d.polygon([(x, y + size), (x + size, y),
                               (x + 2 * size, y + size // 2),
                               (x + size, y + 2 * size)], fill=colour)
        a[:] = np.asarray(im)


def shop(s, font, rnd, size=14):
    """Rows of things to buy, each with the same buttons."""
    names = rnd.sample([
        "Ice Fertilizer", "Ice Marketing", "Nuclear Fuel", "Blowing Power",
        "More Coins", "Hit Damage", "Hit Speed", "Offline Crunches",
        "Offline Coins", "Unlock Scrolls", "Unlock Mulch", "Trade Boost",
        "Lava Fertilizer", "Golden Gloves", "Golden Globes", "Critical Chance",
        "Critical Damage", "Bigger Pockets", "Faster Pickup", "Lucky Charm"],
        7)
    ink = s.style["ink"]
    s.write(rnd.choice(["Ice Shop", "Lava Shop", "Market"]), 60, 24, font,
            size + 3, ink)
    rows = []
    for i, name in enumerate(names):
        y = 78 + 78 * i
        level = "(%d/50)" % rnd.randint(1, 49)
        s.box(26, y, 22, 22, (200, 60 + 20 * i, 80), (30, 30, 30))
        title = s.write("%s %s" % (name, level), 62, y + 2, font, size, ink)
        s.write(rnd.choice(["Gives +%d per level.", "Adds %d more each time.",
                            "Costs %d points."]) % rnd.randint(2, 90), 62,
                y + 6 + int(size * 1.7), font, size - 4 if size > 13 else size,
                ink)
        s.write("%.2f %s" % (rnd.uniform(1, 900), rnd.choice("mbt")), 560,
                y + 2, font, size, ink)
        off = i == 2
        buttons = {}
        if i != 4:     # one row has nothing to buy
            buttons["Buy"] = s.button("Buy", 700, y - 8, 90, 32, font,
                                      size - 2, off)
            buttons["Buy max"] = s.button("Buy max", 794, y - 8, 120, 32, font,
                                          size - 2, off)
        buttons["On"] = s.button("On", 938, y - 8, 66, 32, font, size - 2)
        buttons["Inf"] = s.button("Inf", 1010, y - 8, 66, 32, font, size - 2)
        rows.append((name, title, buttons))
    down = s.button("Refresh", 60, 640, 150, 34, font, size - 2)
    s.asks.append(("Refresh", None, down))
    for i, (name, title, buttons) in enumerate(rows):
        s.asks.append((name, None, title))
        for words in ("Buy", "Buy max", "On", "Inf"):
            s.asks.append((words, name, buttons.get(words)))
    missing = [n for n in ("Hit Damage", "Hit Speed", "Golden Gloves",
                           "Golden Globes", "Offline Coins", "Ice Marketing",
                           "Lucky Charm") if n not in names]
    for name in missing[:3]:
        s.asks.append((name, None, None))
        s.asks.append(("Buy max", name, None))
    for words in ("Buy min", "Bug max", "Buy all", "Sell max", "Off", "Info",
                  "Refuse", "Confirm"):
        s.asks.append((words, None, None))


def menu(s, font, rnd, size=18):
    """A list of commands, some of which look alike."""
    words = rnd.sample(["Continue", "New game", "Load game", "Save game",
                        "Options", "Controls", "Credits", "Tutorial", "Quit",
                        "Statistics", "Achievements", "Languages",
                        "Multiplayer", "Workshop"], 9)
    ink = s.style["ink"]
    s.write("Main menu", 470, 40, font, size + 6, ink)
    for i, w in enumerate(words):
        box = s.write(w, 560, 120 + 58 * i, font, size, ink, middle=True) \
            if i % 2 else s.button(w, 430, 100 + 58 * i, 260, 40, font, size)
        s.asks.append((w, None, box))
    for w in ("Lead game", "Now game", "Load gone", "Quiz", "Edits",
              "Safe game", "Cancel", "Start", "Notes", "Delete"):
        s.asks.append((w, None, None))
    for w in ("Options", "Controls", "Credits", "Tutorial", "Quit"):
        if w not in words:
            s.asks.append((w, None, None))


def settings(s, font, rnd, size=15):
    """Names, and on their line what they are set to."""
    names = rnd.sample(["Music", "Sound effects", "Full screen",
                        "Vertical sync", "Show damage", "Show names",
                        "Auto save", "Screen shake", "Subtitles",
                        "Particles", "Mouse look", "Chat filter"], 8)
    ink = s.style["ink"]
    s.write("Settings", 80, 26, font, size + 5, ink)
    for i, name in enumerate(names):
        y = 92 + 62 * i
        label = s.write(name, 90, y, font, size, ink)
        s.asks.append((name, None, label))
        for k, word in enumerate(("Off", "On")):
            box = s.button(word, 640 + 120 * k, y - 10, 100, 36, font, size)
            s.asks.append((word, name, box))
        s.asks.append(("Auto", name, None))
    for i, word in enumerate(("Save", "Cancel", "Reset all")):
        s.asks.append((word, None, s.button(word, 560 + 170 * i, 640, 150, 40,
                                            font, size)))
    for word in ("Safe", "Same", "Reset", "Apply", "Can", "Close", "Lave",
                 "Concert"):
        s.asks.append((word, None, None))
    for name in ("Music", "Subtitles", "Particles", "Mouse look"):
        if name not in names:
            s.asks.append(("On", name, None))


def bag(s, font, rnd, size=13):
    """Things whose names differ in one word or one letter."""
    names = rnd.sample(["Iron Sword", "Iron Shield", "Ice Sword", "Old Sword",
                        "Iron Sword +1", "Red Potion", "Bed Potion",
                        "Gold Ring", "Cold Ring", "Bone Key", "Stone Key",
                        "Leather Boots", "Feather Boots", "Magic Lamp"], 9)
    ink = s.style["ink"]
    s.write("Bag", 70, 24, font, size + 4, ink)
    rows = []
    for i, name in enumerate(names):
        y = 80 + 60 * i
        label = s.write(name, 80, y, font, size, ink)
        buttons = {w: s.button(w, 500 + 130 * k, y - 10, 118, 34, font, size)
                   for k, w in enumerate(("Use", "Sell", "Drop"))}
        rows.append((name, label, buttons))
    for name, label, buttons in rows:
        s.asks.append((name, None, label))
        for w in ("Use", "Sell", "Drop"):
            s.asks.append((w, name, buttons[w]))
        s.asks.append(("Give", name, None))
    for name in ("Red Potion", "Bed Potion", "Gold Ring", "Cold Ring",
                 "Iron Sword +1", "Ice Shield", "Bone Kex", "Iron Sward"):
        if name not in names:
            s.asks.append((name, None, None))
            s.asks.append(("Sell", name, None))


KINDS = {"shop": shop, "menu": menu, "settings": settings, "bag": bag}


def screen(kind, font, style, seed=0, frame=0, scale=1.0, grow=0):
    """One Screen. The same seed gives the same words in every lettering."""
    s = Screen(style, seed, frame, scale)
    size = {"shop": 14, "menu": 18, "settings": 15, "bag": 13}[kind]
    KINDS[kind](s, font, random.Random("%s-%d" % (kind, seed)), size + grow)
    return s


def all_screens(other=0):
    """[(name, how to draw it: arguments of screen())]: difficult ones.
    other: 1, 2, ... for as many sets of other windows, to see whether what
    was tuned on one set holds for the next."""
    out, n = [], 0
    hard = [f for f in fonts() if f not in ORDINARY]
    styles = ["wood", "night", "pale", "candy", "outline", "sunset", "smooth"]
    for i, font in enumerate(hard):
        for k, kind in enumerate(KINDS):
            for j in range(2):
                style = styles[(i + 2 * k + 3 * j + other) % len(styles)]
                out.append(("%s-%s-%s" % (kind, font, style),
                            (kind, font, style, i + 5 * j + 100 * other)))
                n += 1
    return out


def moving_screens():
    """Windows that never stand still: letters before a background that
    slides by, and panels beside things that fly about."""
    fonts_ = [f for f in fonts()]
    return [("%s-%s-%s" % (kind, font, style), (kind, font, style, 40 + i))
            for i, font in enumerate(fonts_)
            for kind, style in (
                (list(KINDS)[i % 4], "outline"),
                (list(KINDS)[(i + 1) % 4], "lively"))]


def ordinary_screens():
    """The control: ordinary fonts on plain windows."""
    return [("%s-%s-%s" % (kind, font, style), (kind, font, style, 20 + i))
            for i, font in enumerate(f for f in ORDINARY if f in fonts())
            for kind in KINDS for style in ("paper", "slate")]


def main(argv):
    if argv[:1] == ["--all"]:
        os.makedirs(argv[1], exist_ok=True)
        for name, how in all_screens() + ordinary_screens():
            Image.fromarray(screen(*how).picture()).save(
                os.path.join(argv[1], name + ".png"))
        return
    kind, font, style = (argv[1:] + ["shop", "small", "wood"][
        len(argv) - 1:])[:3]
    Image.fromarray(screen(kind, font, style).picture()).save(argv[0])


if __name__ == "__main__":
    main(sys.argv[1:])
