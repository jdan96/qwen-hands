"""The pretend desktop (simdesk.py) for the voice measurements. More than
there:

SIM_EVENTS  a file that gets every click and key with its time
            (time.monotonic(), the same clock in all programs)
VOICE_PORT  a socket file. The server then runs with its real main loop and
            the voice. Lines to it:
                {"hear": "speech.wav"}    as if the talk key went down now
            Lines from it: {"show": [...]} what the bubble would show,
            {"heard": {...}} from the listener, {"step": [kind, name]} done
            without the AI, {"send": text} for the AI; each has "t"."""
import json
import os
import signal
import socket
import sys
import threading
import time

import simdesk

EVENTS = os.environ.get("SIM_EVENTS")
PORT = os.environ.get("VOICE_PORT")


def note(self, kind, _old=simdesk.Desk._note, **more):
    _old(self, kind, **more)
    with open(EVENTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(self.events[-1]) + "\n")


def with_voice(q, ctx, inp, out):
    """In place of simdesk.serve(): the server's own main()."""
    import qh_voice
    s = socket.socket(socket.AF_UNIX)
    s.bind(PORT)
    s.listen(1)
    line, lock = {}, threading.Lock()

    def tell(**what):
        with lock:
            if "out" in line:
                line["out"].write(json.dumps(dict(
                    what, t=time.monotonic())) + "\n")
                line["out"].flush()

    class Ears(qh_voice.Ears):
        def __init__(self, on, file=None):
            def both(event):
                if event["is"] in ("recording", "final", "error"):
                    tell(heard=event)
                on(event)
            super().__init__(both, file)

    def attach(server, ctx, jobs):
        hands = qh_voice.Hands(server, ctx, jobs)
        start = hands.start

        def step_too(step, then):
            tell(step=step[:2])
            start(step, then)
        hands.start = step_too
        voice = ctx["voice"] = qh_voice.Voice(
            hands, lambda text: tell(send=text), lambda *a: tell(show=a),
            Ears)

        def listen():
            while True:
                c, _ = s.accept()
                with c, c.makefile("w") as line["out"], c.makefile() as f:
                    for order in map(json.loads, f):
                        voice.begin(order["hear"])
        threading.Thread(target=listen, daemon=True).start()
    q.make_context = lambda path: ctx
    q.start_evdev_watcher = lambda ctx: None  # never the real keyboard
    os.environ.pop("QWEN_HANDS_FAKE", None)
    signal.signal = lambda *a: None  # the main thread belongs to Qt here
    q.main([], attach)


if EVENTS:
    simdesk.Desk._note = note
if PORT:
    simdesk.serve = with_voice
if __name__ == "__main__":
    simdesk.main(sys.argv[1:])
