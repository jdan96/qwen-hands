#!/usr/bin/env python3
"""Latency bench for qwen_hands.py (speed item S8).

Spawns qwen_hands.py as a subprocess in fake mode and measures tool
round-trips over the real MCP stdio path: wall-clock from sending the
JSON-RPC request line to receiving the response line. Nothing real is
touched: no screen capture, no pointer, no keys (QWEN_HANDS_FAKE).

Usage:
    python3 bench.py                  # full run
    python3 bench.py --quick          # short run (fewer iterations)
    python3 bench.py --json out.json  # also write machine-readable results
    python3 bench.py --real           # the real screen; only tools that look

Prints p50 / p95 / min / max per measurement in milliseconds. The
round-trip includes the server's deliberate sleeps (glide, click gap,
settle) and picture encoding, but no real grim capture or pointer
movement. Re-run after every speed item and compare before/after.
"""

import argparse
import json
import math
import os
import selectors
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(HERE, "qwen_hands.py")
sys.path.insert(0, HERE)
import qwen_hands  # noqa: E402  (for the fixture PNG helper)

FULL_ITERATIONS = 50
QUICK_ITERATIONS = 10
WARMUP = 3          # unmeasured calls before each measurement
IMAGE_SIZE = (1280, 720)
FAKE_ELEMENTS = [
    {"role": "push button", "name": "OK",
     "x": 100, "y": 200, "width": 50, "height": 30},
    {"role": "entry", "name": "Search",
     "x": 300, "y": 40, "width": 200, "height": 24},
    {"role": "menu item", "name": "New window",
     "x": 10, "y": 10, "width": 120, "height": 22},
]

# measurement name -> (tool, arguments); order is the bench order.
# `look` runs first so the click coordinates have a picture to map onto.
MEASUREMENTS = [
    ("look", "look", {}),
    ("move", "move", {"x": 640, "y": 360}),
    ("click 1pt (no look_after)", "click",
     {"points": [[640, 360]], "look_after": False}),
    ("click 1pt + look_after", "click",
     {"points": [[640, 360]], "look_after": True}),
    ("elements", "elements", {}),
]


# --real: nothing is clicked or typed, and only times are kept
REAL_MEASUREMENTS = [
    ("look", "look", {}),
    ("look small", "look", {"small": True}),
    ("windows", "windows", {}),
]


class BenchServer:
    """Starts qwen_hands.py as a subprocess in fake mode (like the test
    Server class, but standalone). Times one request/response round-trip
    per call."""

    def __init__(self, speed, tmp, real=False):
        self.log_path = os.path.join(tmp, "actions.jsonl")
        self.image_path = os.path.join(tmp, "picture.png")
        self.elements_path = os.path.join(tmp, "elements.json")
        # a private HOME so the speed file never touches the real ~/.config
        self.home = os.path.join(tmp, "home")
        os.makedirs(self.home)
        with open(self.image_path, "wb") as f:
            f.write(qwen_hands.png_bytes_from_size(*IMAGE_SIZE))
        with open(self.elements_path, "w", encoding="utf-8") as f:
            json.dump(FAKE_ELEMENTS, f)

        env = dict(os.environ)
        env["QWEN_HANDS_FAKE"] = self.log_path
        env["QWEN_HANDS_FAKE_IMAGE"] = self.image_path
        env["QWEN_HANDS_FAKE_ELEMENTS"] = self.elements_path
        env.pop("QWEN_HANDS_FAKE_IMAGE_", None)
        env["HOME"] = self.home
        env["QWEN_HANDS_SPEED"] = speed
        if real:
            for name in ("QWEN_HANDS_FAKE", "QWEN_HANDS_FAKE_IMAGE",
                         "QWEN_HANDS_FAKE_ELEMENTS"):
                del env[name]
            env["HOME"] = os.path.expanduser("~")
        self.proc = subprocess.Popen(
            [sys.executable, SERVER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env)
        self._sel = selectors.DefaultSelector()
        self._sel.register(self.proc.stdout, selectors.EVENT_READ)
        self._next_id = 0

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self._sel.close()

    def _send(self, obj):
        self.proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _recv(self, timeout=15):
        if not self._sel.select(timeout):
            raise RuntimeError("server did not answer within %ss" % timeout)
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read().decode("utf-8", "replace")
            raise RuntimeError("server closed stdout (exit %s):\n%s"
                               % (self.proc.returncode, err))
        return json.loads(line.decode("utf-8"))

    def handshake(self):
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": self._next_id,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18"}})
        resp = self._recv()
        if "result" not in resp:
            raise RuntimeError("initialize failed: %r" % resp)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def timed_call(self, tool, arguments):
        """One request/response round-trip, wall-clock in milliseconds."""
        self._next_id += 1
        request = {"jsonrpc": "2.0", "id": self._next_id,
                   "method": "tools/call",
                   "params": {"name": tool, "arguments": arguments}}
        t0 = time.perf_counter()
        self._send(request)
        resp = self._recv()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        result = resp.get("result")
        if result is None:
            raise RuntimeError("%s: no result: %r" % (tool, resp))
        if result.get("isError"):
            text = "".join(c.get("text", "") for c in result.get("content", []))
            raise RuntimeError("%s returned an error: %s" % (tool, text))
        return elapsed_ms

    def measure(self, tool, arguments, iterations):
        for _ in range(WARMUP):
            self.timed_call(tool, arguments)
        return [self.timed_call(tool, arguments) for _ in range(iterations)]


