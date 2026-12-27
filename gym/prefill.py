#!/usr/bin/env python3
"""One call prepares the later jobs from how the first one went. Either whole
plans, which then run without a model, or (--functions) functions with blanks:
the model still does every later job, but sends names and values with `do`.

    python3 gym/prefill.py BASE OUT [-m MODEL] [--functions] [program ...]

BASE is a folder made by ask.py: it holds what the model did for job 1. Each
draft may only use what that run saw, so this shows what one look at a
program is worth. The code knows nothing about the programs."""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import ask
from series import SERIES

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(1, os.path.dirname(HERE))
import qh_prepared  # noqa: E402

RULES = """Below is what a model did, call by call, to carry out JOB 1 in a \
program, with the text answers of the tools. Write the calls for each of the \
other jobs. Each starts with the same program freshly opened, in the state \
JOB 1 started from. Nobody corrects you while a plan runs, so prefer targets \
named by their words ("text", "field") over points, as a place that was right \
in JOB 1 may be wrong now. Steps wait by themselves until their words are on \
the screen. Leave out detours, looks and checks. Use as few calls as you can: \
one run_actions can hold a whole job. The calls run in order and stop at the \
first error.

Answer with JSON only: {"2": [["run_actions", {"actions": [...], \
"look_after": false}]], "3": [...], ...}"""


FUNCTIONS = """Below is what a model did, call by call, to carry out JOB 1 in \
a program, with the text answers of the tools. Other jobs in the same program \
come next. Prepare functions for them: action lists with blanks, so that the \
model that does those jobs only sends a name and the values. One function per \
thing a user would want to do there, as large as it can be and still fit every \
such job; a function must work from wherever the one before it ended, and must \
not hold a value that belongs to one job. Name targets by their words \
("text", "field"), not by points; where rows look alike, use near=. Steps wait \
by themselves until their words are on the screen.

Answer with JSON only, a list: [{"name": "add_contact", "about": "what it does \
and where it starts, under 12 words", "inputs": ["name"], "actions": [{"tool": \
"type_text", "args": {"field": "Name", "text": "{name}"}}]}, ...]"""


def history(folder):
    """The calls of a run, and the text that came back."""
    out, names = [], {}
    with open(os.path.join(folder, "stream.jsonl"), encoding="utf-8") as f:
        for line in f:
            m = json.loads(line)["m"]
            parts = (m.get("message") or {}).get("content")
            for b in parts if isinstance(parts, list) else ():
                if b.get("type") == "tool_use" and "qwen" in b["name"]:
                    out.append("CALL %s %s" % (b["name"].split("__")[-1],
                                               json.dumps(b["input"])))
                    names[b["id"]] = 1
                elif b.get("type") == "tool_result" and \
                        b.get("tool_use_id") in names:
                    got = b.get("content")
                    text = got if isinstance(got, str) else " ".join(
                        c.get("text", "[picture]") for c in got or ())
                    out.append("ANSWER%s %s" % (
                        " (error)" if b.get("is_error") else "", text[:600]))
    try:
        with open(os.path.join(folder, "words.jsonl"), encoding="utf-8") as f:
            views = [json.loads(line) for line in f]
    except OSError:
        return "\n".join(out)
    # a view that a later look only shows more of is not told twice
    views = [v for i, v in enumerate(views) if not any(
        set(v) < set(w) for w in views[:i] + views[i + 1:])]
    return "\n".join(out + ["", "THE WORDS ON EACH SCREEN SEEN, top to "
                             "bottom (labels are exact; a list may be cut):"] +
                     ["- " + " | ".join(v) for v in views])


def draft(program, base, model, folder, rules=RULES):
    first = [p for p in glob.glob(os.path.join(base, "*-%s-*" % program))
             if os.path.exists(os.path.join(p, "stream.jsonl"))][0]
    jobs = SERIES[program]
    prompt = "%s\n\nJOB 1: %s\n\n%s\n\n%s" % (
        rules, jobs[0][0], history(first), "\n".join(
            "JOB %d: %s" % (i, j[0]) for i, j in enumerate(jobs[1:], 2)))
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("KONSOLE", "CLAUDECODE", "CLAUDE_CODE"))}
    start = time.monotonic()
    p = subprocess.run(
        ["claude", "-p", "--model", model, "--effort", "low", "--tools", "",
         "--disable-slash-commands", "--strict-mcp-config",
         "--output-format", "json"], input=prompt, cwd=folder, env=env,
        text=True, capture_output=True, timeout=170)
    took, answer = time.monotonic() - start, json.loads(p.stdout)
    if isinstance(answer, list):
        answer = answer[-1]
    with open(os.path.join(folder, "draft.txt"), "w") as f:
        f.write(answer["result"])
    found = re.search(r"\{.*\}" if rules is RULES else r"\[.*\]",
                      answer["result"], re.S)
    return json.loads(found[0]), took, answer.get("total_cost_usd") or 0


