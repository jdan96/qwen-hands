"""Started by a key of the desktop: listens at once, and has a chat with
Claude Code and the hands ready when the sentence is over.

    python3 qh_speak.py --setup      once: the speech model (0.33 GB) and a
                                     Python for the listener
    python3 qh_speak.py --key KEY_SCROLLLOCK     from a key of the desktop,
                                     as evdev calls it. niri's config.kdl:
        Scroll_Lock repeat=false { spawn "python3" "/path/qh_speak.py" "--key" "KEY_SCROLLLOCK"; }
        (niri has other names for some: its XF86Tools is KEY_F13)
                                     KDE: System Settings > Keyboard >
        Shortcuts > Add New > Command or Script, and then the key
    python3 qh_speak.py --key KEY_PAUSE --hidden     the hands work on a hidden
                                     desktop (qh_hidden.py), not on this one

Hold the key and speak, or press it shortly before and after. The first press
starts everything, the next ones are there at once; QWEN_HANDS_VOICE_STAY
seconds (300) after the last sentence it all ends. The chat is a Claude Code
session of its own: `claude -p` with stream-json, started with the key press.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time

import qh_early
import qh_voice
from qh_voice import Hands, Voice, ears_place, show_in_terminal

HERE = os.path.dirname(os.path.abspath(__file__))
STAY_S = float(os.environ.get("QWEN_HANDS_VOICE_STAY", "300"))


class Line:
    """stdin and stdout of a server whose client comes later: Claude Code
    starts qh_bridge.py, which connects to this socket."""

    def __init__(self):
        self.path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp",
                                 "qwen-hands-voice.%d" % os.getpid())
        self.socket, self.out = socket.socket(socket.AF_UNIX), None
        self.socket.bind(self.path)
        os.chmod(self.path, 0o600)
        self.socket.listen(1)

    def __iter__(self):
        client, _ = self.socket.accept()
        os.unlink(self.path)
        self.out = client.makefile("w", encoding="utf-8")
        with client, client.makefile(encoding="utf-8") as lines:
            yield from lines

    def write(self, text):
        if self.out:
            self.out.write(text)

    def flush(self):
        if self.out:
            self.out.flush()


class Later:
    """Hands that are still on their way: the key has started all of this,
    and the server needs a moment. What Voice must not wait for is kept."""

    def __init__(self):
        self.hands, self.ready = None, threading.Event()
        self.lock, self.kept = threading.Lock(), []

    def arrive(self, hands):
        with self.lock:
            self.hands = hands
            for job in self.kept:
                job(hands)
        self.ready.set()

    def _soon(self, job):
        with self.lock:
            if self.hands is None:
                self.kept.append(job)
                return
        job(self.hands)

    def start(self, step, then):
        self._soon(lambda hands: hands.start(step, then))

    def stop(self):
        self._soon(lambda hands: hands.stop())

    def over(self):
        self._soon(lambda hands: hands.over())

    def asked(self):  # nobody can have asked anything before they are there
        return self.hands is not None and self.hands.asked()

    def answer(self, text):
        return self.hands is not None and self.hands.answer(text)

    def eyes(self):
        """Its first look waits, in the thread of Follow."""
        later = self

        class Eyes:
            real = None

            def __call__(self):
                if self.real is None:
                    self.real = later.now().eyes() or (lambda: None)
                return self.real()

            def close(self):
                getattr(self.real, "close", int)()
        return Eyes()

    def now(self):
        if not self.ready.wait(15):
            raise RuntimeError("the hands did not start")
        return self.hands

    def __getattr__(self, name):  # the rest is asked in threads that may wait
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: getattr(self.now(), name)(*args)


class Session:
    """The key, the hands and a chat of its own, for as long as it is used."""

    def __init__(self, key, show=show_in_terminal, model="opus", effort="low",
                 stay=STAY_S, cwd=None, more=(), program="claude"):
        import qh_chat
        self.key, self.stay = key, stay
        self.desktop = None  # what keeps a hidden one: the hands work there
        self.line, self.hands = Line(), Later()
        config = json.dumps({"mcpServers": {"qwen-hands": {
            "command": sys.executable, "alwaysLoad": True, "args": [
                "-S", os.path.join(HERE, "qh_bridge.py"), self.line.path]}}})
        self.chat = qh_chat.Chat(
            config, self._on_chat, model, effort, program=program,
            cwd=cwd or os.path.expanduser("~"),
            more=["--append-system-prompt", qh_voice.SPOKEN, *more])
        self.voice = Voice(self.hands, self.send, show)

    def attach(self, server, ctx, jobs):
        """The server runs."""
        from evdev import ecodes
        ctx["voice"], self.voice.code = self.voice, getattr(ecodes, self.key)
        if "show_words" not in ctx:
            import qh_words
            qh_words.begin(server, ctx, qh_voice.ENV if self.desktop else None)
        show = self.voice.show
        self.voice.show = lambda *a: ctx.get("show_words", show)(*a)
        if self.voice.state != "idle":  # it began without the bubble
            self.voice.tell("listening")
        self.hands.arrive(Hands(server, ctx, jobs))

    def watch(self):
        """The key, for as long as this runs. When that is not possible all of
        it ends: nobody would see the key go up and close the microphone."""
        try:
            qh_voice.watch(self.voice, self.key)
        except Exception as e:
            self.voice.show("off", "cannot watch %s: %s" % (self.key, e))
            self.close()

    def send(self, text):
        if not self.chat.alive():
            self.chat.start()
        # "no, the other one" ends what it is doing; "and make it louder"
        # reaches it after the running call
        if qh_early.corrects(text):
            self.chat.interrupt()
        self.chat.ask(text)

    def _on_chat(self, kind, data, when):
        self.voice.used = time.monotonic()
        if kind == "result":
            self.hands.over()
            self.voice.tell("done", (data.get("result") or "").strip())
        elif kind == "ended" and self.chat.process:  # nobody closed it
            self.voice.tell("off", "Claude Code has ended (%s)" % data)

    def wait(self):
        """Until nobody has said anything for a while; then all of it ends."""
        while time.monotonic() - self.voice.used < self.stay or \
                self.voice.state != "idle" or not self.chat.idle.is_set():
            time.sleep(0.2)
        self.close()

    def close(self):
        """Without its client the server ends too, and this process with it."""
        self.voice.key = lambda down: None
        if alone.file:
            alone.file.close()  # from now on the key starts a new one
        self.chat.close()
        if self.line.out is None:  # Claude never came
            try:
                os.unlink(self.line.path)
            except OSError:
                pass
            os._exit(1)


def move_in():
    """Starts a hidden desktop, and what this process does from now on happens
    in there. It ends when the pipe does, so with this process."""
    p = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "qh_hidden.py"), sys.executable,
         "-c", "import json, os, sys; print(json.dumps(dict(os.environ)), "
         "flush=True); sys.stdin.read()"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    there = json.loads(p.stdout.readline() or "null")
    if not there:
        return None
    for name in set(os.environ) - set(there):
        del os.environ[name]
    os.environ.update(there)
    return p


def alone(key):
    """False when one for this key is running: it has seen the key itself."""
    import fcntl
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp",
                        "qwen-hands-voice-%s.lock" % key)
    alone.file = open(path, "w")
    try:
        fcntl.flock(alone.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


alone.file = None
MODEL = (334728224,
         "96685bb54510d43e6cd7c729d02931a232466721cc4de3cec5d5d4f3438bcf81",
         "https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-"
         "gguf/resolve/e964315c3683c5c767418452ccce0819f455ac11/")
# a version can get more files later: only the ones for Linux it has now
NEEDS = """\
transcribe-cpp==0.6.0 \\
 --hash=sha256:332a5bd73a62b6d63d6b2f06e4b52d9b3c2322de3674ba34609e75947cfae6b1
