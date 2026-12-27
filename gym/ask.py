#!/usr/bin/env python3
"""How fast and how exactly does a model do everyday tasks? It works on the
pretend desktop (simdesk.py), so the real mouse is never touched.

    python3 gym/ask.py OUT [-m haiku] [-r REPO ...] [-n 2] [-j 4] [task ...]

The model chooses every step itself: run_code and replay are switched off.
One line per run, and OUT/results.jsonl. It uses your Claude plan."""
import argparse
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from series import TASKS, program

HERE = os.path.dirname(os.path.abspath(__file__))


def outcome(task, log):
    """What the program holds at the end."""
    try:
        with open(log, encoding="utf-8") as f:
            if program(task) != "trip":
                return json.load(f)
            done = [json.loads(line) for line in f if '"done"' in line]
        return done[-1]["data"] if len(done) == 1 else {"booked": len(done)}
    except (OSError, ValueError):
        return None


KEEP_WORDS = False  # write down what each view says (words.jsonl)
FILM = False      # keep pictures of the whole run (simdesk.film)
HOOKS = False     # the two settings of Claude Code (tool "hook")
PREPARED = None   # {program: file with prepared functions} for the tool do


def one(job):
    out, model, effort, repo, task, n = job
    name = "%s-%s-%s-%d" % (model, os.path.basename(repo), task, n)
    folder = os.path.join(out, name)
    os.makedirs(folder)
    log = os.path.join(folder, "log")
    if FILM:
        os.mkdir(os.path.join(folder, "film"))
    app = [os.path.join(HERE, "trip.py"), log, "3"] if program(task) == "trip" else \
        [os.path.join(HERE, "office.py"), program(task), log]
    a_book = KEEP_WORDS
    config = os.path.join(folder, "mcp.json")
    with open(config, "w", encoding="utf-8") as f:
        json.dump({"mcpServers": {"qwen-hands": {
            "command": "bwrap", "alwaysLoad": True, "args": [
                "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                "--tmpfs", "/run", "--tmpfs", "/tmp", "--bind", folder, folder,
                "--unshare-net", "--die-with-parent", "--setenv", "QH_REPO",
                repo, "--setenv", "QWEN_HANDS_PREPARED",
                (PREPARED or {}).get(program(task),
                                     os.path.join(folder, "functions.json")),
                "--setenv", "SIM_FILM",
                os.path.join(folder, "film") if FILM else "",
                "--setenv", "SIM_WORDS", os.path.join(folder, "words.jsonl")
                if a_book else "", "python3",
                os.path.join(HERE, "simdesk.py"), "--mcp"] +
            app}}}, f)
    # not the marks of the terminal and session this was started from
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("KONSOLE", "CLAUDECODE", "CLAUDE_CODE"))}
    def hook(**given):
        return {"type": "mcp_tool", "server": "qwen-hands", "tool": "hook",
                "input": given, "timeout": 10}
    more = ["--debug-file", os.path.join(folder, "debug"),
            "--settings", json.dumps({"hooks": {
        "UserPromptSubmit": [{"hooks": [hook(
            event="request", prompt="${prompt}", always=True)]}],
        "PostToolUse": [{"matcher": "mcp__qwen-hands__(run_actions|do)",
                         "hooks": [hook(event="after")]}]}})] if HOOKS else []
    start = time.monotonic()
    p = subprocess.Popen(
        ["claude", "-p", "The program is already open and in front. " +
         TASKS[task][0], "--model", model, "--effort", effort, "--mcp-config",
         config, "--strict-mcp-config", "--allowedTools", "mcp__qwen-hands__*",
         "--disallowedTools",
         "mcp__qwen-hands__run_code,mcp__qwen-hands__replay", "--tools", "ToolSearch", "--disable-slash-commands",
         "--output-format", "stream-json", "--verbose"] + more,
        cwd=folder, env=env, stdin=subprocess.DEVNULL, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    calls, hands, errors, first, last, result, at = 0, 0.0, 0, None, 0, {}, {}
    words = points = 0
    with open(os.path.join(folder, "stream.jsonl"), "w") as keep:
        for line in p.stdout:
            now = time.monotonic()
            keep.write(json.dumps({"at": round(now - start, 2)})[:-1] +
                       ', "m": ' + line.strip() + "}\n")
            m = json.loads(line)
            if m.get("type") == "result":
                result = m
            parts = (m.get("message") or {}).get("content")
            for b in parts if isinstance(parts, list) else ():
                if b.get("type") == "tool_use" and "qwen" in b["name"]:
                    first = first or now
                    calls, at[b["id"]] = calls + 1, now
                    text = json.dumps(b["input"])
                    points += text.count('"points"') + text.count('"x"')
                    words += text.count('"field"') + (
                        text.count('"click"') if '"text"' in text else 0)
                elif b.get("type") == "tool_result" and b["tool_use_id"] in at:
                    last, errors = now, errors + bool(b.get("is_error"))
                    hands += now - at[b["tool_use_id"]]
            if now - start > 170:
                p.kill()
    p.wait()
    got, want = outcome(task, log), TASKS[task][1]
    row = {"task": task, "repo": os.path.basename(repo), "model": model,
           "right": got == want, "s": round((last or 0) - (first or 0), 1),
           "all_s": round((last or now) - start, 1),
           "start": round(start, 3),
           "end_s": round(now - start, 1),
           "out": (result.get("usage") or {}).get("output_tokens"),
           "hands_s": round(hands, 1), "calls": calls, "errors": errors,
           "usd": round(result.get("total_cost_usd") or 0, 4), "n": n,
           "wrong": None if got == want or not got else {
               k: got.get(k) for k in set(got) | set(want)
               if got.get(k) != want.get(k)}}
    with open(os.path.join(out, "results.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")
    print("%(right)-5s %(task)-9s %(repo)-18s %(model)-6s %(s)5.1f s, hands "
          "%(hands_s)5.1f s, %(calls)2d calls, %(errors)d errors  %(wrong)s"
          % row, flush=True)
    return row


def main():
    a = argparse.ArgumentParser()
    a.add_argument("out")
    a.add_argument("tasks", nargs="*")
    a.add_argument("-m", action="append")
    a.add_argument("-e", default="low")
    a.add_argument("-r", action="append")
    a.add_argument("-n", type=int, default=1)
    a.add_argument("-j", type=int, default=4)
    a.add_argument("--film", action="store_true")
    a.add_argument("--prepared", help="JSON: {program: file for the tool do}")
    a.add_argument("--hooks", action="store_true",
                   help="with the two settings of Claude Code")
    a.add_argument("--words", action="store_true",
                   help="keep the words of every view, for prefill.py")
    a = a.parse_args()
    global KEEP_WORDS, HOOKS, FILM, PREPARED
    FILM, PREPARED = a.film, json.loads(a.prepared or "null")
    HOOKS = a.hooks
    KEEP_WORDS = a.words
    os.makedirs(a.out, exist_ok=True)
    first = len(os.listdir(a.out))
    jobs = [(os.path.abspath(a.out), m, a.e, os.path.abspath(
        os.path.expanduser(r)), t, first + n)
        for n in range(a.n) for t in a.tasks or TASKS
        for r in a.r or [os.path.dirname(HERE)] for m in a.m or ["haiku"]]
    with ThreadPoolExecutor(a.j) as pool:
        list(pool.map(one, jobs))


if __name__ == "__main__":
    main()
