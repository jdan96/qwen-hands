"""The whole way: a sound file in place of the microphone, the listener, the
early steps, Claude, and the hands on the pretend desktop.

    python3 gym/voice_run.py OUT MODELS CLIPS [-n rounds] [--no-ai]

The key goes up when the file ends, 0.25 s after the last sound. For each
sentence: from the key going up to the text, to the first click and to the
last, and whether the right thing was done. --no-ai: only the sentences that
need no AI. It uses your Claude plan."""
import argparse
import json
import os
import shutil
import socket
import statistics
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import qh_chat  # noqa: E402
import qh_voice  # noqa: E402
import voice_ways  # noqa: E402

# clip, what it changes
TASKS = [("quiet/en05-ryan.wav", lambda s: dict(s, saved=s["saved"] + 1)),
         ("quiet/en11-ryan.wav", lambda s: dict(
             s, language="Portuguese", saved=s["saved"] + 1)),
         ("quiet/pt11-faber.wav", lambda s: dict(
             s, language="Spanish", saved=s["saved"] + 1)),
         ("quiet/es11-davefx.wav", lambda s: dict(
             s, language="Portuguese", saved=s["saved"] + 1))]


class Desk:
    """The voice inside the pretend desktop, seen from here."""

    def __init__(self, folder, models, on_send, **more):
        self.port = os.path.join(folder, "voice")
        repo = os.path.dirname(HERE)
        self.config, self.events, self.log = voice_ways.desk(
            folder, VOICE_PORT=self.port, QWEN_HANDS_TALK_KEY="KEY_F13",
            QWEN_HANDS_EARS_PYTHON=os.path.join(
                repo, ".venv", "bin", "python"),
            QWEN_HANDS_EARS_MODEL=os.path.join(
                os.path.abspath(models), "transcribe", qh_voice.MODEL),
            **more)
        self.on_send, self.lines = on_send, []

    def connect(self, seconds=20):
        end = time.monotonic() + seconds
        while True:
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(self.port)
                break
            except OSError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.05)
        self.out = s.makefile("w")
        threading.Thread(target=self._read, args=(s.makefile(),),
                         daemon=True).start()

    def _read(self, f):
        for line in f:
            m = json.loads(line)
            self.lines.append(m)
            if "send" in m:
                self.on_send(m["send"])

    def tell(self, **order):
        self.out.write(json.dumps(order) + "\n")
        self.out.flush()

    def wait(self, kind, since, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for m in self.lines[since:]:
                if kind in m and (kind != "heard" or
                                  m[kind]["is"] in ("final", "error")):
                    return m
            time.sleep(0.005)


def run(out, models, clips, number, tasks):
    folder = os.path.join(out, "run-%d" % number)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    notes = voice_ways.Notes()
    desk = Desk(folder, models, lambda text: chat.ask(text))
    chat = qh_chat.Chat(desk.config, notes, cwd=folder, more=[
        "--append-system-prompt", qh_voice.SPOKEN, "--disallowedTools",
        "mcp__qwen-hands__run_code,mcp__qwen-hands__replay"])
    chat.start()
    rows = []
    try:
        desk.connect()
        time.sleep(6)  # the program is up, the chat is ready
        for clip, change in tasks:
            path = os.path.join(clips, clip)
            with open(os.path.join(clips, "clips.json")) as f:
                c = next(c for c in json.load(f) if c["file"] == clip)
            before = voice_ways.state(desk.log) or voice_ways.START
            want = change(before)
            at = len(desk.lines)
            notes.done.clear()
            desk.tell(hear=os.path.abspath(path))
            final = desk.wait("heard", at, 30)
            if not final or final["heard"]["is"] == "error":
                print("no text:", final)
                continue
            began = final["heard"]["began"]
            up = began + voice_ways.wave_s(path)
            asked = desk.wait("send", at, 1.0)
            if asked:
                notes.done.wait(60)
            else:
                time.sleep(1.5)
            time.sleep(0.4)
            pressed = voice_ways.clicks(desk.events, began)
            early = [m["step"] for m in desk.lines[at:]
                     if "step" in m and m["t"] < up]
            rows.append({
                "clip": clip, "text": c["text"],
                "heard": final["heard"]["text"], "ai": bool(asked),
                "text_s": round(final["heard"]["at"] - up, 2),
                "asked_s": asked and round(asked["t"] - up, 2),
                "click_s": round(pressed[0] - up, 2) if pressed else None,
                "last_s": round(pressed[-1] - up, 2) if pressed else None,
                "after_last_sound_s": round(
                    pressed[0] - began - c["end"], 2) if pressed else None,
                "early": early, "right": voice_ways.right(
                    voice_ways.state(desk.log), want, before)})
            print("%-24s text %5.2f s, first click %5s s, last %5s s after "
                  "the key went up  %s  %s  %r" % (
                      clip, rows[-1]["text_s"], rows[-1]["click_s"],
                      rows[-1]["last_s"], "AI    " if asked else "direct",
                      "right" if rows[-1]["right"] else "WRONG",
                      rows[-1]["heard"]), flush=True)
            with open(os.path.join(out, "voice.jsonl"), "a") as f:
                f.write(json.dumps(rows[-1]) + "\n")
    finally:
        with open(os.path.join(folder, "voice-lines.jsonl"), "w") as f:
            f.writelines(json.dumps(m) + "\n" for m in desk.lines)
        chat.close()
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("models")
    p.add_argument("clips")
    p.add_argument("-n", type=int, default=1)
    p.add_argument("--first", type=int, default=0)
    p.add_argument("--no-ai", action="store_true")
    a = p.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    tasks = TASKS[:1] * 4 if a.no_ai else TASKS
    for number in range(a.first, a.first + a.n):
        run(out, a.models, a.clips, number, tasks)
    rows = voice_ways.read(os.path.join(out, "voice.jsonl"))
    for name in ("direct", "through the AI"):
        mine = [r for r in rows if r["ai"] == (name != "direct") and
                r["click_s"]]
        if mine:
            print("%s: %d tries, key up to text %.2f s, to first click %.2f s "
                  "(%.2f to %.2f), right %d" % (
                      name, len(mine),
                      statistics.median(r["text_s"] for r in mine),
                      statistics.median(r["click_s"] for r in mine),
                      min(r["click_s"] for r in mine),
                      max(r["click_s"] for r in mine),
                      sum(r["right"] for r in mine)))


if __name__ == "__main__":
    main()
