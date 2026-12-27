"""From the end of a spoken sentence to the first click: the ways into
Claude Code, one after the other on the pretend desktop.

    python3 gym/voice_ways.py OUT [-n rounds] [way ...]

new      a new `claude -p` for the sentence
ready    a session that was started before (with the key press), first sentence
kept     the same session, a later sentence
partial  as ready and kept, and also notes when the first step of a plan had
         been written (what running it early could save)

The clock starts when the text is known; what hearing it costs is measured by
gym/voice_engines.py. Each round asks for the same three things in another
order. It uses your Claude plan."""
import argparse
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import qh_chat  # noqa: E402
import qh_voice  # noqa: E402

ASKS = ["Click on save.", "Turn off share my location.",
        "Set the update channel to beta and save."]
START = {"theme": "Light", "language": "English", "location": True,
         "channel": "Stable", "autostart": False, "sounds": True,
         "crash": False, "history": True, "badges": True, "digest": "Weekly",
         "saved": 0}
CHANGES = [lambda s: dict(s, saved=s["saved"] + 1),
           lambda s: dict(s, location=False),
           lambda s: dict(s, channel="Beta", saved=s["saved"] + 1)]


def hook(**given):
    return {"type": "mcp_tool", "server": "qwen-hands", "tool": "hook",
            "input": given, "timeout": 10}


HOOKS = json.dumps({"hooks": {
    "UserPromptSubmit": [{"hooks": [hook(
        event="request", prompt="${prompt}", always=True)]}],
    "PostToolUse": [{"matcher": "mcp__qwen-hands__(run_actions|do)",
                     "hooks": [hook(event="after")]}]}})


def desk(folder, **env):
    """An MCP file that starts the settings program on a pretend desktop."""
    events, log = (os.path.join(folder, n) for n in ("events", "log"))
    config = os.path.join(folder, "mcp.json")
    with open(config, "w", encoding="utf-8") as f:
        json.dump({"mcpServers": {"qwen-hands": {
            "command": "bwrap", "alwaysLoad": True, "args": [
                "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                "--tmpfs", "/run", "--tmpfs", "/tmp", "--bind", folder,
                folder, "--unshare-net", "--die-with-parent",
                "--setenv", "QH_REPO", os.path.dirname(HERE),
                "--setenv", "QWEN_HANDS_PREPARED",
                os.path.join(folder, "functions.json"),
                "--setenv", "SIM_EVENTS", events,
                *(x for k, v in env.items() for x in ("--setenv", k, v)),
                "python3", os.path.join(HERE, "voice_desk.py"), "--mcp",
                os.path.join(HERE, "office.py"), "settings", log]}}}, f)
    return config, events, log


def calm_ears(folder, models):
    """The settings for a listener that disturbs nobody at this PC: 3 threads
    at the lowest priority, whatever that of the test is."""
    path = os.path.join(folder, "calm-python")
    with open(path, "w") as f:
        f.write('#!/bin/sh\nexec nice -n 19 "%s" "$@"\n' % os.path.join(
            os.path.dirname(HERE), ".venv", "bin", "python"))
    os.chmod(path, 0o755)
    return {"QWEN_HANDS_EARS_PYTHON": path, "QWEN_HANDS_EARS_THREADS": "3",
            "QWEN_HANDS_EARS_MODEL": os.path.join(
                os.path.abspath(models), "transcribe", qh_voice.MODEL)}


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.endswith("}\n")]
    except OSError:
        return []


