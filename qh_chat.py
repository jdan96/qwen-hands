"""A conversation with Claude Code that is kept ready while it is in use:
`claude -p` with --input-format stream-json. Starting one takes seconds, so
it starts with the key press and is there when the sentence ends.

    chat = Chat(mcp_config, on_event=print)
    chat.start()          # returns at once
    chat.ask("open the settings")
    chat.interrupt()      # ends the answer, keeps the conversation
    chat.close()

on_event(kind, data, when) is called from the reading thread: "ready",
"call" (a tool call: {id, name, input}), "text", "result", "cut" (in place of
"result" after interrupt()), "ended".
"""

import json
import os
import queue
import shutil
import subprocess
import threading
import time

ARGS = ("-p", "--input-format", "stream-json", "--output-format",
        "stream-json", "--verbose")
# only the hands: nothing else to choose from, and nothing asks for leave
HANDS = ("--strict-mcp-config", "--allowedTools", "mcp__qwen-hands__*",
         "--tools", "ToolSearch", "--disable-slash-commands")


def clean_env(env=os.environ):
    """Without the marks of the terminal or chat this was started from."""
    return {k: v for k, v in env.items()
            if not k.startswith(("KONSOLE", "CLAUDECODE", "CLAUDE_CODE"))}


def found(program):
    """Where it is. A key of the desktop starts us without what the user's
    shell adds to the PATH, and that is where Claude Code is installed."""
    places = os.pathsep.join(map(os.path.expanduser, (
        "~/.local/bin", "~/.claude/local")))
    return shutil.which(program) or shutil.which(program, path=places) or \
        program


class Chat:
    def __init__(self, mcp_config, on_event=None, model="opus", effort="low",
                 more=(), cwd=None, program="claude", resume=None):
        self.args = [found(program), *ARGS, *HANDS, "--mcp-config", mcp_config,
                     "--model", model, "--effort", effort, *more]
        if resume:
            self.args += ["--resume", resume]
        self.on_event = on_event or (lambda *a: None)
        self.cwd, self.process, self.session = cwd, None, resume
        self.cut = False                # interrupt() is on its way
        self.idle = threading.Event()   # no answer is under way
        self.idle.set()
        self._out = queue.Queue()       # lines for its stdin, in order

    def start(self):
        if self.alive():
            return
        self.process = subprocess.Popen(
            self.args, cwd=self.cwd, env=clean_env(), text=True, bufsize=1,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        self._out = queue.Queue()  # one that has ended still reads the old
        for job in (self._read, self._write):
            threading.Thread(target=job, args=(self.process, self._out),
                             daemon=True).start()

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def ask(self, text):
        """While a tool runs, it is taken in when that has ended, and gets one
        answer together with what was asked before."""
        self.idle.clear()
        self._out.put({"type": "user", "parent_tool_use_id": None,
                       "message": {"role": "user", "content": text}})

    def interrupt(self):
        """End the answer that is under way."""
        if not self.idle.is_set():
            self.cut = True
            self._out.put({"type": "control_request",
                           "request_id": "stop-%d" % time.monotonic_ns(),
                           "request": {"subtype": "interrupt"}})

    def close(self, wait_s=3.0):
        p, self.process = self.process, None
        if p is None:
            return
        self._out.put(None)
        try:
            p.wait(wait_s)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(wait_s)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    def _write(self, p, out):
        """In a thread of its own: a full pipe must not hold up the voice."""
        while True:
            message = out.get()
            try:
                if message is None:
                    p.stdin.close()
                    return
                p.stdin.write(json.dumps(message) + "\n")
                p.stdin.flush()
            except (OSError, ValueError):
                return

    def _read(self, p, out):
        for line in p.stdout:
            now = time.monotonic()
            try:
                m = json.loads(line)
            except ValueError:
                continue
            kind = m.get("type")
            if kind == "system" and m.get("subtype") == "init":
                self.idle.clear()  # each answer begins with this
                self.session = m.get("session_id")
                self.on_event("ready", m, now)
            elif kind == "assistant":
                for part in (m.get("message") or {}).get("content") or ():
                    if part.get("type") == "tool_use":
                        self.on_event("call", part, now)
                    elif part.get("type") == "text":
                        self.on_event("text", part["text"], now)
            elif kind == "stream_event":
                self.on_event("part", m.get("event") or {}, now)
            elif kind == "result":
                cut, self.cut = self.cut, False
                self.idle.set()
                self.on_event("cut" if cut and m.get("subtype") != "success"
                              else "result", m, now)
        self.idle.set()
        self.on_event("ended", p.wait(), time.monotonic())
