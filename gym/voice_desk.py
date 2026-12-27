"""The pretend desktop (simdesk.py) for the voice measurements. Two things
more: SIM_EVENTS names a file that gets every click and key with its time
(time.monotonic(), the same clock in all programs), and VOICE_PORT a socket
file: each line sent there arrives in the running chat as a message of a
Claude Code "channel"."""
import json
import os
import socket
import sys
import threading

import simdesk

EVENTS = os.environ.get("SIM_EVENTS")
PORT = os.environ.get("VOICE_PORT")


def note(self, kind, _old=simdesk.Desk._note, **more):
    _old(self, kind, **more)
    with open(EVENTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(self.events[-1]) + "\n")


def with_channel(desk, _old=simdesk.server):
    q, ctx = _old(desk)
    handle = q.handle

    def handling(msg, ctx):
        answer = handle(msg, ctx)
        if isinstance(msg, dict) and msg.get("method") == "initialize":
            result = answer["result"]
            result["capabilities"]["experimental"] = {"claude/channel": {}}
            result["instructions"] += (
                " Messages in <channel source=\"qwen-hands\"> are what the "
                "user just said aloud: do them at once.")
        return answer
    q.handle = handling

    def listen():
        s = socket.socket(socket.AF_UNIX)
        s.bind(PORT)
        s.listen()
        while True:
            with s.accept()[0] as c, c.makefile() as lines:
                for line in lines:
                    print(json.dumps({
                        "jsonrpc": "2.0",
                        "method": "notifications/claude/channel",
                        "params": {"content": line.strip()}}), flush=True)
    threading.Thread(target=listen, daemon=True).start()
    return q, ctx


if EVENTS:
    simdesk.Desk._note = note
if PORT:
    simdesk.server = with_channel
if __name__ == "__main__":
    simdesk.main(sys.argv[1:])
