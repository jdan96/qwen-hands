"""Which steps start before the AI has read the sentence, judged on what an
engine heard: gym/voice_engines.py right ... --out RIGHT.jsonl, then

    python3 gym/voice_early.py RIGHT.jsonl [engine]

Names to choose from: the 30 programs of voice_lines.py. A sentence that
begins with "open" and one of them should start it; no other should."""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import qh_early  # noqa: E402
from voice_lines import NAMES  # noqa: E402

PROGRAMS = {"program": qh_early.Names((n[0], n[0]) for n in NAMES)}


def judge(row, loose=True):
    said = qh_early.first_step(row["text"], PROGRAMS, loose=False)
    step = qh_early.first_step(row["heard"], PROGRAMS, loose)
    if step and step.kind == "stop":
        step = step._replace(name="stop")
    if said and said.kind == "stop":
        said = said._replace(name="stop")
    if step is None:
        return "right: none" if said is None else "missed"
    return "right" if said and said.name == step.name else "WRONG"


def main():
    count, wrong = collections.Counter(), []
    for line in open(sys.argv[1], encoding="utf-8"):
        row = json.loads(line)
        if len(sys.argv) > 2 and row["engine"] != sys.argv[2]:
            continue
        for loose in (False, True):
            verdict = judge(row, loose)
            count[row["engine"], bool(row["words"]), row["condition"], loose,
                  verdict] += 1
            if verdict == "WRONG" and loose:
                wrong.append((row["engine"], row["text"], row["heard"]))
    print("%-16s %-6s %-7s %-6s %s" % (
        "engine", "hints", "sounds", "like", "right / missed / WRONG / "
        "no step and none expected"))
    for key in sorted({k[:4] for k in count}, key=str):
        print("%-16s %-6s %-7s %-6s %d / %d / %d / %d" % (
            *map(str, key), *(count[(*key, v)] for v in (
                "right", "missed", "WRONG", "right: none"))))
    for w in wrong:
        print("wrong: %s: said %r, heard %r" % w)


if __name__ == "__main__":
    main()