def percentile(samples_ms, q):
    """Nearest-rank percentile, e.g. q=0.5 -> p50."""
    ordered = sorted(samples_ms)
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[rank - 1]


def summarize(name, samples_ms):
    return {
        "n": len(samples_ms),
        "p50_ms": round(percentile(samples_ms, 0.50), 1),
        "p95_ms": round(percentile(samples_ms, 0.95), 1),
        "min_ms": round(min(samples_ms), 1),
        "max_ms": round(max(samples_ms), 1),
        "all_ms": [round(t, 1) for t in samples_ms],
    }


def run_bench(iterations, speed, real=False):
    results = {}
    with tempfile.TemporaryDirectory(prefix="qwen-hands-bench-") as tmp:
        server = BenchServer(speed, tmp, real)
        try:
            server.handshake()
            for name, tool, arguments in \
                    REAL_MEASUREMENTS if real else MEASUREMENTS:
                sys.stderr.write("measuring %s ...\n" % name)
                samples = server.measure(tool, arguments, iterations)
                results[name] = summarize(name, samples)
        finally:
            server.close()
    return results


def print_table(results, iterations, speed, real=False):
    print("qwen-hands latency bench")
    if real:
        print("path: stdio subprocess (real MCP path) | the real screen | %d "
              "iterations per measurement\n" % iterations)
    else:
        print("path: stdio subprocess (real MCP path) | fake mode | speed: %s"
              " | fixture picture: %dx%d | %d iterations per measurement"
              % (speed, IMAGE_SIZE[0], IMAGE_SIZE[1], iterations))
        print("round-trip = send request -> receive response (includes"
              " deliberate sleeps, no real device)\n")
    header = ("%-28s %4s %9s %9s %9s %9s"
              % ("measurement", "n", "p50 ms", "p95 ms", "min ms", "max ms"))
    print(header)
    print("-" * len(header))
    for name, r in results.items():
        print("%-28s %4d %9.1f %9.1f %9.1f %9.1f"
              % (name, r["n"], r["p50_ms"], r["p95_ms"],
                 r["min_ms"], r["max_ms"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true",
                        help="short run: %d iterations instead of %d"
                             % (QUICK_ITERATIONS, FULL_ITERATIONS))
    parser.add_argument("--iterations", type=int, default=None,
                        help="override the iteration count")
    parser.add_argument("--speed", default="fast",
                        help="QWEN_HANDS_SPEED value to bench (default: fast)")
    parser.add_argument("--real", action="store_true",
                        help="the real screen instead of fake mode; only "
                             "tools that look, nothing is clicked or typed")
    parser.add_argument("--json", metavar="FILE", default=None,
                        help="also write machine-readable results to FILE")
    args = parser.parse_args(argv)

    if args.iterations is not None:
        iterations = args.iterations
    else:
        iterations = QUICK_ITERATIONS if args.quick else FULL_ITERATIONS
    if iterations < 1:
        parser.error("--iterations must be >= 1")

    results = run_bench(iterations, args.speed, args.real)
    print_table(results, iterations, args.speed, args.real)

    payload = {
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "path": "stdio subprocess (real MCP path)",
        "mode": "real" if args.real else "fake",
        "speed": args.speed,
        "image": list(IMAGE_SIZE),
        "iterations": iterations,
        "results": results,
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        print("\nwrote %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())