""""Move this over there": joins the pointing words of a spoken sentence with
the places where the pointer was at that moment.

    pointed(words, trail) -> [Point]
        words: [(word, start, end)], trail: [(time, x, y)], one clock (s)
    told(text, points, under) -> the line for the AI, or ""

People do not point exactly when they speak: the pointer is mostly there
before the word, and at the end of a quick sentence it arrives after it. So a
word gets a place where the pointer rested, the nearest in time, and two
words that mean two places get two different rests when there are two.
Nothing here reads the screen, moves anything or knows a program.
"""

import re
import unicodedata
from collections import namedtuple

Point = namedtuple("Point", "index word x y")
Rest = namedtuple("Rest", "start end x y")

NEAR = ("this|these|here|"
        "esto|este|esta|estos|estas|aqui|aca|"
        "isto|estes|neste|nesta|nisto|deste|desta|disto|daqui|ca")
FAR = ("that|those|there|"
       "eso|ese|esa|esos|esas|aquello|aquel|aquella|aquellos|aquellas|ahi|"
       "alli|alla|"
       "isso|esse|essa|esses|essas|aquilo|aquele|aquela|aqueles|aquelas|"
       "nesse|nessa|nisso|naquele|naquela|naquilo|desse|dessa|disso|daquele|"
       "daquela|daquilo|ai|ali|la|dai|dali")
PLACES = frozenset("here there aqui aca ahi alli alla ca ai ali la daqui dai "
                   "dali".split())
POINTING = frozenset((NEAR + "|" + FAR).split("|"))
# after a pointing word: it names a time, not a place on the screen
TIMES = frozenset(
    "week weekend month year morning afternoon evening night time moment "
    "semana mes ano manana tarde noche mediodia fin momento vez dia "
    "manha noite altura".split())
# "that" that only joins two clauses: "say that I am late"
JOINS = frozenset("i you he she it we they my your his her our their the a an "
                  "is was there this i'm i'll it's we're they're".split())
STILL = 10       # px; a pointer that stays within so much is resting
MIN_REST = 0.08  # s
AIM = 150        # px; a correction of the aim is not longer
REACH = 1.2      # s; a rest further from the word does not belong to it
SAME = 0.6       # s; what giving two words the same rest costs
LEFT = 0.4       # s; what it costs that the pointer went on to another place
                 # right after the last pointing word: it went there to point


def bare(word):
    """Small letters without accents or marks around it."""
    word = unicodedata.normalize("NFD", word.lower())
    return re.sub(r"^[\W_]+|[\W_]+$", "", "".join(
        c for c in word if unicodedata.category(c) != "Mn"))


def pointing(words):
    """Which of the words point at something: their numbers."""
    plain, out = [bare(w) for w in words], []
    for i, word in enumerate(plain):
        after = plain[i + 1] if i + 1 < len(plain) else ""
        before = plain[i - 1] if i else ""
        if word not in POINTING or after in TIMES:
            continue
        # accents tell "está" (is) from "esta", "lá" (there) from "la" (the)
        written = unicodedata.normalize("NFC", words[i].lower())
        if word == "esta" and "á" in written:
            continue
        if word in ("la", "ca", "ai") and not re.search("[áíà]", written):
            continue
        if word == "that" and after in JOINS:
            continue
        if word == "there" and after in ("is", "are", "was", "were", "will"):
            continue
        if word in ("eso", "isso") and before in ("por", "e", "y"):
            continue  # "por eso": therefore
        out.append(i)
    return out


def mostly(points, axis, end):
    """The value that divides the time spent at these points in halves."""
    times = [b[0] - a[0] for a, b in zip(points, points[1:])] + [
        end - points[-1][0]]
    half, sofar = sum(times) / 2, 0.0
    for value, time in sorted(zip((p[axis] for p in points), times)):
        sofar += time
        if sofar >= half:
            return value


