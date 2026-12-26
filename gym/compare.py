#!/usr/bin/env python3
"""Compare runs job by job: compare.py BASE RUN [RUN ...]. Seconds run from
the start of the model to the last answer of a tool; "out" is what the model
wrote, in tokens. Only later jobs (2 to 4) count: job 1 is the lesson."""
import glob
import json
import os
import sys


def rows(folder):
    out = {}
    with open(os.path.join(folder, "results.jsonl"), encoding="utf-8") as f:
        for r in map(json.loads, f):
            streams = glob.glob(os.path.join(
                folder, "*-%s-[0-9]*" % r["task"], "stream.jsonl"))
            if streams and "all_s" not in r:
                last = 0
                for line in open(streams[0], encoding="utf-8"):
                    j = json.loads(line)
                    parts = (j["m"].get("message") or {}).get("content")
                    if isinstance(parts, list) and any(
                            b.get("type") == "tool_result" for b in parts
                            if isinstance(b, dict)):
                        last = j["at"]
                    if j["m"].get("type") == "result":
                        r["out"] = j["m"]["usage"]["output_tokens"]
                r["all_s"] = last
            r["all_s"] = r.get("all_s", r.get("run_s"))
            if r["task"][-1] in "234":
                out[r["task"]] = r
    return out


runs = [rows(f) for f in sys.argv[1:]]
names = [os.path.basename(f.rstrip("/")) for f in sys.argv[1:]]
print("%-10s" % "job" + "".join("%36s" % n for n in names))
for task in sorted(runs[0]):
    print("%-10s" % task + "".join(
        "%36s" % ("%s %5.1f s %5s out %2s calls" % (
            "ok " if r[task]["right"] else "NO ", r[task]["all_s"],
            r[task].get("out", "-"), r[task].get("calls", "-")))[-36:]
        if task in r else "%36s" % "-" for r in runs))
both = [t for t in runs[0] if all(t in r and r[t]["right"] for r in runs)]
print("\nright: " + ", ".join("%s %d of %d" % (n, sum(
    x["right"] for x in r.values()), len(r)) for n, r in zip(names, runs)))
print("the %d jobs right in all: " % len(both) + ", ".join(
    "%s %.1f s, %s out" % (n, sum(r[t]["all_s"] for t in both), sum(
        r[t].get("out") or 0 for t in both)) for n, r in zip(names, runs)))
