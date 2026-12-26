#!/usr/bin/env python3
"""Run every test, one process per test class, a few at a time.

    python3 runtests.py            all tests
    python3 runtests.py review sandbox     only files with these words in the name

The tests use fake mode: they never touch your mouse, keyboard or screen.
"""

import glob
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))


def run(job):
    folder, name = job
    p = subprocess.run([sys.executable, "-m", "unittest", name], cwd=folder,
                       capture_output=True, text=True, timeout=180,
                       # the same everywhere: they were written on niri
                       env=dict(os.environ, QWEN_HANDS_DESKTOP="niri"))
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    skipped = re.search(r"skipped=(\d+)", p.stderr)
    return name, p.returncode, int(ran[1]) if ran else 0, \
        int(skipped[1]) if skipped else 0, p.stderr


def main():
    jobs = []
    for path in sorted(glob.glob(os.path.join(HERE, "test_*.py")) +
                       glob.glob(os.path.join(HERE, "capture", "test_*.py"))):
        module = os.path.basename(path)[:-3]
        if sys.argv[1:] and not any(w in module for w in sys.argv[1:]):
            continue
        with open(path, encoding="utf-8") as f:
            parts = re.split(r"^class (\w+)", f.read(), flags=re.M)
        for name, body in zip(parts[1::2], parts[2::2]):
            if re.search(r"^    def test_", body, re.M):
                jobs.append((os.path.dirname(path), module + "." + name))
    start, total, skips, bad = time.monotonic(), 0, 0, []
    workers = max(2, min(6, (os.cpu_count() or 2) // 2))  # some measure time
    with ThreadPoolExecutor(workers) as pool:
        for name, code, ran, skipped, text in pool.map(run, jobs):
            total, skips = total + ran, skips + skipped
            # 5: Python 3.12+ when a class had nothing to run
            if code not in (0, 5):
                bad.append(name)
                print("=== %s\n%s" % (name, text))
    print("%d tests in %.0f s, %d skipped, %s" % (
        total, time.monotonic() - start, skips,
        "FAILED: " + ", ".join(bad) if bad else "all passed"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