transcribe-cpp-native==0.6.0 \\
 --hash=sha256:3e3bad2ba39de3ba6ebd3e9bee2a7a8bc50cf90e016394ba5be4d9703af90fbb \\
 --hash=sha256:31e6657b3d9f10c2feb9a2b5988f08dda54ffd6c055c583bce774ab9ebc5f789
"""


def setup():
    """The listener's own Python and its model, checked, into ears_place().
    Can be run again: it does what is missing."""
    import hashlib
    import tempfile
    import urllib.request
    import venv
    import wave
    python, model = ears_place()
    os.makedirs(os.path.dirname(model), exist_ok=True)
    if not os.path.exists(python):
        print("Python for the listener ...", flush=True)
        venv.create(os.path.dirname(os.path.dirname(python)), with_pip=True)
    if subprocess.run([python, "-c", "import numpy, transcribe_cpp"],
                      stderr=subprocess.DEVNULL).returncode:
        pip = [python, "-m", "pip", "install", "--quiet",
               "--only-binary=:all:"]
        subprocess.run(pip + ["numpy==2.5.5"], check=True)
        subprocess.run(pip + ["--no-deps", "--require-hashes", "-r",
                              "/dev/stdin"], input=NEEDS, text=True,
                       check=True)
    if not os.path.exists(model):
        size, digest, url = MODEL
        got, seen, part = hashlib.sha256(), 0, model + ".part"
        with urllib.request.urlopen(url + qh_voice.MODEL, timeout=60) as r, \
                open(part, "wb") as f:
            while data := r.read(1 << 20):
                f.write(data)
                got.update(data)
                seen += len(data)
                print("\rspeech model: %d of %d MB" % (
                    seen // 10 ** 6, size // 10 ** 6), end="", flush=True)
        print()
        if got.hexdigest() != digest:
            os.unlink(part)
            raise SystemExit("the model file is not the one expected; it was "
                             "deleted")
        os.replace(part, model)
    with tempfile.TemporaryDirectory() as folder:  # does it listen?
        path = os.path.join(folder, "silence.wav")
        with wave.open(path, "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(bytes(32000))
        out = subprocess.run([python, os.path.join(HERE, "qh_ears.py"), model,
                              "--file", path], input="stop\n",
                             capture_output=True, text=True)
    if '"final"' not in out.stdout:
        raise SystemExit("the listener does not work: " + (
            out.stdout.strip() or out.stderr.strip()))
    print("Ready: %s\nNow it needs a key. On niri, for example:\n"
          '    Scroll_Lock repeat=false { spawn "python3" "%s" "--key" '
          '"KEY_SCROLLLOCK"; }\n'
          "On KDE: System Settings > Keyboard > Shortcuts > Add New > Command "
          "or Script, with the command\n    python3 %s --key KEY_SCROLLLOCK\n"
          "Then add Scroll Lock as its key there." % (
              os.path.dirname(model), *[os.path.join(HERE, "qh_speak.py")] * 2))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--key", help="the key that started this, as evdev calls "
                   "it: KEY_SCROLLLOCK, or BTN_SIDE of a mouse")
    p.add_argument("--hidden", action="store_true",
                   help="work on a hidden desktop, not on this one")
    p.add_argument("--setup", action="store_true")
    a = p.parse_args(argv)
    if a.setup:
        return setup()
    if not a.key:
        p.error("--key is missing (or --setup)")
    if not alone(a.key):
        return None
    session = Session(a.key)
    session.voice.begin()  # the key is down now: listen first
    threading.Thread(target=session.watch, daemon=True).start()
    try:
        session.chat.start()
    except OSError:
        pass  # send() says so, when it is needed
    if a.hidden:
        session.desktop = move_in()
        if not session.desktop:
            session.voice.show("off", "the hidden desktop did not start")
            session.close()
    sys.stdin = sys.stdout = session.line
    import qwen_hands  # it reads where it is
    threading.Thread(target=session.wait, daemon=True).start()
    return qwen_hands.main([], session.attach)


if __name__ == "__main__":
    sys.exit(main())
