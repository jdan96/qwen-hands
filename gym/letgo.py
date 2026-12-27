#!/usr/bin/env python3
"""How fast do the hands let go when the user takes the mouse? On the hidden
desktop with a simulated hand, two versions by turns:

    python3 gym/letgo.py OLD_FOLDER [RUNS]

From the first count of the user's movement to the last thing the hands send,
and how many things they send in that time."""
import json
import os
import statistics
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lab  # noqa: E402

TEXT = "The quick brown fox jumps over the lazy dog. " * 6
SPOTS = [[300, 480], [600, 300], [120, 300], [560, 480]] * 6  # all empty
# what the hands do, and the user's hand: (pixels, seconds)
WORK = {"typing": ("type_text", {"field": "Name", "text": TEXT}),
        "moving": ("click", {"points": SPOTS})}
HANDS = {"quick": (420, 0.35), "gentle": (260, 0.9)}


def once(repo, folder, work, hand):
    os.makedirs(folder, exist_ok=True)
    window = lab.Window("Orders", (60, 120, 700, 560), folder)
    hands = lab.Hands(folder, repo=repo)
    try:
        lab.sway('[title="^Orders$"] focus')
        hands.call("look")
        tool, args = WORK[work]
        began = time.monotonic()
        hands.start(tool, look_after=False, **args)
        kind = "k" if work == "typing" else "b"
        if not lab.until(lambda: sum(w[0] == kind for _, w in
                                     hands.sent(began)) > 9, 8):
            raise RuntimeError("the hands did not begin")
        pixels, seconds = HANDS[hand]
        x, y = hands.user.where()
        hands.user.move(x + (pixels if x < 800 else -pixels), y + 40, seconds)
        first = hands.user.first
        time.sleep(0.3)
        last, count = first, 0
        for t, what in hands.sent(first):
            if what[0] in "kb" and what.endswith(" 0"):
                continue  # a key that goes up does nothing
            if t - last > 0.25:
                break  # it has gone on by itself
            last, count = t, count + 1
        return round(1000 * (last - first)), count
    finally:
        hands.close()
        window.close()
        for pid in lab.bubbles():
            os.kill(pid, 15)


def main():
    if not os.environ.get("LAB_IN"):
        folder = os.environ.get("LAB_OUT") or tempfile.mkdtemp("-letgo")
        return lab.main(["env", "LAB_IN=" + folder, "QWEN_HANDS_SOUND=0",
                         sys.executable, os.path.abspath(__file__)] +
                        sys.argv[1:])
    old, runs = os.path.abspath(sys.argv[1]), int((sys.argv[2:] or [5])[0])
    got = {}
    for n in range(runs):
        for work in WORK:
            for hand in HANDS:
                for name, repo in (("old", old), ("new", lab.REPO))[::1 if n % 2 else -1]:
                    folder = os.path.join(os.environ["LAB_IN"], "%s-%s-%s-%d" %
                                          (name, work, hand, n))
                    ms, count = once(repo, folder, work, hand)
                    got.setdefault((work, hand, name), []).append((ms, count))
                    print(json.dumps([work, hand, name, ms, count]), flush=True)
    for key, rows in sorted(got.items()):
        times, counts = zip(*rows)
        print("%-7s %-7s %s: let go after %3.0f ms (%d to %d), %3.0f things "
              "sent meanwhile, %d runs" % (*key, statistics.median(times), min(
                  times), max(times), statistics.median(counts), len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
