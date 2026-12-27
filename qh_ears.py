"""Hears one sentence and ends: started with the talk key, it records from its
first moment, loads the model meanwhile, and shows the words while they are
being said. Nothing leaves the PC and no sound is written to disk.

    PYTHON qh_ears.py MODEL.gguf [--threads 3]
For tests: --file SPEECH.wav in place of the microphone, --keep FILE.wav to
write down what was recorded.

It needs numpy and transcribe-cpp (MIT), so it runs in a Python of its own,
not in that of the server. On stdin, one line:
    stop      the key was let go: read the rest
    cancel    forget it
On stdout, a JSON object per line, times by time.monotonic():
    {"is": "recording", "at"}     sound arrives
    {"is": "text", "text", "sure", "at"}   so far; the first `sure` letters
                                  were the same twice
    {"is": "final", "text", "words": [[word, start, end], ...], "at"}
    {"is": "error", "text"}

The model reads whole sentences, so the growing sound is read again and
again, about three times a second with 3 threads. Words get better when their
neighbours are known, and what is followed by silence has mostly been read
before the key is let go.
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import wave

RATE = 16000
EVERY_S = 0.24    # so much new sound before the next reading
FIRST_S = 0.45    # less than that is not read at all
TAIL_S = 0.08     # sound that is still on its way when the key goes up
LONG_S = 14.0     # a longer sentence is cut at a pause, the front part is done


_saying = threading.Lock()


def say(**what):
    with _saying:
        sys.stdout.write(json.dumps(what, ensure_ascii=False) + "\n")
        sys.stdout.flush()


class Sound:
    """What was recorded so far, as numpy samples from -1 to 1."""

    def __init__(self):
        import numpy as np
        self.np, self.lock = np, threading.Lock()
        self.data = np.zeros(RATE * 30, np.float32)
        self.n = 0
        self.began = None     # when the first sample was made
        self.over = threading.Event()

    def add(self, pcm, at):
        x = self.np.frombuffer(pcm, "<i2").astype(self.np.float32) / 32768
        with self.lock:
            if self.began is None:
                self.began = at - len(x) / RATE
                say(**{"is": "recording", "at": self.began})
            if self.n + len(x) > len(self.data):
                self.data = self.np.concatenate(
                    [self.data, self.np.zeros_like(self.data)])
            self.data[self.n:self.n + len(x)] = x
            self.n += len(x)

    def part(self, a, b):
        with self.lock:
            return self.data[a:b].copy()

    def levels(self, a, b, sharp=False):
        """How loud each 20 ms between two samples are; sharp: without the
        low frequencies, where a hum is."""
        x = self.part(a, b)
        if sharp:
            x = x[1:] - 0.97 * x[:-1]
        x = x[:len(x) // 320 * 320].reshape(-1, 320)
        return self.np.sqrt((x ** 2).mean(axis=1)) if len(x) else x[:, 0]

    def speech(self):
        """Could somebody have said something? Not when it is silent, or
        always equally loud: these models find words in a hum. In 656 clips
        with speech the loudest moment was 2.6 times the quiet ones and
        more, in steady noises at most 1.3 times."""
        x = self.levels(0, self.n, sharp=True)
        return bool(len(x) > 9 and x.max() > max(
            1e-4, 1.8 * self.np.quantile(x, 0.1)))

    def quiet(self, a, b):
        """Nothing is said between two samples: far below the loud parts.
        With a game in the background this is never sure, and False."""
        now, all_ = self.levels(a, b), self.levels(0, b)
        return bool(len(now) and now.max() < 0.07 * self.np.quantile(
            all_, 0.95) or (len(now) and now.max() < 1e-4))


class Microphone:
    """pw-record, only for as long as the key is down. It starts at once; the
    pipe keeps 2 s of sound until start() has somebody to read it."""

    def __init__(self):
        self.p = subprocess.Popen(
            ["pw-record", "--raw", "--rate", str(RATE), "--channels", "1",
             "--format", "s16", "--latency", "20ms",
             *os.environ.get("QWEN_HANDS_MIC", "").split(), "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def start(self, sound, on_end):
        self.sound, self.on_end = sound, on_end
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        rest = b""
        while True:
            pcm = os.read(self.p.stdout.fileno(), 65536)
            if not pcm:
                break
            pcm, now = rest + pcm, time.monotonic()
            cut = len(pcm) // 2 * 2
            rest = pcm[cut:]
            self.sound.add(pcm[:cut], now)
        self.sound.over.set()
        if self.sound.began is None:
            self.on_end("no sound from the microphone")

    def stop(self):
        self.p.terminate()
        self.p.wait()


class File:
    """A recording in place of the microphone, at the speed of speech."""

    def __init__(self, path):
        self.began = time.monotonic()
        with wave.open(path) as f:
            if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (
                    RATE, 1, 2):
                raise ValueError("the file must be 16 kHz, mono, 16 bit")
            self.pcm = f.readframes(f.getnframes())
        self.off = False

    def start(self, sound, on_end):
        self.sound, self.on_end = sound, on_end
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        step = 640
        for a in range(0, len(self.pcm), step):
            wait = self.began + (a + step) / 2 / RATE - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            if self.off:
                break
            self.sound.add(self.pcm[a:a + step], time.monotonic())
        self.sound.over.set()
        self.on_end()

    def stop(self):
        self.off = True


def keep(sound, path):
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes((sound.part(0, sound.n) * 32767).astype("<i2").tobytes())


class Reader:
    """The model, and what it has read of this sentence."""

    def __init__(self, path, threads, sound):
        # the graphics card is busy with other things: do not even wake it
        os.environ.setdefault("GGML_VK_VISIBLE_DEVICES", "")
        import transcribe_cpp
        transcribe_cpp.set_log_callback(lambda *a: None)
        self.aborted = transcribe_cpp.Aborted
        self.session = transcribe_cpp.Model(path, backend="cpu").session(
            n_threads=threads)
        self.sound = sound
        self.done = []         # words of the front part of a long sentence
        self.start = 0         # where the open part begins
        self.read_to = 0       # how far the last reading went
        self.reading_to = 0    # ...and how far the one that runs now goes
        self.words, self.text = [], ""

    def _read(self, a, b):
        r = self.session.run(self.sound.part(a, b), timestamps="word")
        words = [[w.text.strip(), round(a / RATE + w.t0_ms / 1000, 3),
                  round(a / RATE + w.t1_ms / 1000, 3)] for w in r.words]
        return r.text.strip(), words

    def read(self, b):
        """Read up to sample b. False when it was called off."""
        self.reading_to = b
        try:
            if b - self.start > LONG_S * RATE:
                self._cut(b)
            text, words = self._read(self.start, b)
        except self.aborted:
            return False
        self.read_to = b
        self.words = self.done + words
        self.text = " ".join([w for w, _, _ in self.done] + [text]).strip()
        return True

    def _cut(self, b):
        """Read the front part for the last time, up to the best pause."""
        a = self.start + 5 * RATE
        level = self.sound.levels(a, b - 2 * RATE)
        if len(level) < 15:
            return
        np = self.sound.np
        calm = np.convolve(level, np.ones(10) / 10, "valid")  # 0.2 s
        at = a + (int(calm.argmin()) + 5) * 320
        self.done += self._read(self.start, at)[1]
        self.start = at


def same(a, b):
    """How many letters two readings share from the start, up to a word."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    if n < min(len(a), len(b)) or len(a) != len(b):
        n = a.rfind(" ", 0, n + 1) + 1
    return n