def run(program, n, plan, folder):
    """Carry out one plan on the pretend desktop: (right, seconds, note)."""
    folder = os.path.join(folder, str(n))
    os.makedirs(folder)
    log, path = os.path.join(folder, "log"), os.path.join(folder, "plan.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f)
    app = [os.path.join(HERE, "trip.py"), log, "3"] if program == "trip" \
        else [os.path.join(HERE, "office.py"), program, log]
    p = subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
         "--tmpfs", "/run", "--tmpfs", "/tmp", "--bind", folder, folder,
         "--unshare-net", "--die-with-parent", "python3",
         os.path.join(HERE, "simdesk.py"), "--plan", path] + app,
        text=True, capture_output=True, timeout=170)
    rows = [json.loads(x) for x in p.stdout.splitlines() if x[:1] == "{"]
    with open(os.path.join(folder, "out.jsonl"), "w") as f:
        f.write(p.stdout + p.stderr[-3000:])
    task = program + str(n)
    got, want = ask.outcome(task, log), ask.TASKS[task][1]
    bad = [r["text"][:300] for r in rows if r["error"]]
    return got == want, sum(r["s"] for r in rows), bad or (
        "" if got == want else {k: (got or {}).get(k) for k in want
                                if (got or {}).get(k) != want[k]})


def one(job):
    program, base, out, model = job
    folder = os.path.join(out, program)
    os.makedirs(folder)
    try:
        plans, took, usd = draft(program, base, model, folder)
    except (ValueError, TypeError, KeyError, IndexError,
            subprocess.TimeoutExpired) as e:
        print("%s: no draft: %r" % (program, e), flush=True)
        return
    for n in sorted((k for k in plans if k.isdigit()), key=int):
        right, s, note = run(program, int(n), plans[n], folder)
        row = {"task": program + n, "right": right, "run_s": round(s, 1),
               "draft_s": round(took, 1), "drafts": len(plans),
               "usd": round(usd, 4), "note": note}
        with open(os.path.join(out, "results.jsonl"), "a") as f:
            f.write(json.dumps(row) + "\n")
        print("%(right)-5s %(task)-10s ran %(run_s)5.1f s, draft of %(drafts)d "
              "jobs %(draft_s)5.1f s  %(note)s" % row, flush=True)


def functions(job):
    program, base, out, model = job
    folder = os.path.join(out, "prepared-" + program)
    os.makedirs(folder)
    made, took, usd = draft(program, base, model, folder, FUNCTIONS)
    path = os.path.join(folder, "functions.json")
    qh_prepared.save(path, {f["name"]: f for f in map(qh_prepared.checked,
                                                      made)})
    print("%s: %.1f s\n  %s" % (program, took, qh_prepared.described(
        qh_prepared.load(path)).replace("\n", "\n  ")), flush=True)
    return program, path


def main():
    a = argparse.ArgumentParser()
    a.add_argument("base")
    a.add_argument("out")
    a.add_argument("programs", nargs="*")
    a.add_argument("-m", default="claude-opus-5-6")
    a.add_argument("--functions", action="store_true")
    a = a.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out)
    jobs = [(p, a.base, out, a.m) for p in a.programs or SERIES]
    if a.functions:
        with ThreadPoolExecutor(2) as pool:
            ask.PREPARED = dict(pool.map(functions, jobs))
            list(pool.map(ask.one, [
                (out, a.m, "low", os.path.dirname(HERE), p + str(n), 0)
                for p in ask.PREPARED for n in (2, 3, 4)]))
        return
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, [(p, a.base, out, a.m)
                            for p in a.programs or SERIES]))


if __name__ == "__main__":
    main()
