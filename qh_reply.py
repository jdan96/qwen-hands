#!/usr/bin/env python3
"""A hook for the end of a turn in Claude Code (see "Settings for Claude
Code" in the README): brings what the user writes under the AI's answer, in
the bubble on the screen, into the chat.

Claude Code starts it in the background with every end of a turn and goes on;
"asyncRewake" makes an end with code 2 wake the AI with what stands on stderr.
It waits as long as the answer is on the screen, and ends with code 0 when
the user closes it or writes in the chat, or when the hands did nothing in
this turn."""

import json
import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    sys.path.insert(0, HERE)
    import qh_talk
    import qwen_hands
    path = qh_talk.way_to(qwen_hands.private_tmp(), json.load(
        sys.stdin).get("session_id"))
    end = time.monotonic() + qh_talk.WAKE_S
    way = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    while True:
        try:
            way.connect(path)
            break
        except OSError:  # the server hears of the end at the same moment
            if time.monotonic() > end:
                return 0
            time.sleep(0.05)
    words = b""
    while True:
        try:
            part = way.recv(65536)
        except OSError:
            part = b""
        if not part:
            break
        words += part
    if not words:
        return 0
    os.write(2, words)
    return 2


if __name__ == "__main__":
    sys.exit(main())