def main():
    p = argparse.ArgumentParser()
    p.add_argument("model")
    p.add_argument("--threads", type=int, default=3)
    p.add_argument("--file")
    p.add_argument("--keep")
    a = p.parse_args()
    source = File(a.file) if a.file else Microphone()  # first of all
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = str(a.threads)
    sound, over, called_off = Sound(), threading.Event(), []
    reader = None

    def end(error=None):
        """The key went up, or it is all for nothing."""
        if error:
            called_off.append(1)
            say(**{"is": "error", "text": error})
        over.set()
        if reader and reader.reading_to > reader.read_to and (
                called_off or not sound.quiet(reader.reading_to, sound.n)):
            reader.session.cancel()  # what it reads now is not all

    def orders():
        if sys.stdin.readline().strip() != "stop":
            called_off.append(1)  # or whoever wanted to know is gone
        end()

    source.start(sound, end)
    threading.Thread(target=orders, daemon=True).start()
    try:
        reader = Reader(a.model, a.threads, sound)
        last = ""
        while not over.is_set():
            n = sound.n
            if n < FIRST_S * RATE or n - reader.read_to < EVERY_S * RATE or \
                    sound.quiet(reader.read_to, n) or not sound.speech():
                over.wait(0.01)
                continue
            if reader.read(n) and reader.text and not called_off:
                say(**{"is": "text", "text": reader.text, "sure": same(
                    reader.text, last), "at": time.monotonic()})
                last = reader.text
        if not called_off:
            sound.over.wait(TAIL_S)
        source.stop()
        if called_off:
            return
        if a.keep:
            keep(sound, a.keep)
        n = sound.n
        if sound.speech() and n > reader.read_to and not (
                reader.read_to and sound.quiet(reader.read_to, n)):
            while not reader.read(n):
                pass  # the order to stop came just before this reading
        say(**{"is": "final", "text": reader.text, "words": reader.words,
               "began": sound.began, "at": time.monotonic()})
    except Exception as e:
        source.stop()
        say(**{"is": "error", "text": "%s: %s" % (type(e).__name__, e)})


if __name__ == "__main__":
    main()