def rests(trail, until=0.0):
    """Where the pointer stood still: [Rest], in the order of time. A hand
    trembles, so still means: it stayed within a few pixels. A mouse that
    says nothing does not move: the last rest lasts until the sentence is
    over."""
    out, box, here = [], None, []

    def close(end):
        if end - here[0][0] >= MIN_REST:
            out.append(Rest(here[0][0], end, mostly(here, 1, end),
                            mostly(here, 2, end)))

    for t, x, y in trail:
        if x is None:  # it left, and nobody knows where it is
            if here:
                close(t)
            here = []
            continue
        if here:
            wider = (min(box[0], x), min(box[1], y),
                     max(box[2], x), max(box[3], y))
            if wider[2] - wider[0] <= STILL and wider[3] - wider[1] <= STILL:
                box = wider
                here.append((t, x, y))
                continue
            close(t)
        box, here = (x, y, x, y), [(t, x, y)]
    if here:
        close(max(until, trail[-1][0]))
    # a hand stops shortly before the thing, then corrects its aim: the
    # place is where it ended up
    joined = []
    for r in out:
        if joined and r.start - joined[-1].end < 0.15 and \
                joined[-1].end - joined[-1].start < 0.2 and \
                abs(r.x - joined[-1].x) + abs(r.y - joined[-1].y) < AIM:
            r = Rest(joined.pop().start, r.end, r.x, r.y)
        joined.append(r)
    return joined


def gap(rest, start, end):
    """How badly a rest fits a word said from start to end: 0 when the
    pointer rested during it, else the seconds between them. Arriving late is
    a little likelier than having left early."""
    if rest.end < start:
        return (start - rest.end) * 1.3
    return max(0.0, rest.start - end)


def pointed(words, trail):
    """The pointing words with their places. A word gets none when the
    pointer was never known around it."""
    which = pointing([w for w, _, _ in words])
    known = [p for p in trail if p[1] is not None]
    if not which or not known:
        return []
    stops = rests(trail, words[-1][2])
    if not stops:  # always in motion: where it was when the word ended
        return [Point(i, words[i][0], *min(
            known, key=lambda p: abs(p[0] - words[i][2]))[1:]) for i in which]
    # the cheapest way to give each word a rest, never going back in time
    best = {None: (0.0, [])}
    for n, i in enumerate(which):
        _, start, end = words[i]
        # "this one here" is one place; "this ... there" are two
        apart = n and i - which[n - 1] > 2
        after = {}
        for k, rest in enumerate(stops):
            cost = gap(rest, start, end)
            if cost > REACH:
                continue
            for j, (sofar, chosen) in best.items():
                if j is not None and j > k:
                    continue
                total = sofar + cost + (SAME if apart and j == k else 0)
                if k not in after or total < after[k][0]:
                    after[k] = total, chosen + [k]
        if after:
            best = after
        else:  # no rest near this word: it stays without a place
            best = {j: (c, chosen + [None])
                    for j, (c, chosen) in best.items()}
    over = words[which[-1]][2]

    def left(k):
        return 0 if k is None else LEFT * any(
            r.start < over + REACH / 2 for r in stops[k + 1:])
    chosen = min(best.items(), key=lambda v: v[1][0] + left(v[0]))[1][1]
    return [Point(i, words[i][0], stops[k].x, stops[k].y)
            for i, k in zip(which, chosen) if k is not None]


def told(points, under=None, place=None):
    """The line that goes to the AI with the sentence. under(x, y): the words
    at that place, when somebody can read them; place(x, y): the same place
    in the pixels the AI knows."""
    out = []
    for p in points:
        x, y = place(p.x, p.y) if place else (p.x, p.y)
        text = '"%s" at %d,%d' % (bare(p.word), round(x), round(y))
        what = under and under(p.x, p.y)
        out.append(text + (" (%s)" % what if what else ""))
    return "While speaking the user pointed: %s." % ", then ".join(
        out) if out else ""
