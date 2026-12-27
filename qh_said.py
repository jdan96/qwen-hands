"""What the user says aloud, for a chat that is already running.

A hook of Claude Code may wait in the background and wake the chat when it
ends with code 2 ("asyncRewake"); the chat then reads what it wrote. This
file is that hook. In the settings of the chat, or in `claude --settings`:

    {"hooks": {"SessionStart": [H], "Stop": [H]}}   where H is
    {"hooks": [{"type": "command", "asyncRewake": true, "timeout": 86400,
                "command": "python3 -S /path/qh_said.py"}]}

and QWEN_HANDS_TALK_KEY (e.g. KEY_F20) in the environment of the qwen-hands
server. The hook sleeps until the server has a sentence for it, or ends.
While the chat is at work, no hook is needed: what is said goes along with
the answer of the call that runs, or of the next one.
"""

import os
import socket
import sys
import threading
import time

WAIT_S = 30.0  # both start with the chat, and the server takes longer
WAKE = "The user just said this to you, aloud. Do it now:\n"
ALONG = "Meanwhile the user said this to you, aloud. It comes first now:\n"
INSTEAD = ("This call ended early or did not start, because the user said "
           "this to you, aloud. It comes first now:\n")


def place():
    """The socket of this chat. Its process is above both the hook and the
    server, so its number is the name."""
    path = os.environ.get("QWEN_HANDS_SAID")
    if path:
        return path
    pid = os.getpid()
    while pid > 1:
        with open("/proc/%d/stat" % pid, encoding="utf-8",
                  errors="replace") as f:
            stat = f.read()
        if stat[stat.index("(") + 1:stat.rindex(")")] == "claude":
            break
        pid = int(stat[stat.rindex(")") + 2:].split()[1])
    folder = "/run/user/%d" % os.getuid()  # not that of a hidden desktop
    return os.path.join(folder if os.path.isdir(folder) else "/tmp",
                        "qwen-hands-said.%d" % pid)


class Said:
    """The server's end. run() stands between its main loop and the tools."""

    def __init__(self, server, ctx, corrects):
        self.q, self.ctx, self.corrects = server, ctx, corrects
        self.waiter, self.met = None, False   # a hook that waits; ever seen
        self.kept, self.first = [], False     # words; do they end a call?
        self.lock = threading.Lock()
        path = place()
        try:
            os.unlink(path)
        except OSError:
            pass
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind(path)
        os.chmod(path, 0o600)
        self.socket.listen(4)
        threading.Thread(target=self._meet, daemon=True).start()

    def _meet(self):
        while True:
            try:
                c, _ = self.socket.accept()
            except OSError:
                return
            with self.lock:
                if self.waiter:  # that of an earlier answer
                    self.waiter.close()
                self.waiter, self.met = c, True
                if self.kept and self._wake("\n".join(self.kept)):
                    self.kept, self.first = [], False

    def _wake(self, text):
        c, self.waiter = self.waiter, None
        try:
            with c:
                c.sendall((WAKE + text).encode())
            return True
        except (OSError, TypeError):  # it has ended, or there is none
            return False

    def send(self, text):
        """To the chat, as soon as it can hear it. False: no hook has ever
        waited here."""
        with self.lock:
            now = self.ctx.get("current")
            if now is not None or not self._wake(text):
                self.kept.append(text)
                self.first = self.first or self.corrects(text)
                if now is not None and self.first:
                    self.q.cancel(self.ctx, now)
            return self.met or now is not None

    def _take(self, how):
        text, self.kept, self.first = "\n".join(self.kept), [], False
        return {"type": "text", "text": how + text}

    def run(self, msg, ctx):
        """In place of run_message."""
        if msg.get("method") != "tools/call" or \
                (msg.get("params") or {}).get("name") == "hook":
            return self.q.run_message(msg, ctx)
        with self.lock:
            now = self._take(INSTEAD) if self.first else None
        answer = None if now else self.q.run_message(msg, ctx)
        with self.lock:
            if not now and self.first:
                now = self._take(INSTEAD)
            elif self.kept and "content" in (answer or {}).get("result", ()):
                answer["result"]["content"].append(self._take(ALONG))
        return {"jsonrpc": "2.0", "id": msg.get("id"),
                "result": {"content": [now]}} if now else answer


def main():
    """The hook's end."""
    path, end = place(), time.monotonic() + WAIT_S
    while True:
        with socket.socket(socket.AF_UNIX) as s:
            try:
                s.connect(path)
                text = s.makefile(encoding="utf-8").read()
            except OSError:
                if time.monotonic() > end:
                    return 0  # no server here listens to a voice
                time.sleep(0.1)
                continue
        sys.stderr.write(text)
        return 2 if text else 0


if __name__ == "__main__":
    sys.exit(main())
