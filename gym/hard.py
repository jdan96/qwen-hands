#!/usr/bin/env python3
"""Does naming a control by its words work in lettering that is hard to read?

    python3 gym/hard.py [-r REPO ...] [-k WORDS] [-v] [--ordinary]

Draws the screens of letters.py (and reads the pictures of --pictures) and
asks for every label by its words, for buttons in rows by the words next to
them, and for labels that are not there but look like ones that are. Counts
right, not found and WRONG, and the time of the first look and of the later
ones. Each repository works in a process of its own; they take turns, screen
by screen. Nothing real is looked at or clicked.
"""

import argparse
import collections
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


# -- the worker: one repository's Finder on one picture after the other ------

class Clock:
    """Real time, but waiting costs none: it is only counted."""

    def __init__(self):
        self.skipped = 0.0

    def __call__(self):
        return time.monotonic() + self.skipped

    def nap(self, seconds):
        self.skipped += seconds


def work(repo, threads, teach):
    sys.path[:0] = [repo, HERE]
    import numpy as np
    from PIL import Image
    import letters
    import qh_target
    import qh_text
    reader = qh_text.Reader(workers=threads)
    for line in sys.stdin:
        job = json.loads(line)
        if "picture" in job:
            im = Image.open(job["picture"]).convert("RGB")
            if job.get("zoom", 1) != 1:
                im = im.resize([int(v * job["zoom"]) for v in im.size],
                               Image.BICUBIC)
            frames, asks = [np.asarray(im)], job["asks"]
        else:
            how = job["screen"]
            s = letters.screen(*how)
            frames = [s.picture()]
            if how[2] in ("outline", "lively"):  # something always moves
                frames += [letters.screen(*how, frame=n).picture()
                           for n in range(1, 12)]
            asks = s.asks
        reader.known.clear()
        reader.program = job.get("name")  # every screen is another program
        clock, turn = Clock(), [0]

        def grab(rect=None):
            turn[0] += 1
            a = frames[turn[0] % len(frames)]
            if rect:
                x, y, w, h = (int(v) for v in rect)
                a = a[y:y + h, x:x + w]
            return a, 1.0
        height, width = frames[0].shape[:2]
        finder = qh_target.Finder(grab, lambda: (0, 0, width, height),
                                  lambda: False, clock.nap, reader=reader,
                                  clock=clock)
        out = []
        # a moving background never stands still, and a label that is not
        # there would be looked for in it 10 s long, each time anew
        wait = 1.2 if len(frames) > 1 else None
        for words, near, box in asks:
            start, waited = time.perf_counter(), clock.skipped
            try:
                t = finder.find([words], near and [near], wait_s=wait)
                got = [round(v) for v in t.box]
                why = t.note
            except qh_target.NotThere as e:
                got, why = None, str(e)
            took = time.perf_counter() - start
            if box is None:
                answer = "refused" if got is None else "WRONG"
            elif got is None:
                answer = "missed"
            else:
                x, y = t.x, t.y
                answer = "right" if box[0] - 12 <= x <= box[0] + box[2] + 12 \
                    and box[1] - 8 <= y <= box[1] + box[3] + 8 else "WRONG"
            if teach and answer == "missed":
                # the AI sees it, and clicks it by its place and its name
                finder.before_lesson((box[0] + box[2] / 2,
                                      box[1] + box[3] / 2), [words],
                                     near and [near])
                why = "%s [%s]" % (why, finder.learn())
            out.append([words, near, answer, round(took * 1000, 1),
                        round((clock.skipped - waited) * 1000), got,
                        (why or "")[:300]])
        print(json.dumps(out), flush=True)


# -- the pictures of a real program that were kept ---------------------------

