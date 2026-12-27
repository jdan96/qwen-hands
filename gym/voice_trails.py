"""How often does qh_this give a pointing word the right place? People are
simulated: sentences with one to three pointing words, a hand that moves like
a hand (fast in the middle, a small correction at the end, a tremble while it
rests) and that arrives before, during or after the word.

    python3 gym/voice_trails.py [people]

How long before the word the hand arrives is an assumption, not a measurement
of the user, so there are several. The plain rules it is compared with take
the pointer's place at the start, the middle or the end of the word.
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import qh_this  # noqa: E402

SENTENCES = [
    "delete this", "open that one", "copy this and paste it there",
    "move this file over there", "put these photos in here",
    "what is this and what is that", "mueve este archivo alli",
    "copia esto y pegalo ahi", "borra eso", "pon esto aqui y eso alli",
    "copia isto e cola ali", "poe este arquivo naquela pasta",
    "apaga isso", "move this one here to that folder"]
RADIUS = 20  # px: half of a small button
# (seconds the hand arrives before the word, how much that varies)
HANDS = {"long before": (0.8, 0.4), "just before": (0.25, 0.35),
         "with the word": (0.0, 0.25), "after the word": (-0.35, 0.25),
         "any time": (0.1, 0.7)}


def hand(targets, rnd, rate):
    """targets: [(when the pointer arrives, x, y)] -> trail"""
    trail, x, y = [], rnd.uniform(0, 2560), rnd.uniform(0, 1440)
    t = -0.6
    end = targets[-1][0] + 0.8

    def rest(until):
        nonlocal t
        while t < until:
            if rnd.random() < 0.15:  # a mouse that rests says little
                trail.append((t, x + rnd.gauss(0, .8), y + rnd.gauss(0, .8)))
            t += 1 / rate

    trail.append((t, x, y))
    for arrive, tx, ty in targets:
        far = ((tx - x) ** 2 + (ty - y) ** 2) ** .5
        takes = 0.18 + 0.09 * max(0, (far / 40) ** .5)
        begin = max(t + 0.05, arrive - takes)
        rest(begin)
        takes = max(0.15, arrive - begin)
        # to somewhere near, then the correction
        nx = tx + rnd.gauss(0, 0.04 * far)
        ny = ty + rnd.gauss(0, 0.04 * far)
        for (ax, ay), (bx, by), long in (((x, y), (nx, ny), takes * .8),
                                         ((nx, ny), (tx, ty), takes * .2)):
            start = t
            while t < start + long:
                s = (t - start) / long
                k = s ** 3 * (10 - 15 * s + 6 * s * s)
                trail.append((t, ax + (bx - ax) * k, ay + (by - ay) * k))
                t += 1 / rate
        x, y = tx, ty
        trail.append((t, x, y))
    rest(end)
    return trail


def person(rnd, before=0.25, varies=0.35):
    said, words, t, targets, want = rnd.choice(SENTENCES), [], 0.0, [], []
    pace = rnd.uniform(0.7, 1.4)
    for w in said.split():
        long = pace * (0.12 + 0.045 * len(w))
        words.append((w, t, t + long))
        t += long + pace * 0.04 + (rnd.random() < .08) * rnd.uniform(.2, .7)
    last = None
    for i in qh_this.pointing([w for w, _, _ in words]):
        if last is not None and i - last <= 2:
            want.append(want[-1])  # "this one here": the same thing
        else:
            arrive = words[i][1] - rnd.gauss(before, varies)
            if targets:
                arrive = max(arrive, targets[-1][0] + 0.45)
            targets.append((arrive, rnd.uniform(20, 2540),
                            rnd.uniform(20, 1420)))
            want.append(targets[-1][1:])
        last = i
    return words, hand(targets, rnd, rnd.choice([125, 500, 1000])), want


def at(trail, when):
    place = trail[0]
    for p in trail:
        if p[0] > when:
            break
        place = p
    return place[1:]


def rates(people, before, varies):
    """{rule: share of pointing words that got the right place}"""
    rnd, asked = random.Random(11), 0
    right = dict.fromkeys(("start", "middle", "end", "qh_this"), 0)
    for _ in range(people):
        words, trail, want = person(rnd, before, varies)
        which = qh_this.pointing([w for w, _, _ in words])
        found = {p.index: (p.x, p.y) for p in qh_this.pointed(words, trail)}
        for i, place in zip(which, want):
            asked += 1
            _, a, b = words[i]
            for rule, got in (("start", at(trail, a)),
                              ("middle", at(trail, (a + b) / 2)),
                              ("end", at(trail, b)),
                              ("qh_this", found.get(i, (-99, -99)))):
                right[rule] += ((got[0] - place[0]) ** 2 +
                                (got[1] - place[1]) ** 2) ** .5 <= RADIUS
    return {k: n / asked for k, n in right.items()}, asked


def main(people=2000):
    print("%-16s %6s  place at the word's   qh_this" % ("the hand comes",
                                                         "words"))
    print("%-16s %6s  start  middle  end" % ("", ""))
    for name, hand_ in HANDS.items():
        r, asked = rates(people, *hand_)
        print("%-16s %6d  %4.1f   %4.1f    %4.1f    %4.1f %%" % (
            name, asked, *(100 * r[k] for k in ("start", "middle", "end",
                                                "qh_this"))))


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
