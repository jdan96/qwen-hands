"""Spoken sentences for a chat that is already running in a terminal, against
the voice's own chat, in turns:

    python3 gym/voice_chat.py OUT MODELS CLIPS [-n rounds]

own      qh_chat.py: a `claude -p` with stream-json, kept ready
running  qh_said.py: a hook with asyncRewake wakes the chat, which sees the
         sentence as a system reminder

The last sentence of a round is taken back while the AI is at work. A third
way, channels, is not here: Team and Enterprise accounts have it
switched off until an administrator allows it.

The terminal is a pseudo-terminal of this program, and the chat in it loads
none of the user's settings. It uses your Claude plan."""
import argparse
import fcntl
import json
import os
import pty
import re
import shlex
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import termios
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import qh_chat  # noqa: E402
import qh_early  # noqa: E402
import qh_said  # noqa: E402
import qh_voice  # noqa: E402
import voice_run  # noqa: E402
import voice_ways  # noqa: E402


class Terminal:
    def __init__(self, command, cwd, size=(50, 160)):
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("4H", *size, 0, 0))
        env = dict(qh_chat.clean_env(), TERM="xterm-256color",
                   DISABLE_AUTOUPDATER="1", CLAUDE_CODE_AUTO_CONNECT_IDE="0")
        self.p = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=slave, stdout=slave,
            stderr=slave, start_new_session=True,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(slave)
        self.out = b""
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                return
            if not data:
                return
            self.out += data

    def text(self, since=0):
        """What was written, roughly: without colours and places."""
        t = self.out[since:].decode(errors="replace")
        t = re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)", "", t)
        t = re.sub(r"\x1b\[\d*(;\d+)*[Hf]", "\n", t)
        t = re.sub(r"\x1b\[\d*C", " ", t)
        t = re.sub(r"\x1b(\[[?>=<]?[\d;]*[ -/]*[@-~]|[()][A-Z0-9]|[=>78M])",
                   "", t)
        return re.sub(r"\n\s*\n+", "\n", t.replace("\r", "\n"))

    def type(self, keys):
        os.write(self.master, keys.encode())

    def close(self):
        for s in (signal.SIGTERM, signal.SIGKILL):
            if self.p.poll() is None:
                self.p.send_signal(s)
                try:
                    self.p.wait(5)
                except subprocess.TimeoutExpired:
                    pass
        os.close(self.master)


def chat_command(config, folder):
    job = [{"hooks": [{
        "type": "command", "asyncRewake": True, "timeout": 3600,
        "command": shlex.join([
            "env", "QWEN_HANDS_SAID=" + os.path.join(folder, "said"),
            sys.executable, "-S", qh_said.__file__])}]}]
    return ["claude", *qh_chat.HANDS, "--mcp-config", config, "--model",
            "opus", "--effort", "low", "--setting-sources", "project",
            "--append-system-prompt", qh_voice.SPOKEN, "--disallowedTools",
            "mcp__qwen-hands__run_code,mcp__qwen-hands__replay",
            "--settings", json.dumps({"hooks": {
                "SessionStart": job, "Stop": job}})]


def run(way, out, models, clips, number, tasks):
    folder = os.path.join(out, "%s-%d" % (way, number))
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    if way == "own":
        def send(text):  # as Session in qh_talk.py
            if qh_early.corrects(text):
                chat.interrupt()
            chat.ask(text)
        desk = voice_run.Desk(folder, models, send)
        chat = qh_chat.Chat(desk.config, cwd=folder, more=[
            "--append-system-prompt", qh_voice.SPOKEN, "--disallowedTools",
            "mcp__qwen-hands__run_code,mcp__qwen-hands__replay",
            "--setting-sources", "project"])
        chat.start()
    else:
        desk = voice_run.Desk(folder, models, lambda text: None,
                              VOICE_WAY="running", QWEN_HANDS_SAID=os.path.join(
                                  folder, "said"))
        chat = Terminal(chat_command(desk.config, folder), folder)
    try:
        desk.connect()
        time.sleep(8)
        for clip, change in tasks:
            path = os.path.join(clips, clip)
            before = voice_ways.state(desk.log) or voice_ways.START
            want, at = change(before), len(desk.lines)
            desk.tell(hear=os.path.abspath(path))
            final = desk.wait("heard", at, 30)
            asked = desk.wait("send", at, 3)
            if not final or not asked:
                print(way, "no text:", final, asked)
                continue
            began = final["heard"]["began"]
            if (clip, change) == tasks[-1]:
                time.sleep(1.2)  # it is thinking, or at the first click
                at = len(desk.lines)
                desk.tell(hear=os.path.abspath(os.path.join(
                    clips, "more", "no-ryan.wav")))
                final, asked = (desk.wait("heard", at, 30),
                                desk.wait("send", at, 3))
                began = asked["t"]
                want = dict(want, language="English")
                clip += " + no"
            end, right = time.monotonic() + 40, False
            while time.monotonic() < end and not right:
                time.sleep(0.05)
                right = voice_ways.right(
                    voice_ways.state(desk.log), want, before)
            time.sleep(4)  # its last words, and the next hook waits
            pressed = voice_ways.clicks(desk.events, began)
            row = {"way": way, "clip": clip, "right": right,
                   "click_s": round(pressed[0] - asked["t"], 2)
                   if pressed else None,
                   "last_s": round(pressed[-1] - asked["t"], 2)
                   if pressed else None}
            print("%-5s %-24s from the text to the first click %5s s, last "
                  "%5s s  %s" % (way, clip, row["click_s"], row["last_s"],
                                 "right" if right else "WRONG"), flush=True)
            with open(os.path.join(out, "chat.jsonl"), "a") as f:
                f.write(json.dumps(row) + "\n")
    finally:
        if way != "own":
            with open(os.path.join(folder, "screen.txt"), "w") as f:
                f.write(chat.text())
        chat.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("models")
    p.add_argument("clips")
    p.add_argument("-n", type=int, default=1)
    a = p.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    for number in range(a.n):
        for way in ("own", "running")[::1 if number % 2 else -1]:
            run(way, out, a.models, a.clips, number, voice_run.TASKS[1:])
    rows = voice_ways.read(os.path.join(out, "chat.jsonl"))
    for way, no in (("own", False), ("running", False), ("own", True),
                    ("running", True)):
        mine = [r for r in rows if r["way"] == way and r["click_s"] and
                r["clip"].endswith("+ no") == no]
        if mine:
            print("%-7s %s%d tries, text to first click %.2f s (%.2f to "
                  "%.2f), right %d" % (way, "taken back: " if no else "",
                                       len(mine), statistics.median(
                      r["click_s"] for r in mine),
                      min(r["click_s"] for r in mine),
                      max(r["click_s"] for r in mine),
                      sum(r["right"] for r in mine)))


if __name__ == "__main__":
    main()
