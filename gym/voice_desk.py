"""The pretend desktop (simdesk.py) for the voice measurements. More than
there:

SIM_EVENTS  a file that gets every click and key with its time
            (time.monotonic(), the same clock in all programs)
VOICE_PORT  a socket file. The server then runs with its real main loop and
            the voice (QWEN_HANDS_TALK_KEY must be set). Lines to it:
                {"hear": "speech.wav"}    as if the talk key went down now
                {"pointer": [x, y]}       the user's pointer is there
            Lines from it: {"show": [...]} what the bubble would show,
            {"heard": {...}} from the listener, {"step": [kind, name]} done
            without the AI, {"send": text} for the AI; each has "t".
VOICE_WAY   "running": the text goes into the running chat, see qh_said.py"""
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

    def attach(server, ctx, jobs, _old=qh_voice.attach):
        ctx["show_words"] = lambda *a: tell(show=a)
        _old(server, ctx, jobs)
        voice = ctx["voice"]
        voice.ears_for = Ears
        start = voice.hands.start

        def step_too(step, then):
            tell(step=step[:2])
            start(step, then)
        voice.hands.start = step_too
        into_the_chat = voice.send
        running = os.environ.get("VOICE_WAY") == "running"
        if not running:
            voice.hands.said = None

        def send(text):
            tell(send=text)
            if running:
                into_the_chat(text)
        voice.send = send

        def listen():
            while True:
                c, _ = s.accept()
                with c, c.makefile("w") as line["out"], c.makefile() as f:
                    for order in map(json.loads, f):
                        if "hear" in order:
                            voice.begin(order["hear"])
                        elif "pointer" in order:
                            voice.pointer(*order["pointer"])
        threading.Thread(target=listen, daemon=True).start()
    qh_voice.attach = attach
    q.make_context = lambda path: ctx
    q.start_evdev_watcher = lambda ctx: None  # never the real keyboard
    os.environ.pop("QWEN_HANDS_FAKE", None)
    signal.signal = lambda *a: None  # the main thread belongs to Qt here
    q.main([])


if EVENTS:
    simdesk.Desk._note = note
if PORT:
    simdesk.serve = with_voice
if __name__ == "__main__":
    simdesk.main(sys.argv[1:])