def state(log):
    try:
        with open(log, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def wave_s(path):
    with wave.open(path) as f:
        return f.getnframes() / f.getframerate()


def right(got, want, before):
    """The right things, and saved when that was asked for; saving a change
    without being asked is no mistake."""
    if not got:
        return False
    asked = want["saved"] > before["saved"]
    return dict(got, saved=0) == dict(want, saved=0) and (
        got["saved"] > before["saved"] or not asked)


def clicks(events, since):
    return [e["t"] for e in read(events)
            if e["kind"] == "press" and e["t"] >= since]


class Notes:
    """What a chat said, with times."""

    def __init__(self):
        self.all, self.ready, self.done = [], None, threading.Event()
        self.plan, self.first_step = "", None

    def __call__(self, kind, data, when):
        self.all.append((kind, when, data if kind in ("call", "text")
                         else None))
        if kind == "result":
            self.usd = data.get("total_cost_usd")
            self.done.set()
        elif kind == "ended":
            self.done.set()
        elif kind == "part":
            if data.get("type") == "content_block_start":
                self.plan = ""
            piece = (data.get("delta") or {}).get("partial_json")
            if piece and self.first_step is None:
                self.plan += piece
                if first_step(self.plan):
                    self.first_step = when

    def since(self, kind, t):
        return next((w for k, w, _ in self.all if k == kind and w >= t), None)


class Once(qh_chat.Chat):
    """`claude -p SENTENCE`: started when the sentence is known. Nothing on
    its stdin, or it would wait for something there."""

    def ask(self, text):
        args = [a for a in self.args if a != "--input-format"]
        args.remove("stream-json")  # the first one: of the input
        args.insert(args.index("-p") + 1, text)
        self.process = subprocess.Popen(
            args, cwd=self.cwd, env=qh_chat.clean_env(), text=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, args=(self.process,),
                         daemon=True).start()


def first_step(text):
    """Is the first step of the plan complete in this unfinished JSON?"""
    at = text.find('"actions"')
    at = text.find("{", at) if at >= 0 else -1
    if at < 0:
        return False
    try:
        json.JSONDecoder().raw_decode(text[at:])
        return True
    except ValueError:
        return False


def one(way, out, number):
    order = [(number + k) % 3 for k in range(3)]
    rows = []
    chat = None
    more = ["--settings", HOOKS, "--disallowedTools",
            "mcp__qwen-hands__run_code,mcp__qwen-hands__replay"]
    if way == "partial":
        more.append("--include-partial-messages")
    for place, which in enumerate(order):
        if chat is None:
            folder = os.path.join(out, "%s-%d-%d" % (way, number, place))
            os.makedirs(folder)
            config, events, log = desk(folder)
            notes = Notes()
            chat = (Once if way == "new" else qh_chat.Chat)(
                config, notes, cwd=folder, more=more)
            if way != "new":
                chat.start()
                time.sleep(9)  # long since ready when the sentence ends
        before = state(log) or START
        want = CHANGES[which](before)
        notes.done.clear()
        notes.first_step = None
        said = time.monotonic()
        chat.ask(ASKS[which])
        notes.done.wait(90)
        time.sleep(0.3)
        pressed = clicks(events, said)
        call = notes.since("call", said)
        end = notes.since("result", said)
        rows.append({
            "way": way if place == 0 or way != "ready" else "kept",
            "place": place, "ask": ASKS[which], "round": number,
            "call_s": call and round(call - said, 2),
            "click_s": round(pressed[0] - said, 2) if pressed else None,
            "last_s": round(pressed[-1] - said, 2) if pressed else None,
            "end_s": end and round(end - said, 2),
            "step_s": notes.first_step and round(notes.first_step - said, 2),
            "right": right(state(log), want, before),
            "usd": getattr(notes, "usd", None)})
        print("%(way)-8s %(place)d  text to first click %(click_s)5s s, last "
              "%(last_s)5s s, answer over %(end_s)5s s  %(right)s  %(ask)s"
              % rows[-1], flush=True)
        with open(os.path.join(out, "ways.jsonl"), "a") as f:
            f.write(json.dumps(rows[-1]) + "\n")
        if way == "new":
            chat.close()
            chat = None
    if chat:
        chat.close()
    return rows


def table(out):
    rows = read(os.path.join(out, "ways.jsonl"))
    print("\n%-9s %5s  %-24s %-14s %s" % ("way", "tries", "text to first "
                                          "click", "answer over", "right"))
    for way in dict.fromkeys(r["way"] for r in rows):
        mine = [r for r in rows if r["way"] == way]
        first = sorted(r["click_s"] for r in mine if r["click_s"])
        if first:
            print("%-9s %5d  %5.2f s (%.2f to %.2f)   %5.2f s        %d/%d" % (
                way, len(mine), statistics.median(first), first[0], first[-1],
                statistics.median(r["end_s"] or 90 for r in mine),
                sum(r["right"] for r in mine), len(mine)))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("way", nargs="*")
    p.add_argument("-n", type=int, default=3)
    p.add_argument("--first", type=int, default=0)
    a = p.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    for number in range(a.first, a.first + a.n):  # the ways take turns
        for way in a.way or ["new", "ready"]:
            one(way, out, number)
    table(out)


if __name__ == "__main__":
    main()
