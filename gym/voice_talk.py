"""The real thing, as far as a machine can try it: `qh_speak.py --hidden` as
the talk key starts it, with the real listener, Claude and windows. Sound files
take the place of the microphone; the keyboard is not touched.

    python3 gym/voice_talk.py OUT MODELS CLIPS [-n rounds]

Each round starts from nothing, as with the first press of the key, and says
five things to a settings program: one for the AI, one that needs no AI, two
more for the AI, and while it works on the last one "No, I mean English".
Times are from the key going up until it is done and saved. It uses your
Claude plan."""
import argparse
import json
import os
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path[:0] = [HERE, REPO]
import qh_hidden  # noqa: E402
import voice_ways  # noqa: E402

SAY = [("first", "quiet/en11-ryan.wav", "Portuguese"),
       ("direct", "quiet/en05-ryan.wav", None),
       ("later", "quiet/pt11-faber.wav", "Spanish"),
       ("later", "quiet/es11-davefx.wav", "Portuguese"),
       ("open", "quiet/pt11-faber.wav", None),
       ("taken back", "more/no-ryan.wav", "English")]


def launch(folder, clips):
    """In place of `python3 qh_speak.py --key ... --hidden`."""
    if not {"WAYLAND_DISPLAY", "DISPLAY"}.isdisjoint(os.environ):
        sys.exit("not where the user could see it")
    import qh_speak
    import qh_voice
    log, notes, program = os.path.join(folder, "log"), [], []
    qh_voice.watch = lambda *a: None  # never the real keyboard
    finals, sessions, marks = [], [], {}
    move_in = qh_speak.move_in

    def moved_in():
        desktop = move_in()
        program.append(subprocess.Popen([sys.executable, os.path.join(
            HERE, "office.py"), "settings", log]))
        return desktop
    qh_speak.move_in = moved_in

    def clip(name):
        return os.path.join(clips, name)

    class Voice(qh_voice.Voice):
        def begin(self, file=None):
            super().begin(file or clip(SAY[0][1]))  # never the microphone

        def _heard(self, s, event):
            notes.append((time.monotonic(), event))
            if event["is"] in ("final", "error"):
                finals.append(event)
            super()._heard(s, event)

        def _names(self, s):
            super()._names(s)
            marks.setdefault("names_s", time.monotonic())

    class Session(qh_speak.Session):
        def __init__(self, key):
            super().__init__(key, lambda *a: notes.append((
                time.monotonic(), a)), cwd=folder, more=[
                    "--disallowedTools", "mcp__qwen-hands__run_code,"
                    "mcp__qwen-hands__replay"])
            sessions.append(self)

        def _on_chat(self, kind, data, when):
            notes.append((when, kind, data if kind in (
                "call", "text", "ended") else ""))
            super()._on_chat(kind, data, when)

        def attach(self, *args):
            marks["hands_s"] = time.monotonic()
            super().attach(*args)
    qh_speak.Voice, qh_speak.Session = Voice, Session

    def talk():
        while not voice_ways.state(log):
            time.sleep(0.01)
        rows, before = [], voice_ways.state(log)
        want = before
        voice, chat = sessions[0].voice, sessions[0].chat
        for n, (name, file, language) in enumerate(SAY):
            if n:
                if name != "taken back":
                    before = voice_ways.state(log)
                voice.begin(clip(file))
            while len(finals) <= n:
                time.sleep(0.005)
            f = finals[n]
            up = f["began"] + voice_ways.wave_s(clip(file))
            if name == "open":
                time.sleep(1.2)  # it is thinking, or has begun
                continue
            want = dict(before, saved=before["saved"] + 1,
                        **({"language": language} if language else {}))
            end = time.monotonic() + 45
            while not voice_ways.right(voice_ways.state(log), want, before) \
                    and time.monotonic() < end:
                time.sleep(0.005)
            done = time.monotonic()
            chat.idle.wait(30)
            time.sleep(1.0)
            rows.append({
                "what": name, "heard": f["text"], "text_s": round(
                    f["at"] - up, 2), "done_s": round(done - up, 2),
                "right": voice_ways.right(voice_ways.state(log), want,
                                          before)})
            if n == 0:  # since the key went down
                rows[0].update({k: round(v - pressed, 2) for k, v in dict(
                    marks, listening_s=f["began"], up_s=up).items()})
        with open(os.path.join(folder, "rows.json"), "w") as out:
            json.dump(rows, out)
        with open(os.path.join(folder, "notes.jsonl"), "w") as out:
            out.writelines(json.dumps(x, default=str) + "\n" for x in notes)
        program[0].terminate()
        program[0].wait()
        sessions[0].stay = 0  # it ends as after a while without a sentence
    threading.Thread(target=talk, daemon=True).start()
    pressed = time.monotonic()
    return qh_speak.main(["--key", "KEY_F20", "--hidden"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("models")
    p.add_argument("clips")
    p.add_argument("-n", type=int, default=1)
    a = p.parse_args()
    rows = []
    for n in range(a.n):
        folder = os.path.join(os.path.abspath(a.out), "talk-%d" % n)
        os.makedirs(folder)
        with open(os.path.join(folder, "errors"), "w") as err:
            r = subprocess.run(
                [sys.executable, "-c", "import sys; sys.path[:0] = %r; "
                 "import voice_talk; sys.exit(voice_talk.launch(%r, %r))" % (
                     [HERE, REPO], folder, os.path.abspath(a.clips))],
                env=dict({k: v for k, v in os.environ.items()
                          if k not in qh_hidden.OUTSIDE},
                         # what it learns here is not for the user's own books
                         QWEN_HANDS_BOOKS=os.path.join(folder, "books"),
                         QWEN_HANDS_PREPARED=os.path.join(folder,
                                                          "prepared.json"),
                         **voice_ways.calm_ears(folder, a.models)),
                stderr=err)
        try:
            with open(os.path.join(folder, "rows.json")) as f:
                rows += json.load(f)
        except OSError:
            print("round %d did not finish (%s)" % (n, r.returncode))
            continue
        for row in rows[-5:]:
            print("%-10s text %5.2f s, done %5.2f s after the key went up  %s"
                  "  %r" % (row["what"], row["text_s"], row["done_s"],
                            "right" if row["right"] else "WRONG",
                            row["heard"]), flush=True)
        print("           " + ", ".join("%s %s" % kv for kv in rows[-5].items()
                                        if kv[0] in ("listening_s", "hands_s",
                                                     "names_s", "up_s")))
    for what in dict.fromkeys(r["what"] for r in rows):
        mine = [r for r in rows if r["what"] == what]
        print("%-10s %2d tries, done after %.2f s (%.2f to %.2f), right %d" % (
            what, len(mine), statistics.median(r["done_s"] for r in mine),
            min(r["done_s"] for r in mine), max(r["done_s"] for r in mine),
            sum(r["right"] for r in mine)))


if __name__ == "__main__":
    main()