def kept(path):
    """[(name, job)] from a file asks.json: {picture: {"zoom": [..],
    "asks": [[words, near, box or null]]}}, boxes in the picture's pixels."""
    with open(path, encoding="utf-8") as f:
        saved = json.load(f)
    out = []
    for name, it in saved.items():
        for zoom in it.get("zoom", [1]):
            asks = [[w, n, b and [v * zoom for v in b]]
                    for w, n, b in it["asks"]]
            out.append(("%s x%g" % (name, zoom), {
                "picture": os.path.join(os.path.dirname(path), name),
                "zoom": zoom, "asks": asks}))
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("-r", action="append", help="repository (several: they "
                   "take turns)")
    p.add_argument("-k", default="", help="only screens with these words, "
                   "separated by commas, in the name; ~word leaves out")
    p.add_argument("-v", action="store_true", help="show each one that was "
                   "not right")
    p.add_argument("--other", type=int, default=0, help="1, 2, ...: another "
                   "set of difficult windows")
    p.add_argument("--ordinary", action="store_true", help="the control")
    p.add_argument("--moving", action="store_true", help="windows where "
                   "something always moves")
    p.add_argument("--pictures", help="asks.json with kept pictures")
    p.add_argument("-o", help="write all answers to this file")
    p.add_argument("-t", type=int, default=2, help="threads that read; only "
                   "one repository works at a time")
    p.add_argument("--teach", action="store_true", help="a label that is "
                   "there but was not found is clicked by its place and "
                   "its name, once: what does that do for the others?")
    p.add_argument("--worker")
    a = p.parse_args()
    # never in the way of whoever works on this PC
    os.setpriority(os.PRIO_PROCESS, 0, 19)
    if a.worker:
        return work(a.worker, a.t, a.teach)
    import letters
    if a.pictures:
        jobs = kept(a.pictures)
    else:
        jobs = [(n, {"screen": how}) for n, how in (
            letters.ordinary_screens() if a.ordinary else
            letters.moving_screens() if a.moving else
            letters.all_screens(a.other))]
    words = [w for w in a.k.split(",") if w]
    only = [w for w in words if w[:1] != "~"]
    jobs = [(n, dict(j, name=n)) for n, j in jobs
            if (not only or any(w in n for w in only)) and
            not any(w[1:] in n for w in words if w[:1] == "~")]
    repos = [os.path.abspath(os.path.expanduser(r)) for r in
             a.r or [os.path.dirname(HERE)]]
    hands = [subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--worker", r, "-t",
         str(a.t)] + ["--teach"] * a.teach,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        for r in repos]
    names = [os.path.basename(r) for r in repos]
    total = [collections.defaultdict(collections.Counter) for _ in repos]
    first = [[] for _ in repos]
    later, waits = [[] for _ in repos], [[] for _ in repos]
    keep = []
    for n, (name, job) in enumerate(jobs):
        order = range(len(repos)) if n % 2 else range(len(repos))[::-1]
        for i in order:
            hands[i].stdin.write(json.dumps(job) + "\n")
            hands[i].stdin.flush()
            line = hands[i].stdout.readline()
            if not line:
                sys.exit("%s ended at %s" % (names[i], name))
            rows = json.loads(line)
            keep.append({"repo": names[i], "screen": name, "rows": rows})
            first[i].append(rows[0][3])
            later[i] += [r[3] for r in rows[1:] if r[2] == "right"]
            waits[i] += [r[3] for r in rows[1:]
                         if r[2] in ("refused", "missed")]
            for words, near, answer, took, wait, got, why in rows:
                kind = "near" if near else "alone"
                for key in ("all", kind, name.split("-")[0],
                            "font " + "".join(name.split("-")[1:2]),
                            "style " + "".join(name.split("-")[2:3])):
                    total[i][key][answer] += 1
                if a.v and answer in ("missed", "WRONG"):
                    print("%-8s %-22s %-7s %r near %r at %s: %s" % (
                        names[i][:8], name, answer, words, near, got,
                        why[:170]))
    for h in hands:
        h.stdin.close()
        h.wait()
    if a.o:
        with open(a.o, "w", encoding="utf-8") as f:
            json.dump(keep, f)
    keys = sorted({k for t in total for k in t}, key=lambda k: (
        k != "all", " " in k, k))
    print("\n%-16s" % "" + "".join("%36s" % n[:34] for n in names))
    print("%-16s" % "asked for" + "%36s" % "found  missed  WRONG  not there: ok"
          * len(names))
    for k in keys:
        if k in ("font ", "style "):
            continue
        cells = []
        for t in total:
            c = t[k]
            there = c["right"] + c["missed"]
            cells.append("%5d  %5d   %4d   %6d" % (
                c["right"], c["missed"], c["WRONG"], c["refused"]))
        print("%-16s" % k + "".join("%36s" % c for c in cells))

    def middle(v, q=0.5):
        v = sorted(v) or [0]
        return v[min(len(v) - 1, int(q * len(v)))]
    print()
    for i, n in enumerate(names):
        print("%-20s first look %5.0f ms (90%%: %.0f), a label found later "
              "%4.0f ms (90%%: %.0f), one that was not %4.0f ms (90%%: %.0f)"
              % (n, middle(first[i]), middle(first[i], 0.9), middle(later[i]),
                 middle(later[i], 0.9), middle(waits[i]),
                 middle(waits[i], 0.9)))


if __name__ == "__main__":
    main()
